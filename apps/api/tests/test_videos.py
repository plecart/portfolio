"""Tests de la vidéo d'une image de galerie et de ses sous-titres (#291) : leur validation, à leur
contenu et jamais à leur nom (décision 3), leur nom de stockage et leur retrait du stockage.

Les MP4 sont assemblés ici, boîte par boîte (ISO/IEC 14496-12), réduits à ce que la validation
lit : aucun fichier binaire n'est commité, et chaque cas ne change qu'une boîte ou un champ d'un
MP4 valide.
"""

import codecs
import re
import struct
from collections.abc import Callable
from io import BytesIO

import pytest
from config import strings
from content.models import GalleryImage, Project
from content.videos import validate_captions, validate_video
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile, UploadedFile
from factories import gallery_image, project, saved
from pytest_django import DjangoCaptureOnCommitCallbacks
from test_images import processed, stored

# Les bornes de la décision 3 de #291 et du brief de la PR #302, écrites ici et non lues dans le
# code, pour qu'une borne changée fasse rougir ce fichier : en octets de 1 024² et de 1 024, ceux
# qu'affiche `filesizeformat` de Django, et en secondes.
MB = 1024 * 1024
MAX_SIZE = 50 * MB
MAX_SECONDS = 3 * 60
MAX_CAPTIONS_SIZE = 256 * 1024

# Les unités de temps par seconde des films assemblés ici : leur durée se compte en millièmes.
TIMESCALE = 1000

# L'objet que le descripteur d'un son AAC annonce (ISO/IEC 14496-1, `objectTypeIndication`).
AAC = 0x40


def box(kind: bytes, *parts: bytes) -> bytes:
    """Une boîte : sa taille sur 32 bits, son type de quatre caractères, puis son contenu."""
    payload = b"".join(parts)
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


def large_box(kind: bytes, *parts: bytes) -> bytes:
    """Une boîte dont la taille s'écrit sur 64 bits après son type ; celle sur 32 bits vaut 1."""
    payload = b"".join(parts)
    return struct.pack(">I4sQ", 1, kind, 16 + len(payload)) + payload


def descriptor(tag: int, *parts: bytes) -> bytes:
    """Un descripteur d'`esds` : son étiquette, sa taille en quatre octets de 7 bits — la forme
    qu'écrit ffmpeg —, puis son contenu."""
    payload = b"".join(parts)
    return bytes([tag, 0x80, 0x80, 0x80, len(payload)]) + payload


def movie_header(duration: int, timescale: int = TIMESCALE, version: int = 0) -> bytes:
    """`mvhd` : la durée du film en `timescale`-ièmes de seconde ; ses dates et sa durée sur
    32 bits en version 0, sur 64 bits en version 1 ; puis le reste de la boîte, nul."""
    layout = ">B3xQQIQ" if version == 1 else ">B3xIIII"
    return box(b"mvhd", struct.pack(layout, version, 0, 0, timescale, duration), bytes(80))


def track(handler: bytes, *entries: bytes, header: bytes = b"", media_header: bytes = b"") -> bytes:
    """Une piste : sa nature (`hdlr`) et les descriptions de ses échantillons (`stsd`). `header`
    ouvre la piste et `media_header` son média : `tkhd` et `mdhd`, que seul un film fragmenté
    lit."""
    nature = box(b"hdlr", struct.pack(">II4s12x", 0, 0, handler), bytes(1))
    return media_track(media_header + nature, *entries, header=header)


def media_track(nature: bytes, *entries: bytes, header: bytes = b"") -> bytes:
    """Une piste ouverte par `header`, dont `nature` tient lieu de `hdlr`, puis les descriptions de
    ses échantillons."""
    descriptions = box(b"stsd", struct.pack(">II", 0, len(entries)), *entries)
    return box(b"trak", header, box(b"mdia", nature, box(b"minf", box(b"stbl", descriptions))))


def video_entry(codec: bytes = b"avc1") -> bytes:
    """La description des images d'une piste vidéo, son codec pour type, ses champs nuls."""
    return box(codec, bytes(78))


# Le début d'un descripteur ES : son identifiant, puis ses drapeaux, qui n'annoncent aucun champ.
ES_HEADER = struct.pack(">HB", 1, 0)


def decoder_config(object_type: int = AAC) -> bytes:
    """Le descripteur de la configuration du décodeur, où `object_type` nomme le codec."""
    return descriptor(4, struct.pack(">BB3xII", object_type, 0x15, 0, 0))


