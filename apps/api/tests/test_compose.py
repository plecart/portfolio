"""Tests des fichiers Compose : celui du poste, celui de la production, et l'invariant que
l'ADR 0012 tient entre les deux — mêmes images, même point d'entrée, mêmes services de données, et
le même `worker` (D60, ADR 0016).

Comme `test_infra.py`, ces tests lisent des fichiers sans démarrer de conteneur, avec l'analyseur
YAML : c'est la valeur que Compose lira qui compte. Qu'un fichier se résolve est prouvé par
`make compose-config`, porte du job `infra` ; que la pile démarre, par la pile qu'on regarde tourner
— la production ne démarre que sur le VPS. Les images tierces qu'ils citent, épinglées et suivies
par Dependabot, ont leurs tests dans `test_supply_chain.py`.
"""

import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast

import pytest
import yaml
from config.env import Env
from containers import POSTGRES_IMAGE
from system_commands import REPOSITORY_ROOT, make_dry_run
from test_env import declared_variables
from test_infra import COMPOSE_DEV, IMAGE_DOCKERFILES, PUBLISH_PREFIX
from test_supply_chain import compose_services

COMPOSE_PROD = COMPOSE_DEV.with_name("compose.yml")
PROD_ENV_EXAMPLE = COMPOSE_DEV.with_name("prod.env.example")
COMPOSE_BY_ENVIRONMENT = {"développement": COMPOSE_DEV, "production": COMPOSE_PROD}

# La surcharge de la fumée de la pile complète, que `make smoke` démarre (#26).
SMOKE_OVERLAY = REPOSITORY_ROOT / "apps" / "web" / "smoke" / "compose.yml"

# Chaque appel de Compose d'une commande, et le nom de projet qu'il porte — `None` s'il n'en porte
# pas : Compose prend alors le `name:` du premier fichier.
COMPOSE_PROJECT = re.compile(r"docker compose(?: --project-name (?P<name>[^ ]+))?")

# Les services de données, à la même image dans les deux fichiers (ADR 0012).
DATA_SERVICES = ["postgres", "redis"]

# La commande de Redis dans les deux fichiers : 64 Mo de mémoire au plus, et à la borne l'éviction
# de la clé à durée de vie la moins récemment utilisée (brief de #11, décision 6).
REDIS_COMMAND = ["redis-server", "--maxmemory", "64mb", "--maxmemory-policy", "volatile-lru"]

# Une image du dépôt en production : celle que le job `publish` a poussée sous le préfixe GHCR,
# à l'étiquette du commit que le job de déploiement fixe — jamais `latest`, jamais reconstruite
# pour un environnement (ADR 0012, critères de #16).
DEPLOYED_IMAGE = re.compile(
    rf"^{re.escape(PUBLISH_PREFIX)}(?P<image>[\w-]+):\$\{{IMAGE_TAG:\?[^}}]*\}}$"
)

# Une interpolation Compose : `${NOM…}`, ou `$NOM` sans accolades — que Compose résout aussi, à
# vide s'il manque, sur un simple avertissement (mesuré à la relecture de la PR #69). `$$` échappe
# le `$` destiné au shell du conteneur : les paires se lisent d'abord, et le `$` qui reste derrière
# elles interpole (`$$$X` rend `$` suivi de la valeur de `X`, mesuré).
INTERPOLATION = re.compile(
    r"(?<!\$)(?:\$\$)*\$(?:\{(?P<name>\w+)(?P<modifier>[^}]*)\}|(?P<bare>[A-Za-z_]\w*))"
)

# Les seules interpolations de production qui ne sont pas exigées, sous leur forme exacte : le DSN
# Sentry, vide par défaut — `api` et `worker` ne remontent alors rien (ADR 0027) —, comme dans les
# piles jetables qui tournent sur `prod.env.example`.
OPTIONAL_INTERPOLATIONS = {"${SENTRY_DSN:-}"}

# Ce qu'un service de production ne porte jamais : toute clé qui le rendrait joignable autrement
# que par le réseau du projet — un port publié, le réseau de l'hôte ou d'un autre conteneur, un
# réseau nommé qui pourrait être externe — ou qui reprendrait un autre fichier, hors de la vue de
# cette garde. `cloudflared` est la seule entrée, par une connexion sortante (D45).
EXPOSING_KEYS = ["ports", "network_mode", "networks", "extends"]

# Les clés du fichier qui ajoutent des services ou des réseaux : un réseau déclaré, même `default`,
# peut devenir externe ; un fichier inclus apporte ses propres services.
EXPOSING_TOP_LEVEL_KEYS = ["networks", "include"]

# La sonde de `postgres` doit interroger le **réseau**, pas le socket Unix local. Pendant
# `initdb`, l'image postgres démarre un serveur temporaire avec `listen_addresses=''` : il
# accepte déjà le socket et refuse encore TCP. Mesuré sur `pgvector/pgvector:pg16` dans cet
# état — `pg_isready -U … -d …` rend « accepting connections » (0) quand la même sonde avec
# `-h 127.0.0.1` rend « no response » (2). Sans cet hôte, `service_healthy` peut se déclencher
# alors qu'`api` ne peut joindre personne, et ses migrations échouent au premier `up`.
POSTGRES_PROBE_HOST = "-h 127.0.0.1"

# Ce que `backup` ne reçoit jamais : le mot de passe de l'application, la clé de signature de
# Django, le jeton du Tunnel. Il ne connaît de la base que son rôle en lecture seule (brief de #23,
# décision 9).
BACKUP_FORBIDDEN = {"POSTGRES_PASSWORD", "SECRET_KEY", "TUNNEL_TOKEN"}

