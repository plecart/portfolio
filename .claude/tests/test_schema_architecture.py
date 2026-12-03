"""Tests de la validation de la description d'un schéma d'architecture
(`.claude/skills/schema-architecture/scripts/description.py`).

Le validateur reçoit les icônes disponibles en paramètre : les cas d'erreur s'éprouvent sur un jeu
témoin écrit ici, sans disque ; seule la description de pacome.dev se valide contre le dossier
d'icônes réel du skill. Chaque cas d'erreur part de `BASE`, une description valide qui porte
chaque structure de la forme — sections côte à côte, section imbriquée, demi-colonne, secret,
étiquette, nom posé sous ou au-dessus des cartes —, et n'y change qu'une valeur. Les cas s'écrivent en littéraux, jamais dérivés des
constantes du script (`cycle-pr/references/tests.md`, « Le rouge se constate, il ne se suppose
pas »).
"""

import codecs
import copy
import json
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from conftest import REPOSITORY_ROOT, load_script, run_in_pipe

description = load_script("schema-architecture", "description")

PACOME_DEV = REPOSITORY_ROOT / "docs" / "schema" / "architecture.json"
# Les icônes disponibles des cas : celles de `BASE` et des descriptions valides, rien d'autre.
ICONES_TEMOINS = frozenset(
    {"keepassxc", "lock-keyhole", "vault", "globe", "docker", "django", "sentry"}
)

BASE: dict[str, Any] = {
    "intro": "Un projet témoin.",
    "columns": 4,
    "secretManager": {"name": "KeePassXC", "icon": "keepassxc"},
    "zones": [
        [
            {
                "label": "Gauche",
                "color": "gold",
                "icon": "lock-keyhole",
                "span": [0, 1],
                "labelUnder": ["b"],
                "rows": [
                    [
                        {"id": "a", "name": "A", "icon": "keepassxc", "column": 0},
                        {"id": "b", "name": "B", "icon": "vault", "column": 1},
                    ]
                ],
            },
            {
                "label": "Droite",
                "color": "blue",
                "span": [2, 3],
                "labelOver": ["c"],
                "rows": [
                    [{"id": "c", "name": "C", "icon": "globe", "column": 2.5}],
                    [{"id": "f", "name": "F", "icon": "globe", "column": 3}],
                ],
            },
        ],
        {
            "label": "Serveur",
            "color": "red",
            "icon": "docker",
            "zones": [
                {
                    "label": "Couloir",
                    "color": "lane",
                    "rows": [
                        [
                            {
                                "id": "d",
                                "name": "D",
                                "icon": "django",
                                "column": 1.5,
                                "secret": "le jeton",
                                "sticker": {"name": "Sentry", "icon": "sentry"},
                            }
                        ]
                    ],
                }
            ],
        },
    ],
    "links": [],
}

# La valeur d'un cas qui retire la clé au lieu de la remplacer.
RETIREE = object()


def etapes(chemin: str) -> list[str | int]:
    """Les clés et les indices d'un chemin de la forme `zones[0][1].rows`, dans l'ordre."""
    return [
        int(etape[1:-1]) if etape.startswith("[") else etape
        for etape in chemin.replace("[", ".[").split(".")
        if etape
    ]


def modifiee(chemin: str, valeur: object) -> object:
    """`BASE`, la valeur au bout de `chemin` remplacée par `valeur` — retirée sous `RETIREE` ;
    `valeur` elle-même au chemin vide, la racine."""
    if not chemin:
        return valeur
    racine = copy.deepcopy(BASE)
    *parents, derniere = etapes(chemin)
    noeud: Any = racine
    for etape in parents:
        noeud = noeud[etape]
    if valeur is RETIREE:
        del noeud[derniere]
    else:
        noeud[derniere] = valeur
    return racine


class Cas(NamedTuple):
    """Une forme d'erreur : la valeur posée au chemin `pose` de `BASE`, le chemin que porte
    l'erreur rendue — `pose` s'il est omis —, et ce que son message nomme — la valeur fautive
    en JSON —, `None` quand il n'y a pas de valeur à nommer."""

    pose: str
    valeur: object
    fragment: str | None
    chemin: str | None = None


