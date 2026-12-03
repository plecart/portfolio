# 0034 — La collecte de Sentry 3 écrite en entier dans `data_collection`

- **Statut** : accepté
- **Date** : 2026-12-03
- **Décisions du cadrage** : D71 (`docs/cadrage-technique.md` §7), inchangée ; remplace, dans
  l'ADR 0027, l'énoncé « `send_default_pii` reste faux : ni adresse IP, ni cookie, ni en-tête
  d'autorisation, ni corps de requête, ni identifiant de l'auteur » (§ Décision, point « Sentry »),
  qui reste accepté pour tout le reste

## Contexte

L'ADR 0027 tient sa politique de données personnelles par une option de `sentry-sdk` 2 :
`send_default_pii` laissé faux. `sentry-sdk` 3 retire cette option, et `include_local_variables`
avec elle, au profit de `data_collection`, dont les défauts « collect more data than
`send_default_pii=False` did » (guide de migration 3.0.0, « Removed », « API », lu par context7
le 2026-12-03). La montée de Dependabot (#317) ne passe pas le contrôle de types : l'option des
variables locales n'existe plus (#324).

Dans le code de 3.0.2, une catégorie omise de `data_collection` prend son défaut (`_resolve`,
`sentry_sdk/data_collection.py`) : l'identité et l'adresse IP, tous les corps HTTP, les variables
locales d'une trace, les paramètres SQL et les arguments d'une tâche partent ; cookies, en-têtes et
paramètres d'URL partent derrière une liste de refus qui ne masque que les noms qu'elle sait
sensibles (`_SENSITIVE_DENYLIST`) — `CF-Connecting-IP`, l'adresse du visiteur que Cloudflare
transmet à l'origine, ou un `?q=` de l'admin, passent.

## Facteurs de décision

- Aucune donnée personnelle envoyée (D71 ; ADR 0027, « Facteurs de décision »).
- La politique « écrite explicitement dans la configuration de la collecte de Sentry 3, et non
  plus déduite d'un défaut que la bibliothèque peut changer » (#324, « Ce que j'attendais »).
- Ce qui part ne change pas en passant de 2.74.0 à 3.0.2, sauf un rétrécissement choisi.

## Options considérées

**Les catégories de `data_collection`**

1. **Chaque catégorie écrite**, aucune laissée à son défaut.
2. **La configuration du guide de migration**, qui reproduit « roughly » `send_default_pii=False`
   (« Migrating from `send_default_pii` to `data_collection` ») et laisse les autres catégories à
   leur défaut, dont `stack_frame_variables`.

**Cookies, en-têtes de requête, paramètres d'URL**

1. **Mode `off`**, natif : aucun ne part.
2. **Liste de refus** du guide de migration, et le crochet `without_request_headers` de la 2.x,
   qui retirait tous les en-têtes de l'événement, gardé dans `before_send`.

## Décision

**Option 1 dans les deux cas.**

- **La collecte s'écrit en entier dans `data_collection`** (`DATA_COLLECTION`,
  `apps/api/config/observability.py`), chaque catégorie nommée et fermée, sauf le contexte de code
  source : 5 lignes de part et d'autre de chaque ligne d'une trace (`frame_context_lines`), ce que
  2.74.0 envoyait déjà (`include_source_context`, vrai par défaut, `sentry_sdk/consts.py` ;
  5 lignes, `sentry_sdk/utils.py`). Ce que coupe chaque catégorie, et la fonction du SDK qui la
  lit, est écrit dans la docstring d'`init_sentry`.
- **Cookies, en-têtes et paramètres d'URL en mode `off`**, qui n'en garde aucun
  (`_apply_key_value_collection_filtering`, `sentry_sdk/data_collection.py`, 3.0.2). Le crochet
  `without_request_headers` sort : sans lui, la requête de l'admin en erreur du test de bout en
  bout ne laisse partir aucun en-tête, nom ou valeur (mesuré au transport factice le 2026-12-03,
  `test_rien_de_personnel_ne_part_d_une_requete_de_l_admin_en_erreur`).