# Le compte unique de l'admin : `api` le pose à son démarrage, et le `worker` le reçoit avec
# l'environnement d'`api` (ADR 0016). Aucun autre service.
ADMIN_VARIABLES = {"ADMIN_USERNAME", "ADMIN_PASSWORD"}

# Ce par quoi un service reçoit des valeurs que son `environment` ne nomme pas : un fichier
# d'environnement, un service étendu, un secret ou une configuration de Compose — chacun peut lui
# apporter un secret de l'application (formes mesurées à la relecture de la PR #73). `backup` ne
# reçoit rien que par `environment` (brief de #23, décision 9).
INDIRECT_CHANNELS = ["env_file", "extends", "secrets", "configs"]

# Les adresses que le service `api` reçoit avec les noms de service, et les chemins du conteneur.
# Sur le poste, `env_file` apporte ceux du `.env` — `127.0.0.1`, le gabarit source des aperçus de
# lien sous `apps/web` —, qui ne désignent rien depuis un conteneur, et `environment:` les
# remplace ; en production, rien d'autre ne les apporte, hors le défaut d'`Env` pour le gabarit.
# Absents, ils laissent `docker compose config` vert et ne cassent qu'au démarrage — le gabarit,
# qu'à sa première lecture par la vue des aperçus (`content/link_preview.py`) — d'où ce test.
SERVICE_ADDRESS_OVERRIDES = {
    "DATABASE_URL": "@postgres:5432/",
    "LINK_PREVIEW_TEMPLATE": "/app/web/index.html",
    "MEDIA_ROOT": "/app/media",
    "REDIS_URL": "redis://redis:6379",
}


# Ce que le `worker` partage avec `api`, tel quel : l'image — le même point d'entrée —, le fichier
# d'environnement du poste et les volumes, `media` sur le poste — il lit l'original et écrit les
# variantes sur le stockage d'`api`, le disque sur le poste et R2 en production, sans volume (brief
# de #12, décision 10).
WORKER_SHARED_KEYS = ["image", "env_file", "volumes"]

# Sa commande : un seul processus de traitement, sur un VPS de 2 Go (décision 9, ADR 0023).
WORKER_COMMAND = ["celery", "-A", "config", "worker", "--loglevel", "info", "--concurrency", "1"]

# Sa sonde de production : son propre nœud répond, broker joint (décision 10). `$$` : le `$` va au
# shell de la sonde, qui lit le nom d'hôte du conteneur — celui que Celery donne au nœud.
WORKER_PROBE = "celery -A config inspect ping --destination celery@$$HOSTNAME --timeout 10"

# Son délai propre, plus long que les 5 s des autres sondes (`x-probe-timing`) : la commande charge
# Django avant d'interroger le nœud, dans un conteneur que Pillow peut occuper (décision 10). Il
# couvre les 10 s d'attente du nœud de `WORKER_PROBE`.
WORKER_PROBE_TIMEOUT = "30s"


def worker_findings(text: str) -> list[str]:
    """Ce par quoi le service `worker` d'un fichier Compose s'écarte de ce qu'il doit partager avec
    `api` (brief de #12, décision 10).

    Returns:
        Un constat si `worker` manque ; sinon un par clé de `WORKER_SHARED_KEYS` qui diffère de
        celle d'`api`, un si son `environment` n'est pas exactement celui d'`api` plus
        `STARTUP_STEPS` vide — le point d'entrée ne joue alors aucune étape (`entrypoint.sh`) —,
        un si sa commande n'est pas `WORKER_COMMAND`. Liste vide : le `worker` est conforme.
    """
    services: dict[str, dict[str, Any]] = yaml.safe_load(text)["services"]
    if "worker" not in services:
        return ["worker : absent"]
    api, worker = services["api"], services["worker"]
    findings = [
        f"worker : `{key}` diffère d'`api`"
        for key in WORKER_SHARED_KEYS
        if worker.get(key) != api.get(key)
    ]
    if worker.get("environment") != {**(api.get("environment") or {}), "STARTUP_STEPS": ""}:
        findings.append("worker : `environment` n'est pas celui d'`api` plus `STARTUP_STEPS` vide")
    if worker.get("command") != WORKER_COMMAND:
        findings.append(f"worker : commande {worker.get('command')}")
    return findings


def worker_production_findings(text: str) -> list[str]:
    """Ce qui manque au `worker` du Compose de production : démarrer après qu'`api` a joué les
    migrations et que le broker répond, repartir seul, et sa sonde sur son propre nœud, à son délai
    propre (décision 10).

    Returns:
        Un constat par propriété absente — `depends_on` d'`api` et de `redis` sains,
        `restart: unless-stopped`, une sonde par le shell qui lance `WORKER_PROBE`, son délai
        `WORKER_PROBE_TIMEOUT`, et le rythme des autres sondes (`x-probe-timing`, délai excepté) :
        sans lui, `start_period` et `start_interval` disparaissent, et `up --wait` attend la
        première sonde 30 s. Liste vide : conforme.
    """
    document: dict[str, Any] = yaml.safe_load(text)
    worker: dict[str, Any] = document["services"]["worker"]
    findings: list[str] = []
    dependencies: dict[str, object] = worker.get("depends_on") or {}
    findings += [
        f"worker : n'attend pas que `{service}` soit sain"
        for service in ["api", "redis"]
        if dependencies.get(service) != {"condition": "service_healthy"}
    ]
    if worker.get("restart") != "unless-stopped":
        findings.append(f"worker : `restart` vaut {worker.get('restart')!r}")
    healthcheck: dict[str, Any] = worker.get("healthcheck") or {}
    probe: list[str] = healthcheck.get("test") or []
    if probe[:1] != ["CMD-SHELL"] or WORKER_PROBE not in " ".join(probe[1:]):
        findings.append(f"worker : sonde {probe}")
    if healthcheck.get("timeout") != WORKER_PROBE_TIMEOUT:
        findings.append(f"worker : délai de sonde {healthcheck.get('timeout')!r}")
    timing: dict[str, Any] = document.get("x-probe-timing") or {}
    drifted = [key for key in timing if key != "timeout" and healthcheck.get(key) != timing[key]]
    if not timing or drifted:
        findings.append(f"worker : sonde hors du rythme `x-probe-timing` ({drifted})")
    return findings


