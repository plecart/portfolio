"""La vidéo d'une image de galerie, dont l'image est l'aperçu, et ses sous-titres (#291).

La vidéo est gardée telle que déposée, sans réencodage : c'est le fichier que le visiteur lit
(décision 3). Elle est reconnue à son contenu, jamais à son nom : un MP4 dont la piste vidéo est en
H.264 et la piste son, s'il en a une, en AAC, de 50 Mo et 3 min au plus — fragmenté ou non, un
enregistreur pouvant l'écrire en fragments. Le contenu se lit par la bibliothèque standard, sans
ffmpeg ni dépendance (brief de la PR #302) : les boîtes du fichier (ISO/IEC 14496-12) se parcourent
par `seek`, sans le charger en mémoire, et chaque lecture est bornée par la boîte qui la contient et
par le fichier — un fichier malformé est refusé, jamais lu au-delà de sa fin.

Les sous-titres, facultatifs (décision 5), sont un fichier WebVTT en UTF-8, de 256 Ko au plus
(brief de la PR #302).

La vidéo et ses sous-titres sont rangés sous un nom engendré, servis sous leur type, et validés au
téléversement seulement (`MediaField`).
"""

import struct
from collections.abc import Iterable, Iterator, Mapping
from fractions import Fraction
from typing import Any, ClassVar, NamedTuple, cast
from uuid import uuid4

from config import strings
from django import forms
from django.core.exceptions import ValidationError
from django.core.files import File
from django.core.files.uploadedfile import UploadedFile
from django.db.models.fields.files import FieldFile

from content.stored_files import UploadValidatedField

# Les bornes de la décision 3 et du brief de la PR #302 : en octets de 1 024² et de 1 024, ceux
# qu'affiche `filesizeformat` de Django, et en secondes.
MAX_VIDEO_SIZE = 50 * 1024 * 1024
MAX_VIDEO_SECONDS = 3 * 60
MAX_CAPTIONS_SIZE = 256 * 1024

# Les descriptions d'une piste vidéo H.264 (ISO/IEC 14496-15) : ses paramètres hors du flux, ou
# dans le flux.
H264 = (b"avc1", b"avc3")

# L'objet qu'annonce la configuration du décodeur d'un son AAC (ISO/IEC 14496-1,
# `objectTypeIndication`).
AAC = 0x40

# La version et les drapeaux qui ouvrent une boîte « pleine » (`FullBox`), en octets.
FULL_BOX = 4

# Les champs de toute description d'échantillons, en octets : réservés, puis l'index de sa
# référence de données.
SAMPLE_ENTRY = 8

# Les champs de la description d'un son `mp4a`, en octets, avant ses boîtes : ceux de toute
# description d'échantillons, puis ceux du son dans la disposition de la version 0, qui ouvrent
# sur sa version.
SOUND_FIELDS = SAMPLE_ENTRY + 20

# Les champs qu'un en-tête porte après sa version et ses drapeaux (`FULL_BOX`), dans la disposition
# de sa version. Dans `mvhd`, `tkhd` et `mdhd`, deux dates les précèdent, sur 64 bits en version 1 :
# l'échelle de temps et la durée du film dans `mvhd`, celle-ci sur 64 bits en version 1 ;
# l'identifiant de la piste dans `tkhd` ; l'échelle de temps de ses échantillons dans `mdhd`. Dans
# `mehd`, la durée d'un film fragmenté, sur 64 bits en version 1.
MOVIE_HEADER_LAYOUTS = {0: ">8xII", 1: ">16xIQ"}
AFTER_DATES_LAYOUTS = {0: ">8xI", 1: ">16xI"}
EXTENDED_HEADER_LAYOUTS = {0: ">I", 1: ">Q"}