# La carte `d` de `BASE` — dans une section imbriquée sans span, à secret et à étiquette, visée
# par aucun lien —, où un champ fautif ne fait naître aucune autre erreur.
CARTE_D = "zones[1].zones[0].rows[0][0]"


def imbriquee(span: list[int], colonne: float) -> list[dict[str, Any]]:
    """Une liste d'une zone imbriquée de span `span`, d'une carte en `colonne` — à poser sous une
    zone de `BASE` qui a un span."""
    carte = {"id": "e", "name": "E", "icon": "globe", "column": colonne}
    return [{"label": "Dedans", "color": "lane", "span": span, "rows": [[carte]]}]


FORMES: dict[str, dict[str, Cas]] = {
    "champ requis manquant": {
        "intro-manquant": Cas("intro", RETIREE, None),
        "columns-manquant": Cas("columns", RETIREE, None),
        "zones-manquant": Cas("zones", RETIREE, None),
        "secretmanager-name-manquant": Cas("secretManager.name", RETIREE, None),
        "secretmanager-icon-manquant": Cas("secretManager.icon", RETIREE, None),
        "zone-label-manquant": Cas("zones[1].label", RETIREE, None),
        "zone-color-manquant": Cas("zones[1].color", RETIREE, None),
        "carte-id-manquant": Cas(f"{CARTE_D}.id", RETIREE, None),
        "carte-name-manquant": Cas(f"{CARTE_D}.name", RETIREE, None),
        "carte-icon-manquant": Cas(f"{CARTE_D}.icon", RETIREE, None),
        "carte-column-manquant": Cas(f"{CARTE_D}.column", RETIREE, None),
        "sticker-name-manquant": Cas(f"{CARTE_D}.sticker.name", RETIREE, None),
        "sticker-icon-manquant": Cas(f"{CARTE_D}.sticker.icon", RETIREE, None),
        "lien-from-manquant": Cas("links", [{"to": "a"}], None, "links[0].from"),
        "lien-to-manquant": Cas("links", [{"from": "a"}], None, "links[0].to"),
    },
    "champ d'un autre type": {
        "intro-nombre": Cas("intro", 42, "42"),
        "columns-chaine": Cas("columns", "4", '"4"'),
        "columns-booleen": Cas("columns", True, "true"),
        "secretmanager-chaine": Cas("secretManager", "KeePassXC", '"KeePassXC"'),
        "zones-objet": Cas("zones", {}, "{}"),
        "links-objet": Cas("links", {}, "{}"),
        "secretmanager-name-nombre": Cas("secretManager.name", 7, "7"),
        "secretmanager-icon-nombre": Cas("secretManager.icon", 7, "7"),
        "zone-label-nombre": Cas("zones[1].label", 7, "7"),
        "zone-color-nombre": Cas("zones[1].color", 7, "7"),
        "zone-icon-nombre": Cas("zones[1].icon", 7, "7"),
        "zone-span-chaine": Cas("zones[0][0].span", "0-1", '"0-1"'),
        "zone-span-un-seul-entier": Cas("zones[0][0].span", [0], "[0]"),
        "zone-span-booleen": Cas("zones[0][0].span", [0, True], "[0, true]"),
        "zone-rows-chaine": Cas("zones[1].zones[0].rows", "x", '"x"'),
        "zone-zones-chaine": Cas("zones[1].zones", "x", '"x"'),
        "zone-labelunder-chaine": Cas("zones[0][0].labelUnder", "b", '"b"'),
        "zone-labelover-chaine": Cas("zones[1].zones[0].labelOver", "d", '"d"'),
        "carte-id-nombre": Cas(f"{CARTE_D}.id", 7, "7"),
        "carte-name-nombre": Cas(f"{CARTE_D}.name", 7, "7"),
        "carte-icon-nombre": Cas(f"{CARTE_D}.icon", 7, "7"),
        "carte-column-chaine": Cas(f"{CARTE_D}.column", "1", '"1"'),
        "carte-column-booleen": Cas(f"{CARTE_D}.column", True, "true"),
        "carte-secret-nombre": Cas(f"{CARTE_D}.secret", 7, "7"),
        "sticker-chaine": Cas(f"{CARTE_D}.sticker", "Sentry", '"Sentry"'),
        "sticker-name-nombre": Cas(f"{CARTE_D}.sticker.name", 7, "7"),
        "sticker-icon-nombre": Cas(f"{CARTE_D}.sticker.icon", 7, "7"),
        "lien-from-nombre": Cas("links", [{"from": 7, "to": "a"}], "7", "links[0].from"),
        "lien-to-nombre": Cas("links", [{"from": "a", "to": 7}], "7", "links[0].to"),
        "lien-route-nombre": Cas(
            "links", [{"from": "a", "to": "b", "route": 7}], "7", "links[0].route"
        ),
        "racine-liste": Cas("", [], "[]"),
        "entree-nombre": Cas("zones[1]", 42, "42"),
        "zone-cote-a-cote-liste": Cas("zones[0][1]", [], "[]"),
        "rangee-nombre": Cas("zones[1].zones[0].rows[0]", 42, "42"),
        "carte-nombre": Cas(CARTE_D, 42, "42"),
        "lien-nombre": Cas("links", [42], "42", "links[0]"),
    },
    "valeur vide ou hors des bornes de son type": {
        "intro-vide": Cas("intro", "", '""'),
        "secretmanager-name-vide": Cas("secretManager.name", "", '""'),
        "zone-label-vide": Cas("zones[1].label", "", '""'),
        "carte-id-vide": Cas(f"{CARTE_D}.id", "", '""'),
        "carte-name-vide": Cas(f"{CARTE_D}.name", "", '""'),
        "carte-secret-vide": Cas(f"{CARTE_D}.secret", "", '""'),
        "sticker-name-vide": Cas(f"{CARTE_D}.sticker.name", "", '""'),
        "lien-from-vide": Cas("links", [{"from": "", "to": "a"}], '""', "links[0].from"),
        "lien-to-vide": Cas("links", [{"from": "a", "to": ""}], '""', "links[0].to"),
        "zones-vide": Cas("zones", [], "[]"),
        "cote-a-cote-vide": Cas("zones[0]", [], "[]"),
        "rangee-vide": Cas("zones[0][1].rows[1]", [], "[]"),
        "labelunder-vide": Cas("zones[0][0].labelUnder", [], "[]"),
        "labelover-vide": Cas("zones[1].zones[0].labelOver", [], "[]"),
        "columns-zero": Cas("columns", 0, "0"),
    },
    "clé inconnue": {
        "racine-cle-inconnue": Cas("titre", "x", '"titre"'),
        "secretmanager-cle-inconnue": Cas("secretManager.url", "x", '"url"'),
        "zone-cle-inconnue": Cas("zones[1].couleur", "x", '"couleur"'),
        "carte-cle-inconnue": Cas(f"{CARTE_D}.c", 1, '"c"'),
        "sticker-cle-inconnue": Cas(f"{CARTE_D}.sticker.url", "x", '"url"'),
        "lien-cle-inconnue": Cas(
            "links", [{"from": "a", "to": "b", "label": "x"}], '"label"', "links[0].label"
        ),
    },
    "clé en double": {
        # L'objet tel que `json.loads` le lit avec le hook du script ; un `dict` n'en garderait
        # que la dernière valeur, sans rien dire.
        "cle-en-double": Cas(
            "secretManager",
            description.Objet([("name", "KeePassXC"), ("icon", "keepassxc"), ("name", "K")]),
            '"name"',
        ),
    },
    "icône absente du dossier": {
        "carte-icone-absente": Cas("zones[0][0].rows[0][0].icon", "absente", '"absente"'),
        "zone-icone-absente": Cas("zones[0][0].icon", "absente", '"absente"'),
        "secretmanager-icone-absente": Cas("secretManager.icon", "absente", '"absente"'),
        "sticker-icone-absente": Cas(f"{CARTE_D}.sticker.icon", "absente", '"absente"'),
    },
    "valeur hors de son ensemble": {
        "couleur-inconnue": Cas("zones[1].color", "pink", '"pink"'),
        "route-inconnue": Cas(
            "links", [{"from": "a", "to": "b", "route": "up"}], '"up"', "links[0].route"
        ),
    },
    "colonne": {
        "colonne-apres-la-grille": Cas(f"{CARTE_D}.column", 4, "4"),
        "colonne-avant-la-grille": Cas(f"{CARTE_D}.column", -0.5, "-0.5"),
        "colonne-hors-du-span": Cas("zones[0][0].rows[0][1].column", 2, "2"),
        # La zone de `d`, sans span, prend celui que reçoit sa parente.
        "colonne-hors-du-span-herite": Cas("zones[1].span", [2, 3], "1.5", f"{CARTE_D}.column"),
        "colonne-quart": Cas(f"{CARTE_D}.column", 0.25, "0.25"),
        "colonne-nan": Cas(f"{CARTE_D}.column", float("nan"), "NaN"),
    },
    "span": {
        "span-apres-la-grille": Cas("zones[0][1].span", [2, 4], "[2, 4]"),
        "span-avant-la-grille": Cas("zones[0][0].span", [-1, 1], "[-1, 1]"),
        "span-inverse": Cas("zones[0][1].span", [3, 2], "[3, 2]"),
        "span-apres-le-span-parent": Cas(
            "zones[0][0].zones", imbriquee([1, 2], 1), "[1, 2]", "zones[0][0].zones[0].span"
        ),
        "span-avant-le-span-parent": Cas(
            "zones[0][1].zones", imbriquee([1, 2], 2), "[1, 2]", "zones[0][1].zones[0].span"
        ),
    },
    "zones côte à côte": {
        "cote-a-cote-chevauchement": Cas("zones[0][1].span", [1, 3], "zones[0][0]"),
        "cote-a-cote-sans-span": Cas("zones[0][1].span", RETIREE, None),
    },
    "zone sans contenu": {
        "zone-sans-rows": Cas("zones[1].zones[0].rows", RETIREE, None, "zones[1].zones[0]"),
        "zone-rows-vide": Cas("zones[1].zones[0].rows", [], None, "zones[1].zones[0]"),
        "zone-zones-vide": Cas("zones[1].zones", [], None, "zones[1]"),
    },
    "références": {
        "id-en-double": Cas("zones[0][1].rows[1][0].id", "a", '"a"'),
        "lien-vers-une-carte-inconnue": Cas(
            "links", [{"from": "a", "to": "fantome"}], '"fantome"', "links[0].to"
        ),
        "lien-depuis-une-carte-inconnue": Cas(
            "links", [{"from": "fantome", "to": "a"}], '"fantome"', "links[0].from"
        ),
        "lien-vers-elle-meme": Cas("links", [{"from": "a", "to": "a"}], '"a"', "links[0].to"),
        # La route n'entre pas dans la paire : le second lien en porte une, et répète le premier.
        "lien-en-double": Cas(
            "links",
            [{"from": "a", "to": "b"}, {"from": "a", "to": "b", "route": "under"}],
            "links[0]",
            "links[1]",
        ),
    },
    # Les cartes sous ou au-dessus desquelles se pose le nom d'une zone : celles de ses propres
    # rangées. `labelOver` se pose sur la zone de `d`, que `BASE` laisse sans nom posé.
    "nom posé sur des cartes": {
        "labelunder-nombre": Cas(
            "zones[0][0].labelUnder", ["b", 7], "7", "zones[0][0].labelUnder[1]"
        ),
        "labelunder-carte-inconnue": Cas(
            "zones[0][0].labelUnder", ["fantome"], '"fantome"', "zones[0][0].labelUnder[0]"
        ),
        "labelunder-carte-d-une-zone-voisine": Cas(
            "zones[1].zones[0].labelUnder", ["a"], '"a"', "zones[1].zones[0].labelUnder[0]"
        ),
        "labelunder-carte-d-une-rangee-superieure": Cas(
            "zones[0][0].rows",
            [
                [{"id": "b", "name": "B", "icon": "vault", "column": 1}],
                [{"id": "a", "name": "A", "icon": "keepassxc", "column": 0}],
            ],
            '"b"',
            "zones[0][0].labelUnder[0]",
        ),
        "labelunder-carte-d-une-sous-zone": Cas(
            "zones[1].labelUnder", ["d"], '"d"', "zones[1].labelUnder[0]"
        ),
        "labelunder-en-double": Cas(
            "zones[0][0].labelUnder", ["b", "a", "b"], '"b"', "zones[0][0].labelUnder[2]"
        ),
        "labelover-nombre": Cas(
            "zones[1].zones[0].labelOver", ["d", 7], "7", "zones[1].zones[0].labelOver[1]"
        ),
        "labelover-carte-inconnue": Cas(
            "zones[1].zones[0].labelOver",
            ["fantome"],
            '"fantome"',
            "zones[1].zones[0].labelOver[0]",
        ),
        "labelover-carte-d-une-zone-voisine": Cas(
            "zones[1].zones[0].labelOver", ["a"], '"a"', "zones[1].zones[0].labelOver[0]"
        ),
        "labelover-en-double": Cas(
            "zones[1].zones[0].labelOver", ["d", "d"], '"d"', "zones[1].zones[0].labelOver[1]"
        ),
        # Le nom se pose dessous ou dessus, jamais les deux.
        "labelover-avec-labelunder": Cas(
            "zones[0][1].labelUnder", ["f"], None, "zones[0][1].labelOver"
        ),
        "labelover-carte-d-une-rangee-inferieure": Cas(
            "zones[0][1].labelOver", ["f"], '"f"', "zones[0][1].labelOver[0]"
        ),
        # Un nom à icône est plus haut que la ligne réservée au-dessus des cartes.
        "labelover-dans-une-zone-a-icone": Cas(
            "zones[0][1].icon", "globe", None, "zones[0][1].labelOver"
        ),
    },
    "secret sans gestionnaire": {
        "secret-sans-secretmanager": Cas("secretManager", RETIREE, None, f"{CARTE_D}.secret"),
    },
}
CAS = {nom: cas for groupe in FORMES.values() for nom, cas in groupe.items()}