def read_services(compose_file: Path) -> dict[str, dict[str, Any]]:
    """Les services d'un fichier Compose du dépôt, par nom — jamais une table vide : un test qui
    parcourt les services passerait à vide sur un fichier qu'on ne sait plus lire."""
    services = compose_services(compose_file.read_text(encoding="utf-8"))
    assert services, f"{compose_file.name} : aucun service lu"
    return cast(dict[str, dict[str, Any]], services)


def on_loopback(port: object) -> bool:
    """Vrai pour un port publié sur `127.0.0.1` seulement : `127.0.0.1:<hôte>:<conteneur>` en
    syntaxe courte — port de l'hôte vide, Docker le choisit —, `host_ip` en syntaxe longue."""
    if isinstance(port, dict):
        return cast(dict[str, object], port).get("host_ip") == "127.0.0.1"
    return str(port).startswith("127.0.0.1:")


def exposure_findings(
    text: str, admitted: Callable[[object], bool] = lambda port: False
) -> list[str]:
    """Ce par quoi un fichier Compose rendrait un service joignable hors du réseau du projet.

    Args:
        text: le fichier Compose.
        admitted: les ports qu'un service peut publier — aucun par défaut, comme en production ;
            ceux du poste pour la pile de la fumée (`on_loopback`).

    Returns:
        Un constat par clé de `EXPOSING_TOP_LEVEL_KEYS` portée par le fichier et par clé de
        `EXPOSING_KEYS` portée par un service — `ports` dès qu'un de ses ports n'est pas admis.
        Liste vide : chaque service, tout entier écrit dans ce fichier, n'a que le réseau privé du
        projet et ses ports admis.
    """
    document: dict[str, Any] = yaml.safe_load(text)
    declared = [f"fichier : {key}" for key in EXPOSING_TOP_LEVEL_KEYS if key in document]
    return declared + [
        f"{name} : {key}"
        for name, service in document["services"].items()
        for key in EXPOSING_KEYS
        if key in service and not (key == "ports" and all(map(admitted, service["ports"])))
    ]


def strings(node: object) -> Iterator[str]:
    """Les chaînes d'un document YAML, à toute profondeur — commentaires exclus par l'analyseur."""
    if isinstance(node, dict):
        for value in cast(dict[object, object], node).values():
            yield from strings(value)
    elif isinstance(node, list):
        for item in cast(list[object], node):
            yield from strings(item)
    elif isinstance(node, str):
        yield node


def interpolations(text: str) -> list[re.Match[str]]:
    """Les interpolations d'un fichier Compose, lues dans ses chaînes — commentaires exclus."""
    return [
        match for value in strings(yaml.safe_load(text)) for match in INTERPOLATION.finditer(value)
    ]


def interpolated_names(node: object) -> set[str]:
    """Les noms des variables qu'interpolent les chaînes d'un document YAML, à toute profondeur."""
    return {
        match["name"] or match["bare"]
        for value in strings(node)
        for match in INTERPOLATION.finditer(value)
    }


def interpolation_findings(text: str) -> list[str]:
    """Les interpolations d'un fichier Compose qui ne sont pas exigées (`${NOM:?…}`) : une variable
    absente y deviendrait une valeur vide ou une valeur par défaut, au lieu d'arrêter Compose — sauf
    celles d'`OPTIONAL_INTERPOLATIONS`, sous leur forme exacte."""
    return [
        match.group()
        for match in interpolations(text)
        if (match["bare"] or not match["modifier"].startswith(":?"))
        and match.group() not in OPTIONAL_INTERPOLATIONS
    ]


def probe_findings(text: str) -> list[str]:
    """Les services d'un fichier Compose qui n'ont pas de sonde à eux — que `up --wait` déclare
    prêts dès qu'ils tournent, même en boucle de redémarrage (mesure : en-tête de
    `infra/compose.yml`). Les images du dépôt et celle de `cloudflared` n'en déclarent aucune : un
    `healthcheck:` sans `test` n'hériterait de rien.

    Returns:
        Un constat par service sans `healthcheck.test`, ou dont la sonde est coupée (`disable`,
        `["NONE"]`). Liste vide : `--wait` attend que chaque service soit sain.
    """
    services: dict[str, dict[str, Any]] = yaml.safe_load(text)["services"]
    probes = {
        name: cast(dict[str, Any], service.get("healthcheck") or {})
        for name, service in services.items()
    }
    return [
        name
        for name, probe in probes.items()
        if not probe.get("test") or probe.get("disable") or probe["test"] == ["NONE"]
    ]


def received_variables(service: dict[str, Any]) -> set[str]:
    """Les variables qu'un service reçoit : les noms de son `environment` — table ou liste, valeur
    écrite ou reprise de l'environnement de Compose (`NOM:` sans valeur, `- NOM`) —, et celles
    qu'interpolent ses valeurs."""
    environment: object = service.get("environment") or {}
    names = (
        set(cast(dict[str, object], environment))
        if isinstance(environment, dict)
        else {str(entry).split("=", 1)[0] for entry in cast(list[object], environment)}
    )
    return names | interpolated_names(service)


