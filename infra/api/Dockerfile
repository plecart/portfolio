# Image de l'application `api` — la seule image Python du projet. #15 la publie sur GHCR sans
# en écrire une seconde, #12 la démarre avec une autre commande pour le worker (brief de #4).
#
# Contexte de build : la **racine du dépôt**, pas `infra/api`. L'espace de travail `uv` vit à la
# racine et `uv.lock` ne vaut que pour lui — un contexte réduit à `apps/api` ne pourrait pas
# être installé depuis le verrou.
#
# La version de Python apparaît ici, contrairement au `Makefile` et à la CI, parce qu'une image
# de base la porte dans son nom. Elle est tenue égale à `.python-version` de deux façons : par
# un test qui lit ce fichier (`apps/api/tests/test_infra.py`), et par `uv` lui-même, qui refuse
# de s'installer sur un interpréteur qui ne correspond pas à l'épingle (voir plus bas). C'est le
# traitement déjà retenu côté front pour `.nvmrc` et `engines`.

# Chaque image de base est épinglée par **empreinte**, derrière son étiquette la plus précise : une
# étiquette peut changer de contenu, une empreinte non (guide « Building best practices » de
# Docker). L'étiquette porte la version de correctif (`3.12.14`, pas `3.12`) parce que c'est elle
# qui fait avancer l'épingle : Dependabot (`.github/dependabot.yml`) propose chaque nouvelle
# version, étiquette et empreinte ensemble. La reconstruction d'une même étiquette — correctifs
# Debian seuls — peut ne pas être proposée ; le scan de l'image (#15) couvre ce cas. Les lignes
# `FROM` dépassent donc 100 colonnes : image et empreinte doivent tenir sur la première ligne de
# l'instruction, la seule que lise Dependabot.

# Nommée une fois et réutilisée par `paquets` et `build` : deux `FROM` littéraux finiraient par
# diverger, et l'étage d'exécution est justement celui qu'on relit le moins. Debian 13, la stable
# en cours : Debian 12 est sorti du support de sécurité régulier le 2026-06-11 (ADR 0014).
FROM python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS base