@pytest.mark.parametrize("cas", CAS.values(), ids=CAS.keys())
def test_une_forme_d_erreur_rend_une_erreur_au_chemin_du_champ_fautif(cas: Cas) -> None:
    """**Dénombrement des formes, écrit avant le premier correctif** (#217, bloc A, 2026-11-05 ;
    `sticker` ajouté le 2026-11-07, PR #241).

    Population : la forme verrouillée de la description — 6 objets (racine, `secretManager`,
    zone, carte, `sticker`, lien), 26 champs dont 15 requis, 2 contenants positionnels (entrée,
    rangée) — et les contraintes qui lient ses champs. **114 formes**, une par cas de `FORMES`
    (`labelUnder` et `labelOver` ajoutés le 2026-12-03, 17 formes) :

    - champ requis manquant : 15, un par champ requis ;
    - champ d'un autre type : 36 — un par champ (26), le booléen là où un entier est attendu
      (`columns`, `column`, borne de `span`), le `span` d'un seul entier, et chaque contenant
      qui n'est pas de son type (racine, entrée, zone côte à côte, rangée, carte, lien) ;
    - valeur vide ou hors des bornes de son type : 15 — chaque chaîne non vide (9), chaque liste
      non vide (racine `zones`, zones côte à côte, rangée, `labelUnder`, `labelOver`), `columns`
      à 0 ;
    - clé inconnue : 6, une par objet ;
    - clé en double dans un objet : 1, la même lecture pour les 6 objets ;
    - icône absente du dossier : 4 (carte, zone, `secretManager`, `sticker`) ;
    - valeur hors de son ensemble : 2 (`color`, `route`) ;
    - colonne hors de la grille (2, une par bord), hors du span de sa zone (1), hors du span
      qu'une zone sans span prend de sa parente (1), pas un multiple de 0,5 (2, dont NaN, que
      `json.loads` accepte) : 6 ;
    - span hors de la grille (2, une par bord), hors du span de sa zone parente (2, une par
      bord) ou inversé (1) : 5 ;
    - zones côte à côte qui se chevauchent, ou sans span : 2 ;
    - zone sans `rows` ni `zones` non vides : 3 ;
    - `id` en double, lien vers ou depuis une carte inconnue, lien d'une carte vers elle-même,
      lien qui répète le `from` et le `to` d'un lien précédent : 5 ;
    - nom posé, `labelUnder` puis `labelOver` : un élément qui n'est pas une chaîne, l'id d'aucune
      carte, d'une carte d'une zone voisine ou d'une sous-zone — pas des rangées de la zone —,
      d'une carte qui n'est pas de la dernière rangée (`labelUnder`) ou de la première
      (`labelOver`), ou déjà cité, 6 pour `labelUnder` et 5 pour `labelOver`, sans la carte d'une
      sous-zone, refusée par le même code que pour `labelUnder` — les zones à sous-zones de `BASE`
      ont une icône, que `labelOver` refuse ; les deux champs dans une même zone, 1 ; `labelOver` dans une zone à
      icône, 1 : 13 ;
    - `secret` sans `secretManager` : 1.

    Chaque cas rend **une** erreur, au chemin exact, dont le message nomme la valeur fautive.
    """
    erreurs = description.valider(modifiee(cas.pose, cas.valeur), ICONES_TEMOINS)

    assert [erreur.chemin for erreur in erreurs] == [cas.chemin or cas.pose]
    assert cas.fragment is None or cas.fragment in erreurs[0].message