def backup_secret_findings(text: str) -> list[str]:
    """Ce par quoi le service `backup` d'un fichier Compose recevrait un secret de l'application.

    Returns:
        Les variables de `BACKUP_FORBIDDEN` qu'il reçoit (`received_variables`), triées, puis les
        clés de `INDIRECT_CHANNELS` qu'il porte. Liste vide : il ne connaît de la base que son rôle.
    """
    service: dict[str, Any] = yaml.safe_load(text)["services"]["backup"]
    forbidden = sorted(received_variables(service) & BACKUP_FORBIDDEN)
    return forbidden + [key for key in INDIRECT_CHANNELS if key in service]


def environment_value(value: str) -> str:
    """Un fichier Compose minimal dont le seul service reçoit une variable de la valeur donnée."""
    return f"services:\n  api:\n    environment:\n      A: '{value}'\n"


# Forme → constat attendu (`True`) ou aucun (`False`).
INTERPOLATION_FORMS = {
    "exigée": (environment_value("${X:?}"), False),
    "exigée, avec message": (environment_value("${X:?absente}"), False),
    "sans modificateur": (environment_value("${X}"), True),
    "valeur par défaut": (environment_value("${X:-d}"), True),
    "exigée si absente seulement": (environment_value("${X?}"), True),
    "sans accolades": (environment_value("redis://redis:6379/$X"), True),
    "accolades échappées": (environment_value("$${X}"), False),
    "nom échappé": (environment_value("$$X"), False),
    "échappement suivi d'un nom": (environment_value("$$$X"), True),
    "deux échappements": (environment_value("$$$$X"), False),
    "DSN Sentry, vide par défaut": (environment_value("${SENTRY_DSN:-}"), False),
    "DSN Sentry, autre défaut": (environment_value("${SENTRY_DSN:-https://x@y/1}"), True),
    "DSN Sentry, sans modificateur": (environment_value("${SENTRY_DSN}"), True),
}


def single_service(block: str, name: str = "caddy") -> str:
    """Un fichier Compose minimal dont le seul service, `name`, porte le bloc donné."""
    return f"services:\n  {name}:\n    image: {name}\n{block}"


# Forme → constat attendu (`True`) ou aucun (`False`).
EXPOSURE_FORMS = {
    "aucune clé de réseau": (single_service(""), False),
    "port exposé au réseau du projet seulement": (single_service('    expose: ["80"]\n'), False),
    "port publié": (single_service('    ports: ["80:80"]\n'), True),
    "port publié, syntaxe longue": (single_service("    ports:\n      - target: 80\n"), True),
    "réseau de l'hôte": (single_service("    network_mode: host\n"), True),
    "réseau d'un autre service": (single_service('    network_mode: "service:api"\n'), True),
    "réseau nommé": (
        single_service("    networks: [bordure]\n") + "networks:\n  bordure: {}\n",
        True,
    ),
    "réseau par défaut redéfini en externe": (
        single_service("") + "networks:\n  default:\n    name: host\n    external: true\n",
        True,
    ),
    "fichier inclus": ("include: [autre.yml]\n" + single_service(""), True),
    "service étendu": (
        single_service("    extends:\n      file: autre.yml\n      service: web\n"),
        True,
    ),
}

# Sous `on_loopback`, les ports admis de la pile de la fumée : forme → constat attendu (`True`) ou
# aucun (`False`).
LOOPBACK_FORMS = {
    "port du poste, choisi par Docker": (single_service('    ports: ["127.0.0.1::80"]\n'), False),
    "port du poste, fixé": (single_service('    ports: ["127.0.0.1:8080:80"]\n'), False),
    "port du poste, syntaxe longue": (
        single_service("    ports:\n      - target: 80\n        host_ip: 127.0.0.1\n"),
        False,
    ),
    "port de toutes les interfaces": (single_service('    ports: ["8080:80"]\n'), True),
    "port du conteneur seul": (single_service('    ports: ["80"]\n'), True),
    "adresse voisine": (single_service('    ports: ["127.0.0.10::80"]\n'), True),
    "syntaxe longue sans adresse": (single_service("    ports:\n      - target: 80\n"), True),
    "un port du poste, un autre de toutes les interfaces": (
        single_service('    ports: ["127.0.0.1::80", "8080:8080"]\n'),
        True,
    ),
    "réseau de l'hôte": (single_service("    network_mode: host\n"), True),
}


# Forme → constat attendu (`True`) ou aucun (`False`).
PROBE_FORMS = {
    "sonde": (single_service('    healthcheck:\n      test: ["CMD", "true"]\n'), False),
    "sonde par le shell": (single_service("    healthcheck:\n      test: true\n"), False),
    "sans sonde": (single_service(""), True),
    "réglages sans commande": (single_service("    healthcheck:\n      interval: 3s\n"), True),
    "sonde coupée": (
        single_service('    healthcheck:\n      test: ["CMD", "true"]\n      disable: true\n'),
        True,
    ),
    "sonde NONE": (single_service('    healthcheck:\n      test: ["NONE"]\n'), True),
}


def backup_service(block: str) -> str:
    """Un fichier Compose minimal dont le seul service, `backup`, porte le bloc donné."""
    return single_service(block, name="backup")


# Forme → constat attendu (`True`) ou aucun (`False`).
BACKUP_SECRET_FORMS = {
    "son rôle seulement": (
        backup_service("    environment:\n      PGPASSWORD: ${BACKUP_POSTGRES_PASSWORD:?}\n"),
        False,
    ),
    "mot de passe de l'application interpolé": (
        backup_service("    environment:\n      PGPASSWORD: ${POSTGRES_PASSWORD:?}\n"),
        True,
    ),
    "clé sans valeur, reprise de l'environnement": (
        backup_service("    environment:\n      SECRET_KEY:\n"),
        True,
    ),
    "liste, nom seul": (backup_service("    environment:\n      - TUNNEL_TOKEN\n"), True),
    "liste, nom et valeur": (backup_service("    environment:\n      - TUNNEL_TOKEN=x\n"), True),
    "interpolé dans la sonde": (
        backup_service("    healthcheck:\n      test: [CMD, echo, $SECRET_KEY]\n"),
        True,
    ),
    "fichier d'environnement": (backup_service("    env_file: [.env]\n"), True),
    "service étendu": (backup_service("    extends: api\n"), True),
    "secret de Compose": (
        backup_service("    secrets: [app]\n")
        + "secrets:\n  app:\n    environment: POSTGRES_PASSWORD\n",
        True,
    ),
    "configuration de Compose": (
        backup_service("    configs: [app]\n")
        + "configs:\n  app:\n    environment: POSTGRES_PASSWORD\n",
        True,
    ),
}


