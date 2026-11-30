"""Tests de la vidéo d'une image de galerie et de ses sous-titres (#291) : leur validation, à leur
contenu et jamais à leur nom (décision 3), leur nom de stockage et leur retrait du stockage.

Les MP4 sont assemblés ici, boîte par boîte (ISO/IEC 14496-12), réduits à ce que la validation
lit : aucun fichier binaire n'est commité, et chaque cas ne change qu'une boîte ou un champ d'un
MP4 valide.
"""

import codecs
import re
import struct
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


def track(handler: bytes, *entries: bytes) -> bytes:
    """Une piste : sa nature (`hdlr`) et les descriptions de ses échantillons (`stsd`)."""
    return media_track(box(b"hdlr", struct.pack(">II4s12x", 0, 0, handler), bytes(1)), *entries)


def media_track(nature: bytes, *entries: bytes) -> bytes:
    """Une piste dont `nature` tient lieu de `hdlr`, puis les descriptions de ses échantillons."""
    descriptions = box(b"stsd", struct.pack(">II", 0, len(entries)), *entries)
    return box(b"trak", box(b"mdia", nature, box(b"minf", box(b"stbl", descriptions))))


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
    """`moov` : l'en-tête du film, de 30 s par défaut, puis ses pistes."""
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


@pytest.mark.parametrize("version", [0, 1], ids=["sur 32 bits", "sur 64 bits"])
def test_une_video_de_3_min_est_acceptee(version: int) -> None:
    header = movie_header(MAX_SECONDS * TIMESCALE, version=version)

    validate_video(video_upload(FILE_TYPE + movie(VIDEO, header=header) + MEDIA))


@pytest.mark.parametrize("version", [0, 1], ids=["sur 32 bits", "sur 64 bits"])
def test_une_video_de_plus_de_3_min_est_refusee(version: int) -> None:
    """Un millième de seconde au-delà de la borne suffit."""
    header = movie_header(MAX_SECONDS * TIMESCALE + 1, version=version)

    with pytest.raises(ValidationError) as refusal:
        validate_video(video_upload(FILE_TYPE + movie(VIDEO, header=header) + MEDIA))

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
# WebVTT admet après elle une espace, l'un d'eux ou la fin du fichier (W3C WebVTT §4.1).
TAB, LF, CR = bytes([9]), bytes([10]), bytes([13])

# Des sous-titres valides : la signature, une ligne vide, puis un repère.
CAPTIONS = LF.join([b"WEBVTT", b"", b"00:00.000 --> 00:02.000", b"Bonjour.", b""])
CUES = CAPTIONS.removeprefix(b"WEBVTT")


def captions_upload(content: bytes = CAPTIONS, name: str = "sous-titres.vtt") -> SimpleUploadedFile:
    """`content` téléversé sous le nom `name`, tel que l'admin le reçoit."""
    return SimpleUploadedFile(name, content, "text/vtt")


# Ce que des sous-titres acceptent : la signature suivie de chacune de ses fins admises, la marque
# d'ordre d'octets, et la borne du poids atteinte sans être dépassée.
ACCEPTED_CAPTIONS = [
    ("signature et repères", captions_upload(CAPTIONS)),
    ("signature seule", captions_upload(b"WEBVTT")),
    ("signature titrée", captions_upload(b"WEBVTT - Projet" + CUES)),
    ("signature et tabulation", captions_upload(b"WEBVTT" + TAB + b"Projet" + CUES)),
    ("fins de ligne CR LF", captions_upload(CAPTIONS.replace(LF, CR + LF))),
    ("marque d'ordre d'octets", captions_upload(codecs.BOM_UTF8 + CAPTIONS)),
    ("256 Ko", captions_upload(CAPTIONS + b"a" * (MAX_CAPTIONS_SIZE - len(CAPTIONS)))),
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
        validate_captions(
            captions_upload(CAPTIONS + filler * (MAX_CAPTIONS_SIZE + 1 - len(CAPTIONS)))
        )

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