# Les champs facultatifs d'un fragment de piste, chacun par le drapeau qui l'annonce et sa taille en
# octets. Dans `tfhd`, après l'identifiant de la piste : la base des données et l'index de la
# description, puis la durée par défaut des échantillons. Dans `trun`, après le nombre des
# échantillons : la position des données et les drapeaux du premier ; puis, pour chacun, sa durée,
# sa taille, ses drapeaux et le décalage de sa composition.
FRAGMENT_HEADER_FIELDS = {0x01: 8, 0x02: 4}
DEFAULT_DURATION = 0x08
RUN_FIELDS = {0x01: 4, 0x04: 4}
SAMPLE_FIELDS = {0x100: 4, 0x200: 4, 0x400: 4, 0x800: 4}
SAMPLE_DURATION = 0x100

# La signature d'un fichier WebVTT, et ce qui peut la suivre (W3C WebVTT §6.1, algorithme
# d'analyse) : la fin du fichier, une espace, une tabulation, un saut de ligne ou un retour
# chariot, ces trois-là par leur code.
SIGNATURE = "WEBVTT"
SIGNATURE_ENDS = ("", " ", chr(9), chr(10), chr(13))


class Box(NamedTuple):
    """Une boîte du fichier : son type, et les bornes de son contenu en octets depuis le début du
    fichier, sa fin exclue."""

    kind: bytes
    start: int
    end: int


def validate_video(file: File[Any]) -> None:
    """Refuse une vidéo de plus de 50 Mo, qui n'est pas un MP4 H.264 avec ou sans son AAC, ou de
    plus de 3 min.

    Le poids d'abord : un fichier trop lourd n'est pas ouvert. Puis le format, enfin la durée du
    film, la plus longue de celles qu'il déclare (`movie_seconds`). Le fichier est ensuite
    rembobiné : `Storage.save`, qui suit la validation, l'attend lisible depuis le début, comme
    l'original d'une image (`original_extension`).

    Args:
        file: le fichier téléversé.

    Raises:
        ValidationError: code `video_too_large`, `video_format_unsupported` ou `video_too_long`,
            message du catalogue.
    """
    if file.size > MAX_VIDEO_SIZE:
        raise ValidationError(strings.VIDEO_TOO_LARGE, code="video_too_large")
    try:
        seconds = read_movie(file)
    finally:
        file.seek(0)
    if seconds > MAX_VIDEO_SECONDS:
        raise ValidationError(strings.VIDEO_TOO_LONG, code="video_too_long")


def read_movie(file: File[Any]) -> Fraction:
    """La durée du film de `file`, en secondes (`movie_seconds`).

    Chaque boîte du fichier est parcourue, pour qu'une boîte tronquée soit refusée même après le
    film ; le film, `moov`, peut suivre les médias, `mdat`, et les fragments d'un film fragmenté,
    `moof`, le suivent.

    Raises:
        ValidationError: `video_format_unsupported`, pour un fichier qui ne commence pas par
            `ftyp`, n'a pas un et un seul film, dont les pistes ne sont pas une piste vidéo H.264
            et au plus une piste son AAC (`video_track`), ou qui ne déclare aucune durée.
    """
    top = list(boxes(file, 0, file.size))
    movies = [box for box in top if box.kind == b"moov"]
    if not top or top[0].kind != b"ftyp" or len(movies) != 1:
        raise unsupported()
    video = video_track(file, movies[0])
    fragments = [box for box in top if box.kind == b"moof"]
    seconds = movie_seconds(file, movies[0], video, fragments)
    if seconds == 0:
        raise unsupported()
    return seconds


def video_track(file: File[Any], movie: Box) -> Box:
    """La piste vidéo du film, à côté d'au plus une piste son ; les pistes d'une autre nature
    (`hdlr`) — texte, code temporel — ne sont pas jugées.

    Raises:
        ValidationError: `video_format_unsupported`, pour un film qui n'a pas une et une seule
            piste vidéo, en H.264, ou qui a plus d'une piste son, ou une qui n'est pas en AAC.
    """
    videos: list[Box] = []
    sounds = 0
    for track in children(file, movie, b"trak"):
        media = child(file, track, b"mdia")
        handler = child(file, media, b"hdlr")
        # Après un champ réservé.
        nature = read(file, handler.start + FULL_BOX + 4, 4, handler.end)
        if nature == b"vide":
            if sample_entry(file, media).kind not in H264:
                raise unsupported()
            videos.append(track)
        elif nature == b"soun":
            if not is_aac(file, sample_entry(file, media)):
                raise unsupported()
            sounds += 1
    if len(videos) != 1 or sounds > 1:
        raise unsupported()
    return videos[0]


