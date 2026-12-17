# Infrastructure de test — Sevenhugs Smart Remote

Tous les tests tournent avec pytest contre un vrai Home Assistant, fourni par
`pytest-homeassistant-custom-component`. La télécommande est remplacée par un faux appareil qui parle
le vrai protocole. Aucun module de Home Assistant n'est simulé.

```bash
# Python 3.14 requis (imposé par la version de Home Assistant installée par le plugin)
python3.14 -m venv .venv
.venv/bin/pip install -r requirements_test.txt
.venv/bin/python -m pytest
# Avec la couverture de code (échoue sous 95 %, seuil du niveau Silver de Home Assistant)
.venv/bin/python -m pytest --cov
# Typage strict de l'intégration (niveau Platinum), réglé dans pyproject.toml
.venv/bin/python -m mypy
```

La CI vérifie le typage puis exécute la suite avec la couverture, et Dependabot tient à jour la version du plugin (et donc celle de
Home Assistant) chaque mois.

## 1. Tests de bout en bout

L'intégration y est appairée par le vrai flux de configuration, puis pilotée par les vraies API de HA :
gestionnaire de flux, registres d'appareils et d'entités, pile HTTP, registre de services.

| Fichier | Couverture |
|---|---|
| `test_config_flow.py` | Appairage manuel et Zeroconf, PIN (formats, erreurs), télécommande occupée ou injoignable, coupure pendant l'échange de clés, appareil déjà configuré, mise à jour d'adresse par Zeroconf, reconfiguration, réauthentification, libération des sessions HTTP |
| `test_config_flow_errors.py` | Chaque erreur d'appairage traduite en message (occupée, délai dépassé, injoignable, erreur inattendue), anciens formats de réglages, éditeur d'écran quand la télécommande répond mal ou pas |
| `test_init.py` | Appareil et entités créés, rechargement, nouvelle tentative de setup quand la télécommande est injoignable, `runtime_data`, nettoyage complet après un échec d'installation |
| `test_coordinator_and_entities.py` | Télécommande endormie (trois sondages manqués avant la déconnexion, un seul message dans le journal), reconnexion, synchronisation des boutons relancée au réveil, boutons de diagnostic (Ping désactivé par défaut), réauthentification d'une télécommande réinitialisée |
| `test_options_flow.py` | Menu à deux entrées, écran par défaut, liste unique des écrans dans l'ordre du carrousel, réorganisation sans renvoi des boutons, modification d'un écran Home Assistant (nom, boutons, masquage), ajout à l'endroit déposé, suppression d'écrans et d'appareils (option ponctuelle), renommage et masquage d'un appareil, télécommande endormie, lignes refusées (nom vide ou en double, entités sur un appareil), liste de secours sans cache, paramètres avancés qui renvoient les écrans, bornes de l'intervalle |
| `test_webhook.py` | Boucle complète (options → boutons poussés sur la télécommande → appui → service), refus par défaut, entités exposées, domaines et actions autorisés, variantes de payload, erreurs 400 / 403 / 405, identifiant secret, réveil du coordinateur |
| `test_webhook_migration.py` | Ancienne URL de webhook servie jusqu'au remplacement des boutons, avec les mêmes contrôles |
| `test_services.py` | Services disponibles sans télécommande, carrousel, services de grilles retirés, validation des paramètres, erreurs traduites, `entry_id` requis avec plusieurs télécommandes |
| `test_diagnostics.py` | Diagnostics téléchargeables, sans aucun secret |
| `test_dynamic_api_version.py` | Négociation de la version d'API avec les anciens firmwares |
| `test_real_remote_behaviour.py` | Comportements relevés sur une vraie télécommande : `config_id` exigé pour modifier le carrousel, écrans renommés par leur appareil (`PUT /api/devices`), refus sans reconnexion, sauvegarde de la configuration conservée au rechargement et supprimée avec l'intégration |
| `test_screens_backup.py` | Sauvegarde du carrousel par le bouton, restauration par `restore_screens` (ordre, noms, visibilité, écrans Home Assistant recréés retrouvés par leur nom), sauvegarde 0.11 avec grilles, écrans disparus depuis la sauvegarde, absence de sauvegarde, erreurs traduites |
| `test_screen_sync.py` | Envoi des écrans Home Assistant : appareils nommés et placés en tête, redémarrage sans envoi, seul l'écran modifié renvoyé, renommage et ordre sans renvoi, écran vidé ou supprimé, écran disparu renvoyé, appareil Webhooks orphelin supprimé, renvoi forcé, nouvel essai après un échec, attente du démarrage de HA, raison journalisée, migration depuis la 0.12 |
| `test_screens_model.py` | Lecture tolérante des écrans des options, appareils déjà envoyés, résolution de l'ordre du carrousel, migration des options d'avant la 0.13 |
| `test_translations.py` | Chaque erreur levée a son message, avec les bons placeholders, en anglais et en français ; mêmes clés dans toutes les langues ; chaque bouton a son icône dans `icons.json` |

Les nouveaux tests s'écrivent de préférence dans ce style : passer par `hass.config_entries`, les
services et la pile HTTP plutôt que d'appeler les fonctions de l'intégration directement.

## 2. Tests unitaires et cas limites

- protocole et chiffrement : `test_crypto*.py`, `test_client.py`, `test_adversarial_deep_concurrency.py`,
  `test_adversarial_timeouts.py`, `test_client_error_paths.py` (réponses invalides, refus et erreurs
  réseau rejoués par une session HTTP scriptée) ;
- logique de l'intégration : `test_coordinator.py`, `test_entities.py`, `test_lua_injector.py`,
  `test_carousel.py` (fusion du carrousel), `test_one_shot_options_and_services.py`, `test_lifecycle_m3.py` ;
- cas limites (fuzzing, concurrence) : les fichiers `test_adversarial_*`.

Beaucoup de ces tests viennent de l'ancienne suite `unittest`. Ce sont des classes pytest qui
reçoivent le vrai `hass` par une fixture et gardent les assertions `self.assert*` grâce au mixin de
`unittest_compat.py`. `conftest.py` fournit aussi les helpers qu'ils utilisent : `new_config_flow` et
`new_options_flow` créent un flux rattaché à HA, `setup_via_ha` et `unload_via_ha` installent et
désinstallent une entrée par le gestionnaire de HA.

## 3. Faux appareil (`mock_remote.py`)

`MockSmartRemoteServer` est un serveur TCP local qui émule la télécommande SR1A avec le vrai protocole :
SRP-6a, Ed25519, Pair-Verify, API chiffrée ChaCha20-Poly1305, assistant Lua de l'écran Webhooks.
Des drapeaux injectent des pannes : télécommande occupée, coupure pendant l'échange de clés, contrôleur
oublié (`reject_pair_verify`), erreurs d'API, assistant Lua indisponible, etc. `start(port)` permet de
« réveiller » la télécommande sur le même port après un `stop()`.

Le plugin bloque le réseau : les tests qui parlent au faux appareil demandent la fixture
`socket_enabled`, et le faux appareil n'écoute que sur `127.0.0.1`.