def stream(object_type: int = AAC, header: bytes = ES_HEADER) -> bytes:
    """Le contenu d'`esds` : version et drapeaux, puis le descripteur ES — `header`, son
    identifiant et ses drapeaux —, qui porte la configuration du décodeur."""
    return bytes(4) + descriptor(3, header, decoder_config(object_type))


def sound_entry(esds: bytes = stream(), version: int = 0, codec: bytes = b"mp4a") -> bytes:
    """La description du son d'une piste, `codec` pour type : canaux, taille d'échantillon et
    fréquence dans la disposition de `version`, puis son `esds`."""
    fields = struct.pack(">6xHH6xHHHHI", 1, version, 2, 16, 0, 0, 44100 << 16)
    return box(codec, fields, box(b"esds", esds))


def movie(*tracks: bytes, header: bytes = movie_header(30 * TIMESCALE)) -> bytes:
    """`moov` : l'en-tête du film, de 30 s par défaut, puis ses pistes et ce qui les suit."""
    return box(b"moov", header, *tracks)


FILE_TYPE = box(b"ftyp", b"isom", struct.pack(">I", 512), b"isomiso2avc1mp41")
VIDEO = track(b"vide", video_entry())
SOUND = track(b"soun", sound_entry())
MEDIA = box(b"mdat", bytes(1024))
# Une boîte de média qui court jusqu'à la fin du fichier (taille 0), sans contenu écrit.
MEDIA_TO_END = struct.pack(">I4s", 0, b"mdat")


def mp4(seconds: int = 30) -> bytes:
    """Un MP4 valide de `seconds` secondes : H.264 et son AAC."""
    return FILE_TYPE + movie(VIDEO, SOUND, header=movie_header(seconds * TIMESCALE)) + MEDIA


MP4 = mp4()


def video_upload(
    content: bytes = MP4, size: int | None = None, name: str = "video.mp4"
) -> UploadedFile[bytes]:
    """`content` téléversé sous le nom `name`, tel que l'admin le reçoit, de `size` octets
    annoncés — sa longueur par défaut : un poids s'éprouve sans écrire le fichier qu'il annonce."""
    return UploadedFile(BytesIO(content), name, "video/mp4", len(content) if size is None else size)


def with_sound(entry: bytes) -> UploadedFile[bytes]:
    """Un MP4 H.264 téléversé, dont la piste son a la description `entry`."""
    return video_upload(FILE_TYPE + movie(VIDEO, track(b"soun", entry)))


def of_size(head: bytes, size: int) -> bytes:
    """`head`, puis une boîte de média qui le porte à `size` octets exactement."""
    return head + box(b"mdat", bytes(size - len(head) - 8))


# Un film fragmenté (`mvex`, puis des `moof`) : l'identifiant de sa piste vidéo et de sa piste son,
# et les unités de temps par seconde des images de sa piste vidéo — autres que celles du film, pour
# qu'une durée lue dans la mauvaise échelle se voie —, et ses images par seconde, dont chacune dure
# `FRAME`.
VIDEO_ID, SOUND_ID = 1, 2
MEDIA_TIMESCALE = 90_000
FPS = 30
FRAME = MEDIA_TIMESCALE // FPS

# Un octet dont chaque bit est posé : un champ que la validation saute en porte, qu'elle prendrait
# sinon pour une durée démesurée.
ONES = bytes([0xFF])


def dated(kind: bytes, value: int, version: int = 0) -> bytes:
    """`tkhd` ou `mdhd` : ses dates, nulles, sur 32 bits en version 0 et sur 64 en version 1, puis
    `value` — l'identifiant de la piste, ou l'échelle de temps de ses échantillons."""
    layout = ">B3xQQI" if version == 1 else ">B3xIII"
    return box(kind, struct.pack(layout, version, 0, 0, value))


def fragmented_video(
    track_id: int | None = VIDEO_ID, timescale: int | None = MEDIA_TIMESCALE, version: int = 0
) -> bytes:
    """La piste vidéo d'un film fragmenté : son identifiant (`tkhd`) et l'échelle de temps de ses
    images (`mdhd`), en `version` ; l'une ou l'autre boîte absente quand sa valeur est `None`."""
    return track(
        b"vide",
        video_entry(),
        header=b"" if track_id is None else dated(b"tkhd", track_id, version),
        media_header=b"" if timescale is None else dated(b"mdhd", timescale, version),
    )


def extended_header(duration: int, version: int = 0) -> bytes:
    """`mehd` : la durée du film fragmenté en unités de l'échelle du film, sur 32 bits en
    version 0 et sur 64 en version 1."""
    return box(b"mehd", struct.pack(">B3xQ" if version == 1 else ">B3xI", version, duration))