# Un fichier Compose minimal où `worker` reprend `api` par des ancres YAML, comme les deux fichiers
# du dépôt : le recueil éprouve donc aussi la lecture des ancres et de la clé de fusion `<<`.
CONFORMING_WORKER = """\
x-probe-timing: &probe-timing
  interval: 30s
  timeout: 5s
  start_period: 2m
  start_interval: 2s
services:
  api:
    image: depot-api
    env_file: ../.env
    environment: &app-environment
      REDIS_URL: redis://redis:6379/0
    volumes: &app-volumes
      - media:/app/media
  worker:
    image: depot-api
    env_file: ../.env
    environment:
      <<: *app-environment
      STARTUP_STEPS: ""
    command: [celery, -A, config, worker, --loglevel, info, --concurrency, "1"]
    volumes: *app-volumes
    depends_on:
      api:
        condition: service_healthy
      redis:
        condition: service_healthy
    restart: unless-stopped
    healthcheck:
      <<: *probe-timing
      test: [CMD-SHELL, celery -A config inspect ping --destination celery@$$HOSTNAME --timeout 10]
      timeout: 30s
"""

# Forme → (texte remplacé, remplacement, constat attendu). Le texte remplacé est pris dans
# `CONFORMING_WORKER` : une forme qui ne le changerait pas resterait conforme, et son verdict
# attendu la ferait rougir.
WORKER_CHANGES = {
    "conforme": ("", "", False),
    "absent": ("  worker:\n", "  autre:\n", True),
    "autre image": (
        "    image: depot-api\n    env_file: ../.env\n    environment:\n",
        "    image: autre\n    env_file: ../.env\n    environment:\n",
        True,
    ),
    "sans fichier d'environnement": (
        "    env_file: ../.env\n    environment:\n      <<",
        "    environment:\n      <<",
        True,
    ),
    "migre au démarrage": ('STARTUP_STEPS: ""', "STARTUP_STEPS: migrate", True),
    "étapes par défaut": ('      STARTUP_STEPS: ""\n', "", True),
    "variable en moins": ("      <<: *app-environment\n", "", True),
    "variable en plus": ('STARTUP_STEPS: ""', 'STARTUP_STEPS: ""\n      SECRET_KEY: x', True),
    "sans le volume des médias": ("    volumes: *app-volumes\n", "", True),
    "deux processus": ('--concurrency, "1"', '--concurrency, "2"', True),
}

# Forme → (texte remplacé, remplacement, constat attendu), pour la garde de production.
WORKER_PRODUCTION_CHANGES = {
    "conforme": ("", "", False),
    "sans attendre api": ("      api:\n        condition: service_healthy\n", "", True),
    "api démarré seulement": (
        "api:\n        condition: service_healthy",
        "api:\n        condition: service_started",
        True,
    ),
    "sans attendre redis": ("      redis:\n        condition: service_healthy\n", "", True),
    "sans redémarrage": ("    restart: unless-stopped\n", "", True),
    "sonde sans shell": ("[CMD-SHELL, celery", "[CMD, celery", True),
    "sonde de tous les nœuds": (" --destination celery@$$HOSTNAME", "", True),
    "sans sonde": ("    healthcheck:\n", "    autre:\n", True),
    "délai des autres sondes": ("      timeout: 30s\n", "", True),
    "sans le rythme des autres sondes": ("      <<: *probe-timing\n", "", True),
    "délai de grâce raccourci": (
        "      timeout: 30s\n",
        "      timeout: 30s\n      start_period: 0s\n",
        True,
    ),
    "attente du nœud par défaut": (" --timeout 10]", "]", True),
}


def changed_worker(old: str, new: str) -> str:
    """`CONFORMING_WORKER`, `old` remplacé par `new` — exactement une fois ; tel quel si `old` est
    vide."""
    if not old:
        return CONFORMING_WORKER
    assert CONFORMING_WORKER.count(old) == 1, old
    return CONFORMING_WORKER.replace(old, new)


@pytest.mark.parametrize(
    ("old", "new", "expected"), WORKER_CHANGES.values(), ids=WORKER_CHANGES.keys()
)
def test_la_garde_du_worker_rend_son_verdict_sur_chaque_forme(
    old: str, new: str, expected: bool
) -> None:
    """Chaque façon recensée pour le `worker` de s'écarter d'`api` : signalée si, et seulement si,
    il s'en écarte."""
    text = changed_worker(old, new)

    assert bool(worker_findings(text)) is expected, worker_findings(text)


@pytest.mark.parametrize(
    "compose_file", COMPOSE_BY_ENVIRONMENT.values(), ids=COMPOSE_BY_ENVIRONMENT.keys()
)
def test_le_worker_reprend_l_image_l_environnement_et_les_volumes_d_api(
    compose_file: Path,
) -> None:
    """Même image, donc même point d'entrée, que `STARTUP_STEPS` vide empêche de migrer ; mêmes
    variables et même stockage qu'`api` (brief de #12, décision 10)."""
    assert worker_findings(compose_file.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    WORKER_PRODUCTION_CHANGES.values(),
    ids=WORKER_PRODUCTION_CHANGES.keys(),
)
def test_la_garde_du_worker_de_production_rend_son_verdict_sur_chaque_forme(
    old: str, new: str, expected: bool
) -> None:
    """Chaque propriété de production recensée, retirée : signalée si, et seulement si, elle
    manque."""
    text = changed_worker(old, new)

    assert bool(worker_production_findings(text)) is expected, worker_production_findings(text)


