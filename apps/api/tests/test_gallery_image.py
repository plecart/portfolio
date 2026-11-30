"""Tests de l'image de galerie : plusieurs par projet, l'ordre qu'elle stocke, ce que la
suppression du projet en fait, et ses sous-titres, qui exigent sa vidéo. Ce qu'elle partage avec
la couverture est éprouvé dans `test_images.py`, sa vidéo dans `test_videos.py`."""

import pytest
from config import strings
from content.models import GalleryImage, Project
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import IntegrityError, transaction
from factories import gallery_image, project, saved
from refusals import refusals
from test_videos import captions_upload


@pytest.fixture
def portfolio() -> Project:
    """Le projet de la fabrique, enregistré."""
    return saved(project())


@pytest.mark.django_db
def test_une_image_de_galerie_exige_sa_position(portfolio: Project) -> None:
    """Le modèle ne choisit aucune position : l'écran Projet la pose, par le glisser-déposer ou la
    suivante pour une ligne neuve (D55)."""
    with pytest.raises(ValidationError) as refusal:
        gallery_image(portfolio, position=None).full_clean()

    assert [code for code, _ in refusals(refusal.value, "position")] == ["null"]


@pytest.mark.django_db
def test_la_galerie_d_un_projet_se_lit_dans_l_ordre_de_ses_positions(portfolio: Project) -> None:
    """L'ordre stocké est celui de l'admin : par position, puis dans l'ordre de saisie — aucune
    unicité ne lit le projet, deux images peuvent partager une position. Trois ordres qui
    divergent : position, clé, écriture en table."""
    for key, caption, position in ((1, "bilan", 2), (3, "stack", 1), (2, "contexte", 1)):
        saved(gallery_image(portfolio, pk=key, caption=caption, position=position))

    assert [image.caption for image in portfolio.gallery.all()] == ["contexte", "stack", "bilan"]


@pytest.mark.django_db
def test_un_projet_supprime_emporte_sa_galerie(portfolio: Project) -> None:
    saved(gallery_image(portfolio))
    saved(gallery_image(portfolio, position=2))

    portfolio.delete()

    assert not GalleryImage.objects.exists()


@pytest.mark.django_db
def test_des_sous_titres_sans_video_sont_refuses_avec_le_message_du_catalogue(
    portfolio: Project,
) -> None:
    """Ils n'ont rien à accompagner : un seul refus, celui de la contrainte, qui ne vise aucun
    champ — l'admin l'affiche en tête de la ligne."""
    with pytest.raises(ValidationError) as refusal:
        gallery_image(portfolio, captions=captions_upload()).full_clean()

    assert refusal.value.error_dict.keys() == {NON_FIELD_ERRORS}
    assert refusals(refusal.value) == [("captions_without_video", strings.CAPTIONS_WITHOUT_VIDEO)]


@pytest.mark.django_db
def test_la_base_refuse_des_sous_titres_sans_video(portfolio: Project) -> None:
    """Pour une ligne écrite hors de l'admin, sous le nom de sa contrainte."""
    made = gallery_image(portfolio, captions="videos/abc/captions.vtt")

    with (
        pytest.raises(IntegrityError, match="content_galleryimage_captions_need_video"),
        transaction.atomic(),
    ):
        made.save()