def track_defaults(track_id: int, duration: int) -> bytes:
    """`trex` : l'identifiant d'une piste, l'index de sa description, puis la durée, la taille et
    les drapeaux par défaut de ses échantillons."""
    return box(b"trex", struct.pack(">IIIIII", 0, track_id, 1, duration, 0, 0))


def extensions(*headers: bytes, default: int = 0) -> bytes:
    """`mvex` : `headers` — `mehd` —, puis les valeurs par défaut de chaque piste, celles de la
    piste son d'abord, d'une durée de 1 ; `default` est la durée par défaut d'une image."""
    return box(b"mvex", *headers, track_defaults(SOUND_ID, 1), track_defaults(VIDEO_ID, default))


def run(*durations: int, frames: int = 0) -> bytes:
    """`trun` : des images, chacune avec sa durée — drapeau 0x100 —, ou `frames` images à la durée
    par défaut."""
    if not durations:
        return box(b"trun", struct.pack(">II", 0, frames))
    samples = struct.pack(f">{len(durations)}I", *durations)
    return box(b"trun", struct.pack(">II", 0x100, len(durations)), samples)


def fragment(*runs: bytes, default: int | None = None) -> bytes:
    """`moof` : la piste vidéo, ses images en `runs` et, si `default` est donné, leur durée par
    défaut (`tfhd`, drapeau 0x08) ; puis la piste son, d'une seconde, qu'une durée de la piste
    vidéo ne compte pas."""
    defaults = b"" if default is None else struct.pack(">I", default)
    header = box(b"tfhd", struct.pack(">II", 0 if default is None else 0x08, VIDEO_ID), defaults)
    sound = box(b"traf", box(b"tfhd", struct.pack(">II", 0, SOUND_ID)), run(MEDIA_TIMESCALE))
    return box(b"moof", box(b"traf", header, *runs), sound)


def fragmented(
    *fragments: bytes,
    header: bytes = movie_header(0),
    extends: bytes = extensions(),
    video: bytes = fragmented_video(),
) -> bytes:
    """Un MP4 fragmenté : `mvhd` à 0 par défaut, comme l'écrit un enregistreur ; sa piste vidéo, son
    son et `mvex` ; puis `fragments`, chacun suivi de son média."""
    media = b"".join(part + MEDIA for part in fragments)
    return FILE_TYPE + movie(video, SOUND, extends, header=header) + media


# Un fragment de 30 s, d'une image ; et `mvex` qui annonce un film de 30 s (`mehd`), pour qu'un
# fragment illisible ne laisse pas le film sans durée.
HALF_MINUTE = fragment(run(30 * MEDIA_TIMESCALE))
HALF_MINUTE_FILM = extensions(extended_header(30 * TIMESCALE))