def sample_entry(file: File[Any], media: Box) -> Box:
    """La première description des échantillons d'une piste (`stsd`), après leur nombre ; son
    type est celui du codec.

    Raises:
        ValidationError: `video_format_unsupported`, pour une piste sans description.
    """
    table = child(file, media, b"minf", b"stbl", b"stsd")
    entry = next(boxes(file, table.start + FULL_BOX + 4, table.end), None)
    if entry is None:
        raise unsupported()
    return entry


def is_aac(file: File[Any], entry: Box) -> bool:
    """Si la description `entry` est celle d'un son AAC : `mp4a`, dont la configuration du
    décodeur (`esds`) annonce l'objet AAC.

    Raises:
        ValidationError: `video_format_unsupported`, pour un `mp4a` sans `esds` lisible.
    """
    # ponytail: la version 0 seule — QuickTime en versions 1 et 2 ajoute des champs avant les
    # boîtes, la norme en version 1 (fréquences au-delà de 65 535 Hz) non, et le numéro seul ne
    # dit pas laquelle parle ; les lire si un fichier réel en porte.
    if entry.kind != b"mp4a" or read(file, entry.start + SAMPLE_ENTRY, 2, entry.end) != bytes(2):
        return False
    esds = child(file, entry._replace(start=entry.start + SOUND_FIELDS), b"esds")
    return object_type(file, esds) == AAC


def object_type(file: File[Any], esds: Box) -> int:
    """L'objet qu'annonce la configuration du décodeur dans `esds` (ISO/IEC 14496-1).

    Après la version et les drapeaux, le descripteur ES : son identifiant, ses drapeaux et les
    champs qu'ils annoncent ; puis le descripteur de la configuration, dont l'objet est le premier
    octet.
    """
    position = descriptor(file, esds.start + FULL_BOX, esds.end, 3)
    flags = read(file, position + 2, 1, esds.end)[0]
    position += 3
    # Les champs facultatifs, dans l'ordre : le flux dont il dépend, une adresse précédée de sa
    # longueur, le flux de son horloge.
    if flags & 0x80:
        position += 2
    if flags & 0x40:
        position += 1 + read(file, position, 1, esds.end)[0]
    if flags & 0x20:
        position += 2
    position = descriptor(file, position, esds.end, 4)
    return read(file, position, 1, esds.end)[0]


def descriptor(file: File[Any], position: int, end: int, tag: int) -> int:
    """Le début du contenu du descripteur `tag` posé à `position` : après son étiquette et sa
    taille, écrite sur un à quatre octets dont le bit fort annonce le suivant.

    Raises:
        ValidationError: `video_format_unsupported`, pour un autre descripteur, ou une taille
            plus longue que quatre octets.
    """
    if read(file, position, 1, end)[0] != tag:
        raise unsupported()
    for length in range(1, 5):
        if not read(file, position + length, 1, end)[0] & 0x80:
            return position + length + 1
    raise unsupported()


def movie_seconds(file: File[Any], movie: Box, video: Box, fragments: Iterable[Box]) -> Fraction:
    """La durée du film en secondes : la plus longue de celles qu'il déclare. Son en-tête, `mvhd` ;
    pour un film fragmenté (`mvex`), dont `mvhd` peut annoncer 0, aussi `mehd` s'il existe, et la
    somme des durées des échantillons de sa piste vidéo dans ses fragments (`fragments_seconds`).

    Raises:
        ValidationError: `video_format_unsupported`, pour un en-tête d'une version autre que 0 ou
            1, ou une échelle de temps nulle.
    """
    timescale, duration = versioned(file, child(file, movie, b"mvhd"), MOVIE_HEADER_LAYOUTS)
    durations = [as_seconds(duration, timescale)]
    extends = next(children(file, movie, b"mvex"), None)
    if extends is not None:
        for header in children(file, extends, b"mehd"):
            (duration,) = versioned(file, header, EXTENDED_HEADER_LAYOUTS)
            durations.append(as_seconds(duration, timescale))
        durations.append(fragments_seconds(file, extends, video, fragments))
    return max(durations)


