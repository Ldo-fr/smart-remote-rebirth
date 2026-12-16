# Infrastructure de test — Sevenhugs Smart Remote

Le projet a deux suites de tests, qui tournent dans des processus séparés. La suite historique
remplace les modules `homeassistant` par un faux Home Assistant, incompatible avec le vrai dans un
même processus. Une migration progressive vers le vrai Home Assistant est en cours.

## 1. Tests contre un vrai Home Assistant (`tests_ha/`)

Ces tests tournent contre un vrai Home Assistant, fourni par `pytest-homeassistant-custom-component`.
L'intégration y est appairée par le vrai flux de configuration, puis pilotée par les vraies API de HA :
gestionnaire de flux, registres d'appareils et d'entités, pile HTTP, registre de services.

| Fichier | Couverture |
|---|---|
| `test_config_flow.py` | Appairage manuel et Zeroconf, PIN (formats, erreurs), télécommande occupée ou injoignable, coupure pendant l'échange de clés, appareil déjà configuré, mise à jour d'adresse par Zeroconf, reconfiguration, réauthentification, libération des sessions HTTP |
| `test_init.py` | Appareil et entités créés, rechargement, nouvelle tentative de setup quand la télécommande est injoignable |
| `test_options_flow.py` | Menu, enregistrement des options avec rechargement, bornes de l'intervalle, suppression d'appareils (option ponctuelle) |
| `test_webhook.py` | Boucle complète (options → boutons poussés sur la télécommande → appui → service), refus par défaut, entités exposées, domaines et actions autorisés, variantes de payload, erreurs 400 / 403 / 405, identifiant secret, réveil du coordinateur |
| `test_services.py` | Services disponibles sans télécommande, carrousel, interface personnalisée, validation des paramètres, `entry_id` requis avec plusieurs télécommandes |

Les nouveaux tests des parties liées à Home Assistant vont dans `tests_ha/`.

```bash
# Python 3.14 requis
python3.14 -m venv .venv
.venv/bin/pip install -r requirements_test.txt
.venv/bin/python -m pytest
```

Le plugin bloque le réseau : les tests qui parlent au faux appareil demandent la fixture
`socket_enabled`, et le faux appareil n'écoute que sur `127.0.0.1`.

## 2. Suite historique (`tests/`)

Elle teste surtout la logique indépendante de Home Assistant, avec un faux HA (`tests/ha_mock.py`) :

- protocole et chiffrement (`test_crypto*.py`, `test_client.py`, `test_adversarial_deep_concurrency.py`,
  `test_adversarial_timeouts.py`, `test_dynamic_api_version.py`) ;
- coordinateur, entités et diagnostics (`test_coordinator.py`, `test_entities.py`, `test_diagnostics.py`,
  `test_resync_on_wake.py`, et les fichiers `test_adversarial_*` correspondants) ;
- synchronisation des boutons, interface personnalisée et migration du webhook (`test_lua_injector.py`,
  `test_custom_ui_and_carousel.py`, `test_webhook_migration.py`) ;
- cas limites du flux de configuration, des options et du cycle de vie qui n'ont pas encore
  d'équivalent dans `tests_ha/` (`test_adversarial_config_flow.py`, `test_adversarial_options_flow.py`,
  `test_adversarial_m*_lifecycle*.py`, `test_lifecycle_m3.py`, `test_one_shot_options_and_services.py`).

```bash
python3 -m unittest discover tests
```

## 3. Faux appareil (`tests/mock_remote.py`)

`MockSmartRemoteServer` est un serveur TCP local qui émule la télécommande SR1A avec le vrai protocole :
SRP-6a, Ed25519, Pair-Verify, API chiffrée ChaCha20-Poly1305, assistant Lua de l'écran Webhooks.
Il ne dépend d'aucun module Home Assistant et sert aux deux suites. Des drapeaux permettent d'injecter
des pannes (télécommande occupée, coupure pendant l'échange de clés, erreurs d'API, etc.).