def test_les_cas_d_erreur_comptent_les_formes_de_leur_docstring() -> None:
    """Le dénombrement de la docstring ci-dessus, recompté à chaque exécution
    (`.claude/rules/cleanup-verbatim.md`, passe « affirmations ») : un nom de cas répété d'un
    groupe à l'autre en ôterait un de `CAS`."""
    assert {groupe: len(cas) for groupe, cas in FORMES.items()} == {
        "champ requis manquant": 15,
        "champ d'un autre type": 36,
        "valeur vide ou hors des bornes de son type": 15,
        "clé inconnue": 6,
        "clé en double": 1,
        "icône absente du dossier": 4,
        "valeur hors de son ensemble": 2,
        "colonne": 6,
        "span": 5,
        "zones côte à côte": 2,
        "zone sans contenu": 3,
        "références": 5,
        "nom posé sur des cartes": 13,
        "secret sans gestionnaire": 1,
    }
    assert len(CAS) == 114


def test_les_tables_de_la_forme_comptent_les_champs_de_la_docstring() -> None:
    """« 26 champs dont 15 requis » (docstring du test paramétré), recompté sur la table de
    chacun des 6 objets du script — `MARQUE` pour `secretManager` et pour `sticker` —, et un cas
    « champ requis manquant » par champ requis : un champ requis ajouté sans son cas rougit ici."""
    tables = (
        description.RACINE,
        description.MARQUE,
        description.ZONE,
        description.CARTE,
        description.MARQUE,
        description.LIEN,
    )

    assert sum(map(len, tables)) == 26
    assert sum(sum(table.values()) for table in tables) == 15
    assert len(FORMES["champ requis manquant"]) == 15