def fragments_seconds(
    file: File[Any], extends: Box, video: Box, fragments: Iterable[Box]
) -> Fraction:
    """La somme des durées des échantillons de la piste `video` dans `fragments`, en secondes.

    La piste se reconnaît dans chaque fragment à son identifiant (`tkhd`). Chaque échantillon dure
    ce que son `trun` annonce, sinon la durée par défaut de son fragment (`tfhd`), sinon celle de
    sa piste (`trex`, dans `extends`) ; la somme se compte dans l'échelle de temps de la piste
    (`mdhd`).

    Raises:
        ValidationError: `video_format_unsupported`, pour une piste vidéo à qui manque `tkhd`, `mdhd`
            ou `trex`, un fragment de piste sans `tfhd`, ou des échantillons qui débordent de leur
            `trun`.
    """
    (track_id,) = versioned(file, child(file, video, b"tkhd"), AFTER_DATES_LAYOUTS)
    (timescale,) = versioned(file, child(file, video, b"mdia", b"mdhd"), AFTER_DATES_LAYOUTS)
    default = track_default_duration(file, extends, track_id)
    total = 0
    for fragment in fragments:
        for track in children(file, fragment, b"traf"):
            owner, duration = fragment_header(file, child(file, track, b"tfhd"), default)
            if owner == track_id:
                total += sum(
                    run_duration(file, run, duration) for run in children(file, track, b"trun")
                )
    return as_seconds(total, timescale)


def track_default_duration(file: File[Any], extends: Box, track_id: int) -> int:
    """La durée par défaut des échantillons de la piste `track_id`, dans son `trex`.

    Raises:
        ValidationError: `video_format_unsupported`, pour une piste sans `trex`.
    """
    for defaults in children(file, extends, b"trex"):
        # Après la version et les drapeaux : l'identifiant de la piste, l'index de sa
        # description, puis la durée.
        fields = read(file, defaults.start + FULL_BOX, 12, defaults.end)
        owner, _, duration = struct.unpack(">III", fields)
        if owner == track_id:
            return duration
    raise unsupported()


def fragment_header(file: File[Any], header: Box, default: int) -> tuple[int, int]:
    """L'identifiant de la piste d'un fragment de piste (`tfhd`), et la durée par défaut de ses
    échantillons : la sienne si ses drapeaux l'annoncent, `default` sinon."""
    flags = box_flags(file, header)
    position = header.start + FULL_BOX
    (owner,) = struct.unpack(">I", read(file, position, 4, header.end))
    if flags & DEFAULT_DURATION:
        position += 4 + flagged_size(flags, FRAGMENT_HEADER_FIELDS)
        (default,) = struct.unpack(">I", read(file, position, 4, header.end))
    return owner, default


def run_duration(file: File[Any], run: Box, default: int) -> int:
    """La durée des échantillons d'un `trun` : la somme des leurs si ses drapeaux l'annoncent,
    `default` chacun sinon.

    Raises:
        ValidationError: `video_format_unsupported`, pour des échantillons qui débordent de la
            boîte.
    """
    flags = box_flags(file, run)
    (count,) = struct.unpack(">I", read(file, run.start + FULL_BOX, 4, run.end))
    position = run.start + FULL_BOX + 4 + flagged_size(flags, RUN_FIELDS)
    size = flagged_size(flags, SAMPLE_FIELDS)
    # Lus même quand leur durée est celle par défaut : un `trun` qui annonce plus d'échantillons
    # qu'il n'en porte est refusé.
    samples = read(file, position, count * size, run.end)
    if not flags & SAMPLE_DURATION:
        return count * default
    # La durée ouvre les champs de chaque échantillon.
    return sum(duration for (duration,) in struct.iter_unpack(f">I{size - 4}x", samples))