- **Paramètres d'URL coupés : le seul rétrécissement voulu** de ce qui part (#324, décision du
  2026-12-03). En 2.74.0, la partie `?…` d'une adresse partait telle quelle
  (`_make_wsgi_event_processor`, `sentry_sdk/integrations/wsgi.py`) ; l'API publique n'en lit
  aucune, celles de l'admin — recherche `?q=`, filtres — peuvent porter un nom.
- **Les arguments d'une tâche en échec ne partent pas** (`queues`), comme en 2.74.0, qui les
  remplaçait par `[Filtered]` sans `send_default_pii` (`_make_event_processor`,
  `sentry_sdk/integrations/celery/__init__.py`) ; en 3.0.2, ils sont absents.
- **Hors de `data_collection`, parité avec 2.74.0** : Sentry Logs coupé
  (`LoggingIntegration(level=None)`), et aucune pile d'appels jointe à une erreur sans exception
  (`attach_stacktrace=False`). En 3.0.2, l'intégration `logging` envoie par défaut aux Sentry Logs
  tout événement d'au moins `INFO` (`DEFAULT_LEVEL`, `sentry_sdk/integrations/logging.py`), et
  `attach_stacktrace` vaut vrai (`sentry_sdk/consts.py`) ; en 2.74.0, `enable_logs` et
  `attach_stacktrace` valaient faux. Le cas « sentry-logs » de `STRUCTLOG_PATHS` et
  `test_une_erreur_journalisee_sans_exception_part_sans_pile_d_appels` les tiennent.
- **Un test par catégorie, plus un test d'ensemble** (`apps/api/tests/test_observability.py`) :
  `test_chaque_categorie_de_la_collecte_prend_sa_valeur` lit la valeur que Sentry a résolue à
  l'initialisation, et `test_la_table_couvre_chaque_categorie_de_la_collecte` rougit si une
  catégorie apparaît sans être couverte, ou sort de `DATA_COLLECTION`.

## Conséquences

**Positives**

- La politique se lit à un seul endroit, et un défaut que change une version du SDK ne la change
  plus.
- Les en-têtes que la chaîne de production ajoute — `CF-Connecting-IP`,
  `Cf-Access-Jwt-Assertion` — restent hors de Sentry sans crochet du projet.

**Négatives, assumées**

- Une erreur de l'admin ne dit plus quelle recherche ni quel filtre l'a déclenchée : la reproduire
  demande de refaire la requête.
- Ce que le code joindrait lui-même à un événement (`extra`, `set_context`) n'est plus masqué par
  le SDK : `EventScrubber` est retiré en 3 (guide de migration 3.0.0, « Removed », « API »).
  L'application n'en joint aucun ; une jointure ajoutée se filtre par le projet.
- Une montée de `sentry-sdk` qui ajoute une catégorie s'arrête au test d'ensemble, tant qu'elle n'a
  pas reçu sa valeur.

## Comparaison des options

| | Chaque catégorie écrite | Configuration du guide |
|---|---|---|
| Catégorie ajoutée par une version du SDK | le test d'ensemble rougit | part à son défaut |
| Variables locales d'une trace | fermées | ouvertes, à leur défaut |
| Verdict | **Retenue** | Écartée |

| | Mode `off` | Liste de refus et crochet |
|---|---|---|
| En-tête ajouté par un relais | ne part pas | retiré par le crochet du projet |
| Cookie, paramètre d'URL hors de la liste | ne part pas | part |
| Code du projet | aucun | un crochet et son test |
| Verdict | **Retenue** | Écartée |

## Conditions de réexamen

- Une montée de `sentry-sdk` qui ajoute une catégorie à `data_collection` : le test d'ensemble
  rougit, et la catégorie reçoit sa valeur ici.