def test_une_passe_rend_toutes_les_erreurs_et_verifie_les_freres_d_un_noeud_fautif() -> None:
    """Une zone d'un autre type n'arrête pas la lecture de sa voisine côte à côte, ni des
    liens."""
    fautive = copy.deepcopy(BASE)
    fautive["zones"][0][0] = 42
    fautive["zones"][0][1]["rows"][0][0]["column"] = 9
    fautive["links"] = [{"from": "c", "to": "fantome"}]

    erreurs = description.valider(fautive, ICONES_TEMOINS)

    assert sorted(erreur.chemin for erreur in erreurs) == [
        "links[0].to",
        "zones[0][0]",
        "zones[0][1].rows[0][0].column",
    ]


def carte(identifiant: str, colonne: float, **autres: str) -> dict[str, Any]:
    """Une carte valide pour le jeu d'icônes témoin."""
    return {
        "id": identifiant,
        "name": identifiant.upper(),
        "icon": "globe",
        "column": colonne,
        **autres,
    }


VALIDES: dict[str, dict[str, Any]] = {
    "base-des-cas-d-erreur": BASE,
    "une-seule-section": {
        "intro": "Un service seul.",
        "columns": 1,
        "secretManager": {"name": "Bitwarden", "icon": "vault"},
        "zones": [
            {
                "label": "Serveur",
                "color": "grey",
                "rows": [[carte("app", 0, secret="la clé d'API")], [carte("base", 0)]],
            }
        ],
        "links": [{"from": "app", "to": "base"}],
    },
    "sans-lien": {
        "intro": "Deux sections sans flèche.",
        "columns": 2,
        "zones": [
            {"label": "Haut", "color": "blue", "rows": [[carte("a", 0.5)]]},
            {"label": "Bas", "color": "green", "rows": [[carte("b", 0), carte("c", 1)]]},
        ],
    },
    "sans-sections-cote-a-cote": {
        "intro": "Des sections empilées.",
        "columns": 3,
        "zones": [
            {"label": "Internet", "color": "blue", "icon": "globe", "rows": [[carte("v", 1)]]},
            {
                "label": "Hôte",
                "color": "red",
                "zones": [{"label": "Conteneurs", "color": "lane", "rows": [[carte("w", 2)]]}],
            },
        ],
        "links": [{"from": "v", "to": "w", "route": "right"}],
    },
    "sans-gestionnaire-de-secrets": {
        "intro": "Aucun secret marqué.",
        "columns": 2,
        "zones": [
            [
                {"label": "Gauche", "color": "gold", "span": [0, 0], "rows": [[carte("g", 0)]]},
                {"label": "Droite", "color": "orange", "span": [1, 1], "rows": [[carte("d", 1)]]},
            ]
        ],
        "links": [{"from": "g", "to": "d", "route": "under"}],
    },
    # Le sens compte : `a → b` et `b → a` sont deux liens.
    "liens-dans-les-deux-sens": {
        "intro": "Deux services qui s'appellent l'un l'autre.",
        "columns": 2,
        "zones": [{"label": "Serveur", "color": "grey", "rows": [[carte("a", 0), carte("b", 1)]]}],
        "links": [{"from": "a", "to": "b"}, {"from": "b", "to": "a", "route": "under"}],
    },
    # Le nom posé sous deux cartes de la dernière rangée, et un lien qui arrive par le flanc de sa
    # cible.
    "nom-sous-les-cartes-et-route-par-le-flanc": {
        "intro": "Un nom de groupe sous ses cartes.",
        "columns": 3,
        "zones": [
            {
                "label": "Serveur",
                "color": "grey",
                "labelUnder": ["b", "c"],
                "rows": [[carte("a", 1)], [carte("b", 0), carte("c", 2)]],
            }
        ],
        "links": [{"from": "a", "to": "c", "route": "under-side"}],
    },
    "nom-au-dessus-des-cartes": {
        "intro": "Un nom de groupe au-dessus de ses cartes.",
        "columns": 2,
        "zones": [
            {
                "label": "Serveur",
                "color": "grey",
                "labelOver": ["b"],
                "rows": [[carte("a", 0), carte("b", 1)]],
            }
        ],
    },
    # Sous un span : une zone sans span prend celui de sa parente, une autre a le sien, dedans.
    "sections-imbriquees-sous-un-span": {
        "intro": "Des sections dans des sections côte à côte.",
        "columns": 4,
        "zones": [
            [
                {
                    "label": "Gauche",
                    "color": "gold",
                    "span": [0, 1],
                    "zones": [{"label": "Dedans", "color": "lane", "rows": [[carte("g", 0.5)]]}],
                },
                {
                    "label": "Droite",
                    "color": "blue",
                    "span": [2, 3],
                    "zones": [
                        {
                            "label": "Dedans",
                            "color": "lane",
                            "span": [3, 3],
                            "rows": [[carte("d", 3)]],
                        }
                    ],
                },
            ]
        ],
    },
}