def versioned(file: File[Any], header: Box, layouts: Mapping[int, str]) -> tuple[int, ...]:
    """Les champs de l'en-tête `header` après sa version et ses drapeaux, lus dans la disposition
    que `layouts` donne à sa version.

    Raises:
        ValidationError: `video_format_unsupported`, pour une version absente de `layouts`.
    """
    layout = layouts.get(read(file, header.start, 1, header.end)[0])
    if layout is None:
        raise unsupported()
    return struct.unpack(
        layout, read(file, header.start + FULL_BOX, struct.calcsize(layout), header.end)
    )


def box_flags(file: File[Any], box: Box) -> int:
    """Les drapeaux d'une boîte pleine : les trois octets qui suivent sa version."""
    return int.from_bytes(read(file, box.start + 1, FULL_BOX - 1, box.end), "big")


def flagged_size(flags: int, fields: Mapping[int, int]) -> int:
    """La taille en octets des champs que `flags` annoncent, parmi `fields` : chacun par son
    drapeau et sa taille."""
    return sum(size for flag, size in fields.items() if flags & flag)


def as_seconds(duration: int, timescale: int) -> Fraction:
    """`duration` unités d'une échelle de temps de `timescale` unités par seconde, en secondes.

    Raises:
        ValidationError: `video_format_unsupported`, pour une échelle nulle.
    """
    if timescale == 0:
        raise unsupported()
    return Fraction(duration, timescale)


def children(file: File[Any], parent: Box, kind: bytes) -> Iterator[Box]:
    """Les boîtes de type `kind` posées dans `parent`, dans l'ordre."""
    return (box for box in boxes(file, parent.start, parent.end) if box.kind == kind)


def child(file: File[Any], parent: Box, *path: bytes) -> Box:
    """La première boîte de type `path[0]` dans `parent`, puis de type `path[1]` dans celle-ci,
    et ainsi de suite.

    Raises:
        ValidationError: `video_format_unsupported`, s'il en manque une.
    """
    box = parent
    for kind in path:
        found = next(children(file, box, kind), None)
        if found is None:
            raise unsupported()
        box = found
    return box


def boxes(file: File[Any], start: int, end: int) -> Iterator[Box]:
    """Les boîtes posées de `start` à `end`, dans l'ordre.

    Une taille de 1 s'écrit sur 64 bits après le type ; une taille nulle court jusqu'à `end`.
    Chaque boîte avance d'au moins son en-tête : le parcours finit toujours.

    Raises:
        ValidationError: `video_format_unsupported`, pour une boîte plus petite que son en-tête,
            ou dont l'en-tête ou le contenu sort de `end` ou du fichier.
    """
    position = start
    while position < end:
        size, kind = struct.unpack(">I4s", read(file, position, 8, end))
        header = 8
        if size == 1:
            (size,) = struct.unpack(">Q", read(file, position + 8, 8, end))
            header = 16
        elif size == 0:
            size = end - position
        if not header <= size <= end - position:
            raise unsupported()
        yield Box(kind, position + header, position + size)
        position += size


def read(file: File[Any], position: int, length: int, end: int) -> bytes:
    """Les `length` octets de `file` depuis `position`.

    Raises:
        ValidationError: `video_format_unsupported`, s'ils sortent de `end` ou du fichier.
    """
    if position + length > end:
        raise unsupported()
    file.seek(position)
    data: bytes = file.read(length)
    if len(data) != length:
        raise unsupported()
    return data


def unsupported() -> ValidationError:
    """Le refus d'un fichier qui n'est pas un MP4 H.264 avec ou sans son AAC."""
    return ValidationError(strings.VIDEO_FORMAT_UNSUPPORTED, code="video_format_unsupported")