def test_le_worker_du_poste_attend_les_services_de_donnees_comme_api() -> None:
    """Sur le poste, le `worker` attend Postgres et Redis sains, comme `api` (décision 10) — et pas
    `api` lui-même, qui n'y a pas de sonde : `runserver` recharge le code. En production, ses
    dépendances diffèrent de celles d'`api` à dessein (`worker_production_findings`)."""
    services = read_services(COMPOSE_DEV)

    assert services["worker"].get("depends_on") == services["api"]["depends_on"]


def test_le_worker_de_production_attend_api_repart_seul_et_sonde_son_noeud() -> None:
    """`api` joue les migrations avant tout traitement ; `up -d --wait` attend que le `worker`
    réponde et que le broker soit joint, sans rien prouver de plus (décision 10)."""
    assert worker_production_findings(COMPOSE_PROD.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize(("text", "expected"), PROBE_FORMS.values(), ids=PROBE_FORMS.keys())
def test_la_garde_des_sondes_rend_son_verdict_sur_chaque_forme(text: str, expected: bool) -> None:
    """Chaque forme recensée : signalée si, et seulement si, le service n'a pas de sonde."""
    assert bool(probe_findings(text)) is expected, probe_findings(text)


def test_chaque_service_de_production_a_une_sonde() -> None:
    """Le job de déploiement rougit par `docker compose up -d --wait` : il ne voit un conteneur
    qui ne démarre pas que si ce conteneur a une sonde (`probe_findings`)."""
    assert probe_findings(COMPOSE_PROD.read_text(encoding="utf-8")) == []


def test_les_metriques_de_cloudflared_restent_dans_son_conteneur() -> None:
    """Le serveur de métriques que sa sonde interroge écoute par défaut sur toutes les interfaces,
    donc sur le réseau du projet : il n'écoute que dans le conteneur."""
    metrics = read_services(COMPOSE_PROD)["cloudflared"]["environment"]["TUNNEL_METRICS"]

    assert metrics.startswith("127.0.0.1:")


def test_le_tunnel_joint_cloudflare_en_http2() -> None:
    """En QUIC, le transport par défaut, les quatre connexions du Tunnel tombaient ensemble
    plusieurs fois par heure (502 puis 1033, #321) : le transport est forcé en HTTP/2 sur TCP,
    que `cloudflared` tient sans repli vers QUIC."""
    environment = read_services(COMPOSE_PROD)["cloudflared"]["environment"]

    assert environment.get("TUNNEL_TRANSPORT_PROTOCOL") == "http2"


@pytest.mark.parametrize(("text", "expected"), EXPOSURE_FORMS.values(), ids=EXPOSURE_FORMS.keys())
def test_la_garde_d_exposition_rend_son_verdict_sur_chaque_forme(text: str, expected: bool) -> None:
    """Chaque façon recensée de rendre un service joignable hors du réseau du projet."""
    assert bool(exposure_findings(text)) is expected, exposure_findings(text)


def test_aucun_service_de_production_n_est_joignable_hors_du_reseau_du_projet() -> None:
    """Aucun port web n'est ouvert sur le VPS : `cloudflared` sort vers Cloudflare, et c'est la
    seule entrée (D45, ADR 0003). Un port publié contournerait Cloudflare — WAF, Access, limite de
    débit."""
    findings = exposure_findings(COMPOSE_PROD.read_text(encoding="utf-8"))

    assert not findings, findings


@pytest.mark.parametrize(("text", "expected"), LOOPBACK_FORMS.values(), ids=LOOPBACK_FORMS.keys())
def test_la_garde_d_exposition_de_la_fumee_rend_son_verdict_sur_chaque_forme(
    text: str, expected: bool
) -> None:
    """Chaque façon recensée de publier un port, et une voie autre qu'un port."""
    findings = exposure_findings(text, admitted=on_loopback)

    assert bool(findings) is expected, findings


def test_la_pile_de_la_fumee_ne_publie_que_sur_le_poste() -> None:
    """La surcharge de la fumée publie `caddy` et le témoin S3, que Playwright joint (brief de #26,
    décision 3) : sur `127.0.0.1` seulement — lié à toutes les interfaces, un port est joignable
    de la machine d'à côté."""
    findings = exposure_findings(SMOKE_OVERLAY.read_text(encoding="utf-8"), admitted=on_loopback)

    assert not findings, findings


def test_make_smoke_mene_compose_sous_un_nom_de_projet_a_lui() -> None:
    """Chaque appel de Compose de `make smoke` porte le même nom de projet, ni celui du poste ni
    celui de la production (`name:` de `infra/compose.dev.yml` et `infra/compose.yml`) : `down -v`
    emporte les volumes du projet qu'il nomme, et sous l'un d'eux — ou sans nom, sous le `name:` de
    `infra/compose.yml` —, la fumée en effacerait la base."""
    names = {
        match["name"] for match in COMPOSE_PROJECT.finditer(make_dry_run("smoke", IMAGE_TAG="x"))
    }
    others = {
        yaml.safe_load(path.read_text(encoding="utf-8"))["name"]
        for path in COMPOSE_BY_ENVIRONMENT.values()
    }

    assert len(names) == 1, f"un seul nom de projet pour chaque appel de Compose : {names}"
    assert names.isdisjoint({None, *others}), names


@pytest.mark.parametrize("service", DATA_SERVICES)
def test_les_services_de_donnees_ont_la_meme_image_sur_le_poste_et_en_production(
    service: str,
) -> None:
    """L'invariant de l'ADR 0012 : un défaut de Postgres ou de Redis se reproduit sur le poste
    parce que c'est la même image, épingle comprise (brief de #16, décision 5)."""
    images = {
        name: read_services(path)[service]["image"] for name, path in COMPOSE_BY_ENVIRONMENT.items()
    }

    assert len(set(images.values())) == 1, images


@pytest.mark.parametrize(
    "compose_file", COMPOSE_BY_ENVIRONMENT.values(), ids=COMPOSE_BY_ENVIRONMENT.keys()
)
def test_redis_borne_sa_memoire_et_n_evince_que_les_cles_a_duree_de_vie(
    compose_file: Path,
) -> None:
    """Une borne sur le VPS partagé (ADR 0023), la même sur le poste (ADR 0012) ; à la borne,
    Redis n'évince que des clés à durée de vie — celles du cache, jamais la file du broker
    (brief de #11, décision 6 ; ADR 0015)."""
    assert read_services(compose_file)["redis"].get("command") == REDIS_COMMAND


def test_la_production_tire_chaque_image_du_depot_publiee_a_l_etiquette_du_commit() -> None:
    """Chaque image du dépôt — une par dossier `infra/<service>/` — tourne en production telle que
    `publish` l'a poussée : préfixe GHCR, étiquette du commit, aucune construction sur le VPS. Une
    même image peut servir plusieurs services (le `worker` reprend celle d'`api`)."""
    production = read_services(COMPOSE_PROD)
    deployed = {
        name: DEPLOYED_IMAGE.match(service["image"])
        for name, service in production.items()
        if "${" in service["image"]
    }

    assert all(deployed.values()), deployed
    images = {match["image"] for match in deployed.values() if match}
    assert images == {path.parent.name for path in IMAGE_DOCKERFILES}
    assert [name for name, service in production.items() if "build" in service] == []


@pytest.mark.parametrize(
    "compose_file", COMPOSE_BY_ENVIRONMENT.values(), ids=COMPOSE_BY_ENVIRONMENT.keys()
)
def test_aucun_service_ne_remplace_le_point_d_entree_de_son_image(compose_file: Path) -> None:
    """Le point d'entrée partagé — migrations, puis la commande — est celui de l'image, dans les
    deux fichiers (ADR 0012) : un `entrypoint:` le court-circuiterait sur un seul environnement."""
    overriding = [name for name, svc in read_services(compose_file).items() if "entrypoint" in svc]

    assert overriding == []


# L'origine admise à appeler l'API en production : le site, en HTTPS, par l'hôte que Caddy sert
# (brief de #10, décision 8). Une garde en fonction, éprouvée sur des formes en mémoire : le
# harnais de mutation refuse de muter le Compose de production.
PRODUCTION_CORS_ORIGINS = '["https://${SITE_HOST:?}"]'

# Forme → constat attendu (`True`) ou aucun (`False`).
CORS_ORIGIN_FORMS = {
    "le site en HTTPS": (PRODUCTION_CORS_ORIGINS, False),
    "en HTTP": ('["http://${SITE_HOST:?}"]', True),
    "l'hôte de l'API": ('["https://${API_HOST:?}"]', True),
    "sans exigence": ('["https://${SITE_HOST}"]', True),
    "avec un chemin": ('["https://${SITE_HOST:?}/"]', True),
    "absente": (None, True),
}


def cors_origin_findings(environment: dict[str, Any]) -> list[str]:
    """Ce par quoi l'`environment:` du service `api` donnerait à l'API une autre origine admise que
    le site en HTTPS.

    Returns:
        Un constat si `CORS_ALLOWED_ORIGINS` n'est pas exactement `PRODUCTION_CORS_ORIGINS`,
        absente comprise ; liste vide sinon.
    """
    value = environment.get("CORS_ALLOWED_ORIGINS")
    return [] if value == PRODUCTION_CORS_ORIGINS else [f"CORS_ALLOWED_ORIGINS : {value!r}"]


@pytest.mark.parametrize(
    ("value", "expected"), CORS_ORIGIN_FORMS.values(), ids=CORS_ORIGIN_FORMS.keys()
)
def test_la_garde_de_l_origine_cors_rend_son_verdict_sur_chaque_forme(
    value: str | None, expected: bool
) -> None:
    """Chaque façon recensée de dévier de l'origine du site : signalée si, et seulement si, elle
    dévie."""
    environment = {} if value is None else {"CORS_ALLOWED_ORIGINS": value}

    assert bool(cors_origin_findings(environment)) is expected


def test_api_n_admet_en_production_que_l_origine_du_site() -> None:
    """Un `http://`, l'hôte de l'API ou un `/` final passerait la CI et priverait le site de l'API,
    visible au seul déploiement (relecture de la PR #101)."""
    assert cors_origin_findings(read_services(COMPOSE_PROD)["api"]["environment"]) == []


def test_api_recoit_en_production_chaque_variable_du_back() -> None:
    """Sans `env_file` en production, chaque variable de `Env` passe par `environment:` : un champ
    ajouté au back sans sa ligne ici empêcherait `api` de démarrer, au déploiement seulement.
    `DEBUG` seul en est absent : absent vaut faux, la posture de production (`.env.example`).
    Le `worker` reçoit exactement les mêmes, plus `STARTUP_STEPS` (`worker_findings`) : un champ
    ajouté ici l'atteint donc aussi."""
    environment = read_services(COMPOSE_PROD)["api"]["environment"]

    assert set(environment) == set(Env.model_fields) - {"DEBUG"}


def test_seuls_api_et_le_worker_recoivent_le_compte_de_l_admin() -> None:
    """`backup`, Caddy, le Tunnel et les services de données n'en ont pas l'usage : aucun ne le
    reçoit, ni par son `environment`, ni par une interpolation."""
    services = read_services(COMPOSE_PROD)

    receiving = {
        name for name, service in services.items() if received_variables(service) & ADMIN_VARIABLES
    }
    assert receiving == {"api", "worker"}


@pytest.mark.parametrize(
    ("text", "expected"), BACKUP_SECRET_FORMS.values(), ids=BACKUP_SECRET_FORMS.keys()
)
def test_la_garde_des_secrets_de_backup_rend_son_verdict_sur_chaque_forme(
    text: str, expected: bool
) -> None:
    """Chaque façon recensée de passer une variable à un service : signalée si, et seulement si,
    `backup` reçoit un secret de l'application (formes relevées à la relecture de la PR #73)."""
    assert bool(backup_secret_findings(text)) is expected, backup_secret_findings(text)


def test_backup_ne_recoit_aucun_secret_de_l_application() -> None:
    """Le conteneur de sauvegarde lit la base sous un rôle qui ne peut rien écrire : lui passer le
    mot de passe de l'application, la clé de signature ou le jeton du Tunnel lui rendrait ce que ce
    rôle lui retire (brief de #23, décision 9)."""
    text = COMPOSE_PROD.read_text(encoding="utf-8")
    backup = yaml.safe_load(text)["services"]["backup"]

    assert interpolated_names(backup), (
        "aucune interpolation lue — le motif a-t-il cessé de mordre ?"
    )
    assert backup_secret_findings(text) == []


def test_aucun_service_de_production_ne_lit_de_fichier_d_environnement() -> None:
    """Chaque service reçoit ses variables par `environment:`, et elles seules (en-tête de
    `infra/compose.yml`) : un `env_file` lui donnerait le `.env` entier du VPS — à `backup` le mot
    de passe de l'application, à `api` le jeton du Tunnel."""
    reading = [
        name for name, service in read_services(COMPOSE_PROD).items() if "env_file" in service
    ]

    assert reading == []


def test_chaque_variable_de_production_est_exigee_et_declaree_dans_son_modele() -> None:
    """`${NOM:?…}` partout, sauf le DSN Sentry (`OPTIONAL_INTERPOLATIONS`) : une variable absente
    du `.env` du VPS fait échouer la résolution, au lieu de démarrer un service sur une valeur vide.
    Et `infra/prod.env.example` les déclare toutes, rien de plus : c'est le modèle de ce `.env`, et
    ce que `make compose-config` résout."""
    text = COMPOSE_PROD.read_text(encoding="utf-8")
    found = interpolations(text)

    assert found, "aucune interpolation lue — le motif a-t-il cessé de mordre ?"
    assert interpolation_findings(text) == []
    assert interpolated_names(yaml.safe_load(text)) == set(declared_variables(PROD_ENV_EXAMPLE))


@pytest.mark.parametrize(
    ("text", "expected"), INTERPOLATION_FORMS.values(), ids=INTERPOLATION_FORMS.keys()
)
def test_la_garde_des_interpolations_rend_son_verdict_sur_chaque_forme(
    text: str, expected: bool
) -> None:
    """Chaque forme d'interpolation recensée : signalée si, et seulement si, une variable absente
    ne ferait pas échouer la résolution."""
    assert bool(interpolation_findings(text)) is expected, interpolation_findings(text)


@pytest.mark.parametrize(
    "compose_file", COMPOSE_BY_ENVIRONMENT.values(), ids=COMPOSE_BY_ENVIRONMENT.keys()
)
def test_make_compose_config_resout_chaque_fichier_compose(compose_file: Path) -> None:
    """Le job `infra` ne prouve la résolution que des fichiers que la cible lui fait résoudre :
    sans sa ligne, le Compose de production n'était résolu nulle part, et toute la suite restait
    verte (mesuré à la relecture de la PR #69)."""
    printed = make_dry_run("compose-config")

    assert f"-f infra/{compose_file.name} config --quiet" in printed


def test_les_tests_de_base_tournent_sur_l_image_postgres_du_compose() -> None:
    """Les tests vérifient les contraintes sur le moteur et les extensions du développement — donc
    de la production, à la même image."""
    assert read_services(COMPOSE_DEV)["postgres"]["image"] == POSTGRES_IMAGE


@pytest.mark.parametrize(
    "compose_file", COMPOSE_BY_ENVIRONMENT.values(), ids=COMPOSE_BY_ENVIRONMENT.keys()
)
@pytest.mark.parametrize(("variable", "expected"), sorted(SERVICE_ADDRESS_OVERRIDES.items()))
def test_le_service_api_recoit_ses_adresses_de_service(
    compose_file: Path, variable: str, expected: str
) -> None:
    """Les retirer ne fait rougir ni `make test` ni `make compose-config` : la pile démarre, puis
    `api` sort en 1 sur une connexion refusée pendant que les autres services restent vivants."""
    environment = read_services(compose_file)["api"]["environment"]

    assert expected in environment[variable]


@pytest.mark.parametrize(
    "compose_file", COMPOSE_BY_ENVIRONMENT.values(), ids=COMPOSE_BY_ENVIRONMENT.keys()
)
def test_la_sonde_de_postgres_interroge_le_reseau_et_non_le_socket_local(
    compose_file: Path,
) -> None:
    """Une sonde aveugle à l'état TCP déclare saine une base qu'`api` ne peut pas encore joindre.

    C'est le seul état qui compte : `api` se connecte par le réseau du Compose, jamais par le
    socket Unix du conteneur `postgres`.
    """
    probe = " ".join(read_services(compose_file)["postgres"]["healthcheck"]["test"])

    assert "pg_isready" in probe and POSTGRES_PROBE_HOST in probe