@pytest.mark.parametrize("valide", VALIDES.values(), ids=VALIDES.keys())
def test_une_description_d_une_autre_forme_est_valide(valide: dict[str, Any]) -> None:
    """Le skill ne suppose aucune architecture (#217, « Décisions », 2026-11-05)."""
    assert description.valider(valide, ICONES_TEMOINS) == []


def test_la_description_de_pacome_dev_est_valide_avec_les_icones_du_dossier() -> None:
    """La description committée, contre les icônes réellement copiées dans le skill."""
    pacome_dev = json.loads(PACOME_DEV.read_text(encoding="utf-8"))

    assert description.valider(pacome_dev, description.icones_disponibles()) == []


def test_la_cli_valide_la_description_de_pacome_dev() -> None:
    """Sortie 0 et la seule ligne « valide »."""
    done = run_in_pipe("schema-architecture", "description", str(PACOME_DEV))

    assert (done.returncode, done.stdout.decode("utf-8").splitlines()) == (0, ["valide"])


def test_la_cli_lit_une_description_precedee_d_un_bom(tmp_path: Path) -> None:
    """Un BOM UTF-8 en tête ne rend pas le fichier illisible : Windows PowerShell 5.1 en écrit un
    sous `Set-Content -Encoding UTF8` (mesuré le 2026-11-05, octets `EF BB BF`)."""
    chemin = tmp_path / "architecture.json"
    chemin.write_bytes(codecs.BOM_UTF8 + PACOME_DEV.read_bytes())

    done = run_in_pipe("schema-architecture", "description", str(chemin))

    assert (done.returncode, done.stdout.decode("utf-8").splitlines()) == (0, ["valide"])