def validate_captions(file: File[Any]) -> None:
    """Refuse des sous-titres de plus de 256 Ko, ou qui ne sont pas un fichier WebVTT en UTF-8 :
    du texte UTF-8, marque d'ordre d'octets tolérée, qui commence par sa signature.

    Le poids d'abord : un fichier trop lourd n'est pas lu. Puis le fichier entier, rembobiné
    ensuite, comme une vidéo.

    Args:
        file: le fichier téléversé.

    Raises:
        ValidationError: code `captions_too_large` ou `captions_format_unsupported`, message du
            catalogue.
    """
    if file.size > MAX_CAPTIONS_SIZE:
        raise ValidationError(strings.CAPTIONS_TOO_LARGE, code="captions_too_large")
    file.seek(0)
    try:
        text: str = file.read().decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise captions_unsupported() from error
    finally:
        file.seek(0)
    after = text[len(SIGNATURE) : len(SIGNATURE) + 1]
    if not text.startswith(SIGNATURE) or after not in SIGNATURE_ENDS:
        raise captions_unsupported()


def captions_unsupported() -> ValidationError:
    """Le refus de sous-titres qui ne sont pas un fichier WebVTT en UTF-8."""
    return ValidationError(strings.CAPTIONS_FORMAT_UNSUPPORTED, code="captions_format_unsupported")


class MediaFile(FieldFile):
    """La vidéo ou les sous-titres tels que le modèle les tient : un fichier téléversé, ou celui
    que le stockage garde déjà."""

    def save(self, name: str, content: File[Any], save: bool = True) -> None:
        """Enregistre `content` sous `videos/<identifiant aléatoire>/<nom du champ>`, servi sous
        le type du champ.

        Le nom de l'auteur, `name`, est ignoré, comme celui d'un original (`OriginalFile.save`) :
        un nom neuf à chaque téléversement donne une adresse dont le contenu ne change jamais. Le
        type est posé, jamais celui que le navigateur déclare : `django-storages` prend celui du
        fichier envoyé avant de le deviner d'après le nom (`S3Storage._get_write_parameters`), et
        un navigateur refuse une piste `<track>` que R2 ne sert pas en `text/vtt`.

        Args:
            name: le nom que l'auteur a donné au fichier, ignoré.
            content: le fichier à enregistrer.
            save: enregistrer aussi l'image, comme chez Django.
        """
        field = cast("MediaField", self.field)
        stored_name = f"videos/{uuid4().hex}/{field.stored_name}"
        typed = UploadedFile(content, stored_name, field.content_type, content.size)
        super().save(stored_name, typed, save)


class MediaField(UploadValidatedField):
    """Le champ d'un fichier de la vidéo d'une image : son nom dans son dossier et son type servi
    (`MediaFile.save`), et les types que le sélecteur de fichiers propose ; validé au téléversement
    seulement, comme un original."""

    attr_class = MediaFile
    stored_name: ClassVar[str]
    content_type: ClassVar[str]
    # Un confort, comme pour l'original (`ACCEPTED_TYPES`) : le contenu reste seul juge.
    accept: ClassVar[str]

    def formfield(self, **kwargs: Any) -> forms.Field | None:
        """Le champ de formulaire de Django — celui de l'admin —, sans borne sur la longueur du
        nom du fichier téléversé : le nom de l'auteur n'est pas gardé (`MediaFile.save`). Son
        sélecteur propose `accept`.

        Args:
            kwargs: ceux de `Field.formfield` ; l'admin y passe son widget de fichier.
        """
        defaults: dict[str, Any] = {"max_length": None}
        field = super().formfield(**{**defaults, **kwargs})
        if field is not None:
            field.widget.attrs["accept"] = self.accept
        return field


class VideoField(MediaField):
    """La vidéo : un MP4, servi en `video/mp4` ; son validateur est `validate_video`."""

    stored_name = "video.mp4"
    content_type = "video/mp4"
    accept = "video/mp4"


class CaptionsField(MediaField):
    """Les sous-titres : un fichier WebVTT, servi en `text/vtt` ; leur validateur est
    `validate_captions`."""

    stored_name = "captions.vtt"
    content_type = "text/vtt"
    # L'extension aussi : le sélecteur la reconnaît même là où le type d'un `.vtt` est inconnu.
    accept = ".vtt,text/vtt"