# Un fragment de 30 s dont `tfhd` et `trun` portent chacun de leurs champs facultatifs : la base des
# données et l'index de la description (`tfhd`, drapeaux 0x01 et 0x02), avant la durée par défaut
# (0x08) ; la position des données et les drapeaux de la première image (`trun`, 0x01 et 0x04) ; la
# taille, les drapeaux et le décalage de composition de chaque image (0x200, 0x400 et 0x800), après
# sa durée (0x100). 15 s d'images à la durée par défaut, puis deux images de 7,5 s : la seconde ne
# se lit juste que si les champs de la première sont tous sautés.
WITH_OPTIONAL_FIELDS = box(
    b"moof",
    box(
        b"traf",
        box(b"tfhd", struct.pack(">II", 0x0B, VIDEO_ID), ONES * 12, struct.pack(">I", FRAME)),
        box(b"trun", struct.pack(">II", 0x05, 15 * FPS), ONES * 8),
        box(
            b"trun",
            struct.pack(">II", 0xF05, 2),
            ONES * 8,
            (struct.pack(">I", 15 * MEDIA_TIMESCALE // 2) + ONES * 12) * 2,
        ),
    ),
)


# Ce qu'une vidéo accepte : la décision 3, et les formes d'un MP4 qu'elle ne refuse pas.
ACCEPTED_VIDEOS = [
    ("H.264 et son AAC, 10 Mo", video_upload(of_size(FILE_TYPE + movie(VIDEO, SOUND), 10 * MB))),
    ("sans son", video_upload(FILE_TYPE + movie(VIDEO) + MEDIA)),
    ("H.264 en avc3", video_upload(FILE_TYPE + movie(track(b"vide", video_entry(b"avc3")), SOUND))),
    ("moov en fin de fichier", video_upload(FILE_TYPE + MEDIA + movie(VIDEO, SOUND))),
    (
        "taille sur 64 bits",
        video_upload(FILE_TYPE + movie(VIDEO) + large_box(b"mdat", bytes(1024))),
    ),
    ("média jusqu'à la fin du fichier", video_upload(FILE_TYPE + movie(VIDEO) + MEDIA_TO_END)),
    (
        "durée sur 64 bits",
        video_upload(FILE_TYPE + movie(VIDEO, header=movie_header(30 * TIMESCALE, version=1))),
    ),
    ("piste de texte à côté", video_upload(FILE_TYPE + movie(VIDEO, track(b"text", box(b"tx3g"))))),
    # Les drapeaux annoncent le flux dont il dépend, une adresse de trois octets, et le flux de
    # son horloge.
    (
        "descripteur ES à champs facultatifs",
        with_sound(sound_entry(stream(header=struct.pack(">HBHB3sH", 1, 0xE0, 2, 3, b"url", 4)))),
    ),
    # Un enregistreur peut écrire un MP4 fragmenté : `mvhd` y annonce 0, et la durée vit dans ses
    # fragments.
    ("fragmenté de 30 s", video_upload(fragmented(HALF_MINUTE))),
    (
        "fragmenté, pistes sur 64 bits",
        video_upload(fragmented(HALF_MINUTE, video=fragmented_video(version=1))),
    ),
    ("fragments à champs facultatifs", video_upload(fragmented(WITH_OPTIONAL_FIELDS))),
]

# Les formes d'un fichier qui n'est pas un MP4 lisible, H.264 et AAC ou sans son : c'est le
# dénombrement qui compte — un autre format ; chaque boîte que la validation lit, absente ; chaque
# champ qu'elle lit, hors de sa règle ou de sa boîte ; un codec refusé ; une taille qui fait
# reculer le parcours, ou sortir une boîte de son parent ou du fichier. Chaque garde a sa forme,
# que les autres ne refusent pas.
NOT_ACCEPTED_VIDEOS = [
    (
        "WebM",
        video_upload(bytes.fromhex("1a45dfa39f4286810142f7810142f2810442f381084282847765626d")),
    ),
    ("texte nommé .mp4", video_upload(b"Pas une video.")),
    ("fichier vide", video_upload(b"")),
    ("première boîte autre que ftyp", video_upload(MEDIA + FILE_TYPE + movie(VIDEO))),
    ("sans film", video_upload(FILE_TYPE + MEDIA)),
    ("deux films", video_upload(FILE_TYPE + movie(VIDEO) + movie(VIDEO))),
    ("film sans en-tête", video_upload(FILE_TYPE + box(b"moov", VIDEO))),
    (
        "durée en version 2",
        video_upload(FILE_TYPE + movie(VIDEO, header=movie_header(1, version=2))),
    ),
    ("échelle de temps nulle", video_upload(FILE_TYPE + movie(VIDEO, header=movie_header(1, 0)))),
    ("film sans durée", video_upload(FILE_TYPE + movie(VIDEO, header=movie_header(0)) + MEDIA)),
    ("film fragmenté sans durée", video_upload(fragmented())),
    (
        "piste vidéo fragmentée sans tkhd",
        video_upload(
            fragmented(HALF_MINUTE, extends=HALF_MINUTE_FILM, video=fragmented_video(None))
        ),
    ),
    (
        "piste vidéo fragmentée sans mdhd",
        video_upload(
            fragmented(
                HALF_MINUTE, extends=HALF_MINUTE_FILM, video=fragmented_video(timescale=None)
            )
        ),
    ),
    (
        "échelle de temps des images nulle",
        video_upload(
            fragmented(HALF_MINUTE, extends=HALF_MINUTE_FILM, video=fragmented_video(timescale=0))
        ),
    ),
    (
        "sans valeurs par défaut de la piste vidéo",
        video_upload(
            fragmented(
                HALF_MINUTE,
                extends=box(b"mvex", extended_header(30 * TIMESCALE), track_defaults(SOUND_ID, 1)),
            )
        ),
    ),
    (
        "fragment sans tfhd",
        video_upload(fragmented(box(b"moof", box(b"traf", run(FRAME))), extends=HALF_MINUTE_FILM)),
    ),
    (
        "images qui débordent de leur trun",
        video_upload(
            fragmented(
                fragment(box(b"trun", struct.pack(">III", 0x100, 2, FRAME))),
                extends=HALF_MINUTE_FILM,
            )
        ),
    ),
    # Leur taille seule écrite (drapeau 0x200), leur durée celle par défaut.
    (
        "images à durée par défaut qui débordent de leur trun",
        video_upload(
            fragmented(
                fragment(box(b"trun", struct.pack(">III", 0x200, 2, 0)), default=FRAME),
                extends=HALF_MINUTE_FILM,
            )
        ),
    ),
    ("sans piste vidéo", video_upload(FILE_TYPE + movie(SOUND))),
    ("deux pistes vidéo", video_upload(FILE_TYPE + movie(VIDEO, VIDEO))),
    ("deux pistes son", video_upload(FILE_TYPE + movie(VIDEO, SOUND, SOUND))),
    ("vidéo HEVC", video_upload(FILE_TYPE + movie(track(b"vide", video_entry(b"hvc1"))))),
    ("piste vidéo sans description", video_upload(FILE_TYPE + movie(track(b"vide")))),
    ("piste sans nature", video_upload(FILE_TYPE + movie(VIDEO, box(b"trak", box(b"mdia"))))),
    (
        "nature hors de sa boîte",
        video_upload(
            FILE_TYPE + movie(media_track(box(b"hdlr") + box(b"free", b"vide"), video_entry()))
        ),
    ),
    ("son MP3", with_sound(sound_entry(stream(0x6B)))),
    # Un son AAC chiffré, que seul un lecteur muni de sa clé lit.
    ("son AAC chiffré", with_sound(sound_entry(codec=b"enca"))),
    ("son décrit en version 1", with_sound(sound_entry(version=1))),
    ("son sans esds", with_sound(box(b"mp4a", bytes(28)))),
    (
        "descripteur ES d'une autre étiquette",
        with_sound(sound_entry(bytes(4) + descriptor(5, ES_HEADER, decoder_config()))),
    ),
    (
        "taille de descripteur sur cinq octets",
        with_sound(
            sound_entry(
                bytes([0, 0, 0, 0, 3, 0x80, 0x80, 0x80, 0x80, len(ES_HEADER + decoder_config())])
                + ES_HEADER
                + decoder_config()
            )
        ),
    ),
    ("média tronqué", video_upload(MP4[:-10])),
    ("film tronqué", video_upload((FILE_TYPE + MEDIA + movie(VIDEO, SOUND))[:-10])),
    ("fichier plus court que son poids", video_upload(MP4, size=len(MP4) + 8)),
    (
        "boîte plus petite que son en-tête",
        video_upload(FILE_TYPE + struct.pack(">I4s", 7, b"free") + movie(VIDEO)),
    ),
    (
        "taille sur 64 bits nulle",
        video_upload(FILE_TYPE + struct.pack(">I4sQ", 1, b"free", 0) + movie(VIDEO)),
    ),
    (
        "piste qui déborde du film",
        video_upload(FILE_TYPE + movie(struct.pack(">I", len(VIDEO) + 8) + VIDEO[4:]) + MEDIA),
    ),
]


@pytest.mark.parametrize(
    "video", [video for _, video in ACCEPTED_VIDEOS], ids=[form for form, _ in ACCEPTED_VIDEOS]
)
def test_une_video_mp4_h264_avec_ou_sans_son_aac_est_acceptee(video: UploadedFile[bytes]) -> None:
    validate_video(video)


@pytest.mark.parametrize(
    "video",
    [video for _, video in NOT_ACCEPTED_VIDEOS],
    ids=[form for form, _ in NOT_ACCEPTED_VIDEOS],
)
def test_une_video_qui_n_est_pas_un_mp4_h264_avec_ou_sans_son_aac_est_refusee(
    video: UploadedFile[bytes],
) -> None:
    with pytest.raises(ValidationError) as refusal:
        validate_video(video)

    assert (refusal.value.code, refusal.value.message) == (
        "video_format_unsupported",
        strings.VIDEO_FORMAT_UNSUPPORTED,
    )


def test_une_video_de_50_mo_est_acceptee() -> None:
    validate_video(video_upload(FILE_TYPE + movie(VIDEO, SOUND) + MEDIA_TO_END, size=MAX_SIZE))


@pytest.mark.parametrize(
    "content",
    [FILE_TYPE + movie(VIDEO, SOUND) + MEDIA_TO_END, b"Pas une video."],
    ids=["MP4", "autre fichier"],
)
def test_une_video_de_plus_de_50_mo_est_refusee(content: bytes) -> None:
    """Le poids d'abord : un fichier trop lourd n'est pas ouvert, quel qu'il soit."""
    with pytest.raises(ValidationError) as refusal:
        validate_video(video_upload(content, size=MAX_SIZE + 1))

    assert (refusal.value.code, refusal.value.message) == (
        "video_too_large",
        strings.VIDEO_TOO_LARGE,
    )


# 3 min dans l'échelle du film ; le quart de 3 min dans celle des images, et le nombre d'images
# d'une minute et demie.
LIMIT = MAX_SECONDS * TIMESCALE
QUARTER = MAX_SECONDS * MEDIA_TIMESCALE // 4
HALF_FRAMES = MAX_SECONDS * FPS // 2

# Les voies par lesquelles un film déclare sa durée que la validation lit, celles que recense le
# constat I1 de la passe 1 de la PR #302 : son en-tête `mvhd`, et pour un film fragmenté `mehd` et
# la somme des durées des images de ses fragments — chacune la sienne, ou celle par défaut de son
# fragment (`tfhd`) ou de sa piste (`trex`) —, chaque en-tête dans ses deux versions. Chaque forme
# déclare 3 min par une voie, plus `beyond` : le plus petit pas qu'elle sache écrire, une unité de
# son échelle de temps ou une image. Les autres voies d'un film fragmenté y déclarent moins, pour
# que seule la plus longue compte.
DECLARED_DURATIONS: list[tuple[str, Callable[[int], bytes]]] = [
    ("mvhd", lambda beyond: FILE_TYPE + movie(VIDEO, header=movie_header(LIMIT + beyond)) + MEDIA),
    (
        "mvhd sur 64 bits",
        lambda beyond: (
            FILE_TYPE + movie(VIDEO, header=movie_header(LIMIT + beyond, version=1)) + MEDIA
        ),
    ),
    (
        "mvhd d'un film fragmenté",
        lambda beyond: fragmented(
            HALF_MINUTE, header=movie_header(LIMIT + beyond), extends=HALF_MINUTE_FILM
        ),
    ),
    (
        "mehd",
        lambda beyond: fragmented(HALF_MINUTE, extends=extensions(extended_header(LIMIT + beyond))),
    ),
    (
        "mehd sur 64 bits",
        lambda beyond: fragmented(
            HALF_MINUTE, extends=extensions(extended_header(LIMIT + beyond, version=1))
        ),
    ),
    (
        "durée de chaque image",
        lambda beyond: fragmented(
            fragment(run(QUARTER, QUARTER), run(QUARTER), default=1),
            fragment(run(QUARTER + beyond), default=1),
            extends=HALF_MINUTE_FILM,
        ),
    ),
    (
        "durée par défaut du fragment",
        lambda beyond: fragmented(
            fragment(run(frames=HALF_FRAMES), default=FRAME),
            fragment(run(frames=HALF_FRAMES + beyond), default=FRAME),
            extends=extensions(default=1),
        ),
    ),
    (
        "durée par défaut de la piste",
        lambda beyond: fragmented(
            fragment(run(frames=HALF_FRAMES)),
            fragment(run(frames=HALF_FRAMES + beyond)),
            extends=extensions(default=FRAME),
        ),
    ),
]


@pytest.mark.parametrize(
    "declared",
    [declared for _, declared in DECLARED_DURATIONS],
    ids=[way for way, _ in DECLARED_DURATIONS],
)
def test_une_video_de_3_min_est_acceptee(declared: Callable[[int], bytes]) -> None:
    validate_video(video_upload(declared(0)))


@pytest.mark.parametrize(
    "declared",
    [declared for _, declared in DECLARED_DURATIONS],
    ids=[way for way, _ in DECLARED_DURATIONS],
)
def test_une_video_de_plus_de_3_min_est_refusee(declared: Callable[[int], bytes]) -> None:
    """Le plus petit pas au-delà de la borne suffit, quelle que soit la voie qui déclare la durée
    (`DECLARED_DURATIONS`) : la plus longue est retenue."""
    with pytest.raises(ValidationError) as refusal:
        validate_video(video_upload(declared(1)))

    assert (refusal.value.code, refusal.value.message) == (
        "video_too_long",
        strings.VIDEO_TOO_LONG,
    )


def test_une_video_valide_reste_prete_a_etre_lue_depuis_le_debut() -> None:
    """`Storage.save` attend un fichier « ready to be read from the beginning », comme pour
    l'original d'une image (`test_images.py`)."""
    video = video_upload(MP4)

    validate_video(video)

    assert video.tell() == 0


# La tabulation, le saut de ligne et le retour chariot, par leur code : la signature d'un fichier
# WebVTT admet après elle une espace, l'un d'eux ou la fin du fichier (W3C WebVTT §6.1,
# algorithme d'analyse).
TAB, LF, CR = bytes([9]), bytes([10]), bytes([13])

# Des sous-titres valides : la signature, une ligne vide, puis un repère.
CAPTIONS = LF.join([b"WEBVTT", b"", b"00:00.000 --> 00:02.000", b"Bonjour.", b""])
CUES = CAPTIONS.removeprefix(b"WEBVTT")


def captions_upload(content: bytes = CAPTIONS, name: str = "sous-titres.vtt") -> SimpleUploadedFile:
    """`content` téléversé sous le nom `name`, tel que l'admin le reçoit."""
    return SimpleUploadedFile(name, content, "text/vtt")


def captions_of_size(size: int, filler: bytes = b"a") -> bytes:
    """`CAPTIONS`, puis `filler` répété jusqu'à `size` octets exactement."""
    return CAPTIONS + filler * (size - len(CAPTIONS))


# Ce que des sous-titres acceptent : la signature suivie de chacune de ses fins admises, la marque
# d'ordre d'octets, et la borne du poids atteinte sans être dépassée.
ACCEPTED_CAPTIONS = [
    ("signature et repères", captions_upload(CAPTIONS)),
    ("signature seule", captions_upload(b"WEBVTT")),
    ("signature titrée", captions_upload(b"WEBVTT - Projet" + CUES)),
    ("signature et tabulation", captions_upload(b"WEBVTT" + TAB + b"Projet" + CUES)),
    ("fins de ligne CR LF", captions_upload(CAPTIONS.replace(LF, CR + LF))),
    ("marque d'ordre d'octets", captions_upload(codecs.BOM_UTF8 + CAPTIONS)),
    ("256 Ko", captions_upload(captions_of_size(MAX_CAPTIONS_SIZE))),
]

# Les formes de sous-titres qui ne sont pas un fichier WebVTT en UTF-8.
NOT_ACCEPTED_CAPTIONS = [
    ("signature prolongée", captions_upload(b"WEBVTTX" + CUES)),
    ("signature en minuscules", captions_upload(b"webvtt" + CUES)),
    ("signature et saut de page", captions_upload(b"WEBVTT" + bytes([12]) + CUES)),
    ("fichier vide", captions_upload(b"")),
    (
        "SubRip",
        captions_upload(LF.join([b"1", b"00:00:00,000 --> 00:00:02,000", b"Bonjour.", b""])),
    ),
    ("Latin-1", captions_upload(CAPTIONS + "Été.".encode("latin-1"))),
    ("UTF-16", captions_upload(CAPTIONS.decode().encode("utf-16"))),
]


@pytest.mark.parametrize(
    "file", [file for _, file in ACCEPTED_CAPTIONS], ids=[form for form, _ in ACCEPTED_CAPTIONS]
)
def test_des_sous_titres_webvtt_en_utf_8_sont_acceptes(file: SimpleUploadedFile) -> None:
    validate_captions(file)


@pytest.mark.parametrize(
    "file",
    [file for _, file in NOT_ACCEPTED_CAPTIONS],
    ids=[form for form, _ in NOT_ACCEPTED_CAPTIONS],
)
def test_des_sous_titres_qui_ne_sont_pas_un_fichier_webvtt_en_utf_8_sont_refuses(
    file: SimpleUploadedFile,
) -> None:
    with pytest.raises(ValidationError) as refusal:
        validate_captions(file)

    assert (refusal.value.code, refusal.value.message) == (
        "captions_format_unsupported",
        strings.CAPTIONS_FORMAT_UNSUPPORTED,
    )


@pytest.mark.parametrize("filler", [b"a", bytes([0xFF])], ids=["WebVTT", "pas en UTF-8"])
def test_des_sous_titres_de_plus_de_256_ko_sont_refuses(filler: bytes) -> None:
    """Le poids d'abord : un fichier trop lourd n'est pas lu, quel qu'il soit."""
    with pytest.raises(ValidationError) as refusal:
        validate_captions(captions_upload(captions_of_size(MAX_CAPTIONS_SIZE + 1, filler)))

    assert (refusal.value.code, refusal.value.message) == (
        "captions_too_large",
        strings.CAPTIONS_TOO_LARGE,
    )


def test_des_sous_titres_valides_restent_prets_a_etre_lus_depuis_le_debut() -> None:
    file = captions_upload(CAPTIONS)

    validate_captions(file)

    assert file.tell() == 0


@pytest.mark.parametrize(
    ("message", "bound"),
    [
        (strings.VIDEO_TOO_LARGE, f"{MAX_SIZE // MB} Mo au plus"),
        (strings.VIDEO_TOO_LONG, f"{MAX_SECONDS // 60} min au plus"),
        (strings.CAPTIONS_TOO_LARGE, f"{MAX_CAPTIONS_SIZE // 1024} Ko au plus"),
    ],
    ids=["poids d'une vidéo", "durée d'une vidéo", "poids des sous-titres"],
)
def test_chaque_refus_d_une_borne_la_nomme(message: str, bound: str) -> None:
    """Le catalogue ne peut pas lire les bornes du module, qui l'importe : le message les écrit,
    et ce test les tient d'accord, comme celui du côté de la couverture (`test_image_admin.py`)."""
    assert bound in message


# Le nom de stockage de chaque fichier : un identifiant aléatoire, puis un nom fixe — rien de celui
# de l'auteur.
STORED_NAMES = {
    "video": re.compile("videos/[0-9a-f]{32}/video[.]mp4"),
    "captions": re.compile("videos/[0-9a-f]{32}/captions[.]vtt"),
}


@pytest.fixture
def portfolio() -> Project:
    """Le projet de la fabrique, enregistré."""
    return saved(project())


def with_video(owner: Project) -> GalleryImage:
    """Une image de `owner`, enregistrée à la seconde place avec sa vidéo et ses sous-titres, sous
    les noms qu'un auteur leur donne."""
    return saved(
        gallery_image(
            owner,
            position=2,
            video=video_upload(name="vacances-2026.mp4"),
            captions=captions_upload(name="vacances-2026.vtt"),
        )
    )


@pytest.mark.django_db
@pytest.mark.parametrize("field", list(STORED_NAMES))
def test_la_video_et_ses_sous_titres_sont_stockes_sous_un_nom_engendre(
    portfolio: Project, field: str
) -> None:
    """Un nom neuf à chaque téléversement donne une adresse dont le contenu ne change jamais,
    comme pour un original (`test_images.py`)."""
    made = with_video(portfolio)

    assert STORED_NAMES[field].fullmatch(getattr(made, field).name or "")


@pytest.mark.django_db
def test_l_image_qui_porte_une_video_est_son_apercu_traite_comme_toute_image(
    portfolio: Project, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
) -> None:
    """L'original d'une image qui porte une vidéo suit sans changement la chaîne des images : le
    worker en produit les variantes une fois la transaction validée (`test_tasks.py`)."""
    with django_capture_on_commit_callbacks(execute=True):
        made = with_video(portfolio)

    assert processed(made)


@pytest.mark.django_db
def test_supprimer_une_image_supprime_sa_video_et_ses_sous_titres_apres_la_transaction(
    portfolio: Project, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
) -> None:
    """Le bucket est public (ADR 0004) : un fichier que plus rien ne nomme resterait servi."""
    made = with_video(portfolio)
    names = [made.video.name or "", made.captions.name or ""]

    with django_capture_on_commit_callbacks(execute=True):
        made.delete()
        assert stored(names) == [True, True]

    assert stored(names) == [False, False]


# Ce qui remplace ou retire la vidéo ou les sous-titres d'une image enregistrée ; jamais la vidéo
# seule, que ses sous-titres exigent.
CHANGES = [
    ("vidéo remplacée", {"video": video_upload()}),
    ("sous-titres remplacés", {"captions": captions_upload()}),
    ("sous-titres retirés", {"captions": ""}),
    ("vidéo et sous-titres retirés", {"video": "", "captions": ""}),
]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "changes", [changes for _, changes in CHANGES], ids=[change for change, _ in CHANGES]
)
def test_un_fichier_remplace_ou_retire_sort_seul_du_stockage_apres_la_transaction(
    portfolio: Project,
    django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    changes: dict[str, object],
) -> None:
    made = with_video(portfolio)
    names = {field: getattr(made, field).name or "" for field in STORED_NAMES}
    loaded = GalleryImage.objects.get(pk=made.pk)
    for field, value in changes.items():
        setattr(loaded, field, value)

    with django_capture_on_commit_callbacks(execute=True):
        loaded.save()
        assert stored(list(names.values())) == [True, True]

    assert dict(zip(names, stored(list(names.values())), strict=True)) == {
        field: field not in changes for field in names
    }