def test_la_cli_releve_une_cle_en_double_que_json_loads_ecraserait(tmp_path: Path) -> None:
    """Le fichier se lit avec le hook qui garde les clés répétées : l'erreur porte le chemin de
    l'objet et nomme la clé."""
    texte = PACOME_DEV.read_text(encoding="utf-8")
    doublee = texte.replace('"columns": 4,', '"columns": 4, "columns": 4,', 1)
    assert doublee != texte
    chemin = tmp_path / "architecture.json"
    chemin.write_text(doublee, encoding="utf-8")

    done = run_in_pipe("schema-architecture", "description", str(chemin))

    assert (done.returncode, done.stdout.decode("utf-8").splitlines()) == (
        1,
        ['(racine) : clé en double, reçu "columns"'],
    )


def svg_temoins(dossier: Path, *chemins: str) -> None:
    """Écrit un SVG témoin à chaque chemin `<jeu>/<nom>.svg` de `dossier`."""
    for chemin in chemins:
        fichier = dossier / chemin
        fichier.parent.mkdir(parents=True, exist_ok=True)
        fichier.write_text("<svg/>", encoding="utf-8")


def test_le_dossier_d_icones_donne_a_chaque_nom_son_fichier(tmp_path: Path) -> None:
    """Le nom sans extension de chaque SVG des deux jeux, avec son fichier."""
    svg_temoins(tmp_path, "simple-icons/caddy.svg", "lucide/globe.svg")

    assert description.icones_disponibles(tmp_path) == {
        "caddy": tmp_path / "simple-icons" / "caddy.svg",
        "globe": tmp_path / "lucide" / "globe.svg",
    }


