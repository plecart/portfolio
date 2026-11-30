"""Une image de galerie peut porter une vidéo, dont elle est l'aperçu, et ses sous-titres, qui
exigent la vidéo (#291). Deux colonnes vides pour les images déjà là.
"""

from django.db import migrations, models

import content.videos


class Migration(migrations.Migration):
    dependencies = [
        ("content", "0008_number_projects"),
    ]

    operations = [
        migrations.AddField(
            model_name="galleryimage",
            name="captions",
            field=content.videos.CaptionsField(
                blank=True,
                upload_to="",
                validators=[content.videos.validate_captions],
                verbose_name="sous-titres",
            ),
        ),
        migrations.AddField(
            model_name="galleryimage",
            name="video",
            field=content.videos.VideoField(
                blank=True,
                upload_to="",
                validators=[content.videos.validate_video],
                verbose_name="vidéo",
            ),
        ),
        migrations.AddConstraint(
            model_name="galleryimage",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("captions", ""),
                    models.Q(("video", ""), _negated=True),
                    _connector="OR",
                ),
                name="content_galleryimage_captions_need_video",
                violation_error_code="captions_without_video",
                violation_error_message="Seule une vidéo porte des sous-titres.",
            ),
        ),
    ]