# `paquets` : l'étage que la CI reconstruit à chaque build, sans son cache (`ci.yml`) — les paquets
# de Debian suivent ses dépôts, pas un fichier du dépôt qu'une clé de cache suivrait. L'étage
# `runtime` en part ; `build`, dont seuls des fichiers sortent, part de `base` pour garder le cache
# de ses dépendances.
#
# CVE-2026-124851 (HIGH) : `libzstd1`, lié par `libssl3t64`, est corrigé dans Debian
# (1.5.7+dfsg-1+deb13u1) mais dans aucune image `python:3.12.16-slim-trixie` publiée — relevé le
# 2026-11-28 sur l'empreinte 5b5fe805, qui porte encore 1.5.7+dfsg-1 (et déjà apt 3.0.4, corrigé).
# Monté ici jusqu'à ce qu'une empreinte de l'image de base l'embarque. Le scan ne le dira pas : à
# chaque montée d'empreinte, lire `dpkg-query -W libzstd1` dans la nouvelle image de base, et
# retirer cet étage dès qu'elle porte 1.5.7+dfsg-1+deb13u1.
FROM base AS paquets
RUN apt-get update \
    && apt-get install --only-upgrade --yes --no-install-recommends libzstd1 \
    && rm -rf /var/lib/apt/lists/*

# `uv` dans un étage à lui plutôt que dans un `COPY --from=<image>` : Dependabot ne lit que les
# lignes `FROM`, et une image citée seulement par `COPY --from` ne serait jamais mise à jour.
# Version figée, comme toutes les épingles du dépôt : `latest` ferait dépendre la
# reproductibilité de l'image de la date du build.
FROM ghcr.io/astral-sh/uv:0.13.12@sha256:9a080616fc96583cc7014041433121eec66b0e00d255a25b4d9ba81397716fbb AS uv


FROM base AS build

COPY --from=uv /uv /bin/uv

# UV_PYTHON_DOWNLOADS=0 : l'interpréteur de l'image de base suffit. Conséquence utile — combiné
#   au `.python-version` copié ci-dessous, `uv` échoue si l'image de base dérive de l'épingle,
#   au lieu de télécharger silencieusement la bonne version et de masquer l'écart.
# UV_COMPILE_BYTECODE=1 : les `.pyc` sont produits au build, pas au démarrage du conteneur.
#
# Pas de `UV_LINK_MODE` ici : ce réglage sert quand le cache `uv` est monté depuis un autre
# système de fichiers (`--mount=type=cache`), ce que cet étage ne fait pas — le cache vit dans
# la même couche que sa cible, et les liens physiques y fonctionnent.
ENV UV_PYTHON_DOWNLOADS=0 \
    UV_COMPILE_BYTECODE=1

WORKDIR /app

# Les dépendances dans leur propre couche : elles changent rarement, le code à chaque commit.
# Seul un manifeste modifié invalide cette couche — c'est ce qui rend le cache de la CI utile.
#
# `--no-install-workspace` et non `--no-install-project` : c'est un espace de travail. `--frozen`
# ici et `--locked` à l'étape suivante, comme la documentation de `uv` le prescrit pour ce cas —
# le verrou ne peut être vérifié qu'une fois tous les manifestes des membres présents.
COPY .python-version pyproject.toml uv.lock ./
COPY apps/api/pyproject.toml apps/api/pyproject.toml
RUN uv sync --frozen --no-dev --no-install-workspace

COPY apps/api apps/api
RUN uv sync --locked --no-dev

# Les fichiers statiques de l'admin, collectés pour que WhiteNoise les serve (ADR 0014).
# `collectstatic` charge les réglages, donc `Env.load()` : il reçoit des valeurs factices, le
# temps de cette seule commande. Le build n'attend aucun secret, et rien de ceci ne reste dans
# l'image — une variable de `RUN`, pas un `ENV`. Les adresses visent `.invalid`, qui ne se résout
# nulle part (RFC 2606).
RUN SECRET_KEY=valeur-factice-du-build-qui-ne-signe-rien-hors-de-cette-commande \
    ALLOWED_HOSTS='["build.invalid"]' \
    CORS_ALLOWED_ORIGINS='["https://build.invalid"]' \
    DATABASE_URL=postgresql://build@base.invalid/build \
    REDIS_URL=redis://cache.invalid/0 \
    .venv/bin/python apps/api/manage.py collectstatic --noinput


FROM paquets AS runtime

# Rien de l'étage de build ne traverse, sinon l'environnement et le code : ni `uv`, ni son cache,
# ni les outils de développement, écartés par `--no-dev`.
#
# `apps/api` est copié parce que le membre est installé en mode éditable : l'environnement y
# renvoie au lieu d'en garder une copie. C'est aussi ce qui permet au Compose de développement de
# monter le code de l'hôte par-dessus et d'obtenir un rechargement à chaud.
COPY --from=build /app/.venv /app/.venv
COPY --from=build /app/apps/api /app/apps/api
COPY infra/api/entrypoint.sh /usr/local/bin/entrypoint.sh

# PYTHONUNBUFFERED : sans lui, les journaux de démarrage restent dans le tampon et n'apparaissent
# dans `docker logs` qu'après coup — donc jamais quand on en a besoin (cadrage §6.7).
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1

# Utilisateur non root, sans shell de connexion. `media` est créé ici, et non par le volume :
# un volume nommé hérite du propriétaire du dossier qu'il recouvre dans l'image — créé par Docker
# à la volée, il appartiendrait à `root` et l'application ne pourrait pas y écrire.
RUN useradd --system --create-home --shell /usr/sbin/nologin api \
    && mkdir -p /app/media \
    && chown -R api:api /app \
    && chmod +x /usr/local/bin/entrypoint.sh

# Après le `chown` : les fichiers servis restent à `root`, en lecture seule pour l'application.
# `index.html`, compilé par `make web-build`, est le gabarit du site (ADR 0011, ADR 0030), que
# lisent à ce chemin la vue des fiches et celles de `/sitemap.xml` et `/llms.txt`.
COPY --from=build /app/static /app/static
COPY apps/web/dist/index.html /app/web/index.html

WORKDIR /app/apps/api
USER api

EXPOSE 8000

# `gunicorn` par défaut : l'image est déjà celle de la production (ADR 0001, « Serveur WSGI »).
# Le Compose de développement remplace cette commande par `runserver`, il ne change pas d'image.
ENTRYPOINT ["entrypoint.sh"]
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000"]