def test_un_nom_present_dans_les_deux_jeux_arrete_la_lecture_du_dossier(tmp_path: Path) -> None:
    """Le rendu n'a jamais à choisir entre deux fichiers : le nom en double est nommé."""
    svg_temoins(tmp_path, "simple-icons/globe.svg", "lucide/globe.svg", "lucide/vault.svg")

    with pytest.raises(description.Abandon, match="globe"):
        description.icones_disponibles(tmp_path)


def test_la_cli_rend_une_ligne_par_erreur_en_utf_8_dans_un_tube(tmp_path: Path) -> None:
    """Sortie 1, une ligne `<chemin> : <message>` par erreur, lisible en UTF-8 dans le tube que
    `run_in_pipe` met en cp1252 (`pipeline.config.md`, « Qualité »)."""
    fautive = copy.deepcopy(BASE)
    fautive["intro"] = 42
    fautive["links"] = [{"from": "a", "to": "fantôme"}]
    chemin = tmp_path / "architecture.json"
    chemin.write_text(json.dumps(fautive, ensure_ascii=False), encoding="utf-8")

    done = run_in_pipe("schema-architecture", "description", str(chemin))

    lignes = done.stdout.decode("utf-8").splitlines()
    assert done.returncode == 1
    assert [ligne.split(" : ")[0] for ligne in lignes] == ["intro", "links[0].to"]
    assert '"fantôme"' in lignes[1]


ILLISIBLES = {
    "fichier-absent": None,
    "pas-en-utf-8": '{"intro": "é"}'.encode("cp1252"),
    "json-mal-forme": b'{"intro": ',
}


@pytest.mark.parametrize("contenu", ILLISIBLES.values(), ids=ILLISIBLES.keys())
def test_la_cli_sort_en_2_avec_un_motif_d_une_ligne_sur_un_fichier_illisible(
    contenu: bytes | None, tmp_path: Path
) -> None:
    """Fichier absent, pas en UTF-8 ou JSON mal formé : sortie 2, une ligne sur la sortie
    d'erreur, rien sur la sortie standard."""
    chemin = tmp_path / "architecture.json"
    if contenu is not None:
        chemin.write_bytes(contenu)

    done = run_in_pipe("schema-architecture", "description", str(chemin))

    assert (done.returncode, done.stdout) == (2, b"")
    assert len(done.stderr.decode("utf-8").splitlines()) == 1
