# Product Requirements Document (PRD) — Smart Remote Rebirth (`SR1A`)

---

## 1. Métadonnées et Rôle du Document

| Propriété | Valeur |
| :--- | :--- |
| **Nom du projet** | Smart Remote Rebirth (`smart_remote_rebirth`) |
| **Statut du document** | **Source Unique de Vérité (Single Source of Truth)** |
| **Version actuelle** | `0.14.0` (Jalons v0.4 à v0.14 complétés) |
| **Qualité Home Assistant** | Niveau **Platinum** de l'Integration Quality Scale (`quality_scale.yaml`) |
| **Matériel cible** | Sevenhugs Smart Remote (Modèle `SR1A`, FCC ID `2AEVC-SR1A`) |
| **Firmware de référence** | `0.76.4-19.6.3-ae` (`API Version 31`, `Min Version 24`) |
| **Plateforme cible** | Home Assistant Core `2025.2+` (HACS, ou Marketplace à partir de 2026.11) |
| **Licence** | MIT |

> [!IMPORTANT]
> Ce PRD constitue la **référence normative unique** du dépôt. Toute évolution du code, des tests ou de la documentation doit respecter les contrats d'architecture, de périmètre et de nommage définis ici.
> - Pour la spécification bas niveau du protocole cryptographique et des routes HTTP : voir [`docs/PROTOCOL_AND_API.md`](PROTOCOL_AND_API.md).
> - Pour l'architecture du banc de test autonome : voir [`docs/TEST_INFRA.md`](TEST_INFRA.md).

---

## 2. Vision Produit, Périmètre et Non-Objectifs

### 2.1. Problématique & Contexte
En mai 2022, l'arrêt définitif des serveurs cloud `*.sevenhugs.com` (`cdn.prod.cobra.sevenhugs.com`, `auth.sevenhugs.com`) a rendu l'application mobile officielle (`com.sevenhugs.smartremote`) inopérante (écran blanc dans le WebView lors de la configuration). Bien que le matériel de la télécommande **Sevenhugs Smart Remote (`SR1A`)** soit parfaitement fonctionnel, les appareils réinitialisés ou coupés du cloud se sont retrouvés inutilisables.

La rétro-ingénierie du firmware `0.76.4-19.6.3-ae` a démontré que la télécommande embarque en mémoire ROM un serveur HTTP autonome (port TCP `80`), une pile cryptographique locale dérivée de HomeKit HAP (SRP-6a 3072-bit, Ed25519, X25519, ChaCha20-Poly1305) ainsi qu'un moteur d'assistants Lua complet (`/rom/webapp/resources/setup.lua`) permettant de configurer des requêtes HTTP locales via le plugin `sevenhugs.control.webhooks`.

### 2.2. Objectif Produit
Offrir une seconde vie **100 % locale, durable et sans cloud** à la télécommande Sevenhugs Smart Remote en la recyclant comme **contrôleur tactile universel pour Home Assistant**, avec :
1. Une installation et un appairage **100 % graphiques** dans Home Assistant (zéro ligne de commande, zéro fichier YAML manuel).
2. Un déclenchement instantané des entités, scènes et automatisations Home Assistant via des webhooks locaux sécurisés.
3. Une boîte à outils CLI autonome (`tools/`) préservée pour l'exploration matérielle et le diagnostic hors Home Assistant.

### 2.3. Hors-Périmètre Explicite (Non-Goals)
Afin de garantir la cohérence et la maintenabilité du projet, les éléments suivants sont **exclus du périmètre** :
- **Restauration des fonctions cloud défuntes** : La base de données infrarouge cloud, le widget météo externe et les intégrations cloud propriétaires ne sont pas recréés.
- **Point Mode UWB (balises de localisation)** : Non requis pour l'usage en contrôleur de webhooks Home Assistant.
- **Architecture à base d'Add-on Docker séparé** : Écartée définitivement car incompatible avec *Home Assistant Container* et *Home Assistant Core*, et inutilement lourde en ressources.
- **Capteurs de télémétrie non exposés par le firmware `v0.76.4`** : L'endpoint réel `GET /api/settings` du firmware `v0.76.4` retourne uniquement les réglages et l'identité matérielle (`remotes[]` : `serial_number`, `id`, `firmware_version`, `mac_address` ; `carousel_order`, `config_id`, `location`, `units`, `time_convention`), cf. `docs/PROTOCOL_AND_API.md` §3.2. Il **n'expose pas** le niveau de batterie (`battery`), la puissance Wi-Fi (`wifi_signal`), l'état du socle de charge (`charging`) ni l'écran actif (`active_screen`). Ces capteurs fantômes ne font pas partie du produit et doivent être supprimés du code (`sensor.py` retiré).

---

## 3. Architecture et Structure Canonique du Dépôt

### 3.1. Choix Architectural : Intégration HACS Pure
L'intégration fonctionne exclusivement comme un composant natif asynchrone (`custom_components/smart_remote_rebirth/`) au sein de l'Event Loop de Home Assistant Core :
- **Compatibilité universelle (100 %)** : Fonctionne sur *Home Assistant OS*, *Supervised*, *Container* et *Core*.
- **Zéro port d'écoute supplémentaire** : Utilise `aiohttp` en sortie (TCP 80 vers la télécommande), le composant natif `zeroconf` (UDP 5353) pour la découverte mDNS, et le routeur natif `webhook` de Home Assistant (port 8123 existant).
- **Exécution non-bloquante** : Les calculs intensifs SRP-6a 3072-bit sont délégués au pool d'exécution (`hass.async_add_executor_job`).

```mermaid
flowchart LR
    subgraph HA["Home Assistant Core"]
        CF["ConfigFlow & OptionsFlow"]
        COORD["SmartRemoteDataUpdateCoordinator"]
        INJ["SmartRemoteLuaInjector"]
        WH["Webhook Handler (/api/webhook/smart_remote_*)"]
        CLIENT["AsyncSmartRemoteClient (aiohttp Keep-Alive + Crypto)"]
        BUS["HA Event Bus & Services"]

        CF --> CLIENT
        COORD --> CLIENT
        INJ --> CLIENT
        WH --> BUS
        WH -. "Wake-up" .-> COORD
    end

    subgraph SR["Sevenhugs Smart Remote (SR1A)"]
        HTTP["Serveur HTTP Port 80 (HAP TLV8 / ChaCha20-Poly1305)"]
        LUA["Moteur Lua (/rom/webapp/resources/setup.lua)"]
        TOUCH["Écran Tactile (Plugin sevenhugs.control.webhooks)"]
    end

    CLIENT -- "GET/POST/PATCH/DELETE /api/* (Chiffré)" --> HTTP
    CLIENT -- "POST /api/devices/.../setup (7HUGS_SID)" --> LUA
    TOUCH -- "POST JSON (LAN local_only)" --> WH
```

### 3.2. Arborescence Canonique en 4 Piliers
Le dépôt est structuré autour de quatre répertoires racine strictement délimités :

```text
smart-remote-rebirth/
├── .github/workflows/                      # Pipelines CI/CD (Ruff, Tests, HACS, Hassfest, Release)
├── custom_components/
│   └── smart_remote_rebirth/               # Pilier 1 : Intégration Home Assistant de production
│       ├── brand/                          # Icônes et logos HACS / Home Assistant (icon.png, logo.png)
│       ├── translations/                   # Traductions UI localisées (en.json, fr.json)
│       ├── __init__.py                     # Cycle de vie ConfigEntry (setup, unload, reload)
│       ├── backup.py                       # Sauvegarde privée (.storage) de la configuration et des écrans
│       ├── binary_sensor.py                # Capteur binaire de connectivité (connectivity)
│       ├── button.py                       # 3 boutons d'action (force_sync, ping, backup_config)
│       ├── carousel.py                     # Ordonnancement non destructif du carrousel (merge_carousel_order)
│       ├── client.py                       # Client HTTP Keep-Alive asynchrone et gestion de session
│       ├── config_flow.py                  # ConfigFlow (mDNS, IP, PIN, reauth, reconfigure) & OptionsFlow
│       ├── const.py                        # Constantes normatives du domaine
│       ├── coordinator.py                  # DataUpdateCoordinator et résilience Deep Sleep
│       ├── crypto.py                       # Primitives TLV8, SRP-6a, Ed25519, X25519, ChaCha20-Poly1305
│       ├── diagnostics.py                  # Export de diagnostic anonymisé Home Assistant
│       ├── entity.py                       # Classe de base commune et rattachement au Device Registry
│       ├── entry_updates.py                # Mise à jour des options sans rechargement de l'entrée
│       ├── icons.json                      # Icônes des entités
│       ├── lua_injector.py                 # Automatisation Server-Driven UI Lua (webhooks & carrousel)
│       ├── manifest.json                   # Métadonnées Home Assistant / HACS
│       ├── quality_scale.yaml              # Suivi des règles de l'Integration Quality Scale (niveau Platinum)
│       ├── runtime.py                      # Données d'exécution de l'entrée (entry.runtime_data)
│       ├── screens.py                      # Écrans Home Assistant des options (lecture, migration, ordre du carrousel)
│       ├── services.py                     # Enregistrement et traitement des services de l'intégration
│       ├── services.yaml                   # Définitions UI des services (set_carousel_order, restore_screens)
│       ├── strings.json                    # Chaînes de référence du ConfigFlow / OptionsFlow / Entités
│       └── webhook.py                      # Réception locale sécurisée, validation et dispatch HA
├── docs/                                   # Pilier 2 : Documentation de référence
│   ├── PRD.md                              # Ce document (Source Unique de Vérité produit & architecture)
│   ├── PROTOCOL_AND_API.md                 # Spécification rétro-ingénierie du protocole et de l'API
│   └── TEST_INFRA.md                       # Suite de tests (pytest, vrai Home Assistant)
├── tests/                                  # Pilier 3 : Suite de tests pytest contre un vrai Home Assistant (100% exécutés en CI)
│   ├── conftest.py                         # Fixtures (hass, télécommande virtuelle, entrée appairée) et helpers
│   ├── mock_remote.py                      # MockSmartRemoteServer (émulateur matériel TCP Keep-Alive)
│   └── test_*.py                           # Tests de bout en bout, unitaires, résilience et concurrence
├── tools/                                  # Pilier 4 : Boîte à outils CLI & exploration hors-HA
│   ├── pair_and_verify.py                  # Jumelage initial interactif en ligne de commande
│   ├── pair_verify.py                      # Vérification de session et extraction de dumps JSON
│   ├── sevenhugs_bridge.py                 # Passerelle et studio Web autonome historique
│   ├── diagnose_factory_reset.py           # Diagnostic anciens firmwares (API v21) & sniffer MQTT 3.1.1 local
│   └── smartremote_keys.example.json       # Modèle de fichier de clés pour les outils CLI
├── hacs.json                               # Déclaration de compatibilité HACS
├── pyproject.toml                          # Configuration de Ruff et de pytest
├── requirements.txt                        # Dépendances des outils CLI (cryptography)
├── requirements_test.txt                   # Dépendances de test (pytest-homeassistant-custom-component)
├── README.md                               # Documentation utilisateur principale (Anglais)
└── README.fr.md                            # Documentation utilisateur principale (Français)
```

### 3.3. Règles d'Hygiène du Dépôt et des Tests
1. **Exécution CI à 100 %** : La CI exécute `python -m pytest`, qui collecte les fichiers `tests/test_*.py` contre un vrai Home Assistant. Tout test destiné à la validation continue doit être préfixé par `test_`.
2. **Exclusion stricte des artefacts locaux (`.gitignore`)** : Les fichiers binaires d'analyse (`*.apk`, `*.dex`), les clés privées personnelles (`smartremote_keys.json`), les dumps d'état personnels (`*_dump.json`, `tools/dumps/`) et les environnements virtuels (`venv/`, `.pylib/`) ne doivent jamais être committés.

---

## 4. Conventions de Nommage et Contrats d'Interfaces

### 4.1. Identifiants Publics Home Assistant (`smart_remote_*`)
Tous les identifiants exposés dans Home Assistant utilisent exclusivement le préfixe **`smart_remote_`** :

| Contrat | Valeur Normative | Fichier Source |
| :--- | :--- | :--- |
| **Domaine de l'intégration (`DOMAIN`)** | `"smart_remote_rebirth"` | `const.py` |
| **Préfixe d'identifiant Webhook (`WEBHOOK_ID_PREFIX`)** | `"smart_remote_"` (ex: `smart_remote_{entry_id}_{secret}`) | `const.py` / `webhook.py` |
| **Route HTTP du Webhook** | `/api/webhook/smart_remote_{entry_id}_{secret}` — `{secret}` : jeton aléatoire de 256 bits (64 caractères hexadécimaux) généré au premier démarrage et persisté dans `entry.data["webhook_id"]` | `webhook.py` |
| **Politique d'autorisation du Webhook** | Refus par défaut : seules les entités listées dans les options (`entities`) sont pilotables, et `entity_id` est obligatoire | `webhook.py` |
| **Événement Bus Home Assistant (`EVENT_BUTTON_PRESSED`)** | `"smart_remote_button_pressed"` | `const.py` / `webhook.py` |

### 4.2. Convention de Nommage des Classes Python (`SmartRemote*`)
Pour éviter toute ambiguïté et maintenir une cohérence totale avec le domaine `smart_remote_rebirth` et la clause de non-affiliation, les classes internes du composant suivent la convention **`SmartRemote*`**. Les anciens alias `Sevenhugs*` ont été retirés :

| Rôle | Classe |
| :--- | :--- |
| **Client HTTP & Crypto** | `AsyncSmartRemoteClient` |
| **Exceptions Client** | `SmartRemoteError`, `SmartRemoteAuthError`, `SmartRemoteConnectionError` |
| **Coordinateur de données** | `SmartRemoteDataUpdateCoordinator` |
| **Flux de configuration** | `SmartRemoteConfigFlow`, `SmartRemoteOptionsFlowHandler` |
| **Entité de base** | `SmartRemoteBaseEntity` |
| **Capteur binaire** | `SmartRemoteConnectivityBinarySensor` |
| **Boutons de maintenance** | `SmartRemoteForceSyncButton`, `SmartRemotePingButton`, `SmartRemoteBackupConfigButton` |
| **Injecteur Lua** | `SmartRemoteLuaInjector` |

### 4.3. Contrat du Payload Webhook Entrant
Lorsqu'un utilisateur appuie sur un bouton généré sur l'écran tactile de la télécommande, celle-ci émet une requête HTTP `POST` (ou `PUT`) vers `http://<HA_IP>:8123/api/webhook/smart_remote_{entry_id}_{secret}` :

```json
{
  "event": "button_press",
  "domain": "light",
  "action": "toggle",
  "entity_id": "light.salon",
  "source_remote": "5726"
}
```
- **Règles de validation (`WEBHOOK_PAYLOAD_SCHEMA`)** :
  - `domain` *(obligatoire, `str` non vide)* : Domaine du service Home Assistant (ex: `light`, `switch`, `scene`, `media_player`).
  - `action` ou `service` *(obligatoire, `str` non vide)* : Nom du service à appeler (ex: `toggle`, `turn_on`).
  - `entity_id` *(optionnel, `str` ou `list[str]`)* : Entité(s) cible(s).
  - `data` / `service_data` / `params` / `parameters` *(optionnel, `dict`)* : Paramètres additionnels transmis à `hass.services.async_call`.
  - Tout payload malformé ou JSON invalide est rejeté immédiatement avec **`HTTP 400 Bad Request`**.
  - Tout appel vers un webhook d'une entrée déchargée retourne **`HTTP 404 Not Found`**.

### 4.4. Contrat de l'Événement Bus (`smart_remote_button_pressed`)
À chaque webhook valide reçu, l'intégration publie sur `hass.bus` l'événement `smart_remote_button_pressed` avec la structure suivante :

```json
{
  "entry_id": "01J...",
  "remote_id": "5726",
  "serial_number": "a06fe048b48b260139",
  "webhook_id": "smart_remote_01J...",
  "domain": "light",
  "action": "toggle",
  "entity_id": "light.salon",
  "payload": { ... }
}
```

---

## 5. Exigences Fonctionnelles (Functional Requirements)

### FR-1 : Découverte et Appairage Local (`ConfigFlow`)
1. **Découverte mDNS automatique (`async_step_zeroconf`)** :
   - Écoute le service `_smart_remote._tcp.local.`.
   - Extrait le numéro de série (`sn`) comme `unique_id`, l'identifiant court (`id`) et la version de firmware (`fw`).
   - Met à jour dynamiquement l'adresse IP (`CONF_HOST`) si le numéro de série est déjà configuré (`_abort_if_unique_id_configured(updates=...)`).
2. **Saisie manuelle IP (`async_step_user`)** :
   - Permet de saisir l'adresse IP et le port (défaut `80`) avec test de connectivité préalable (`GET /api/hello`, timeout `3.0s`).
3. **Négociation SRP-6a avec tolérance matérielle (`async_step_pair_init`)** :
   - Émet `POST /pair-setup` (`M1`) avec un timeout de **60 secondes** pour absorber les ~16 secondes de calcul d'exponentiation modulaire 3072-bit du microcontrôleur de la télécommande.
   - Si la télécommande renvoie `HTTP 500` (session précédente expirée), réinitialise proprement et réessaie automatiquement.
4. **Validation du PIN et Clés Permanentes (`async_step_pair_pin`)** :
   - Accepte le code PIN à 8 chiffres avec ou sans tirets (`12345678` ou `123-45-678`).
   - Exécute SRP-6a (`M3`/`M4`), l'échange de clés permanentes Ed25519 chiffré ChaCha20-Poly1305 (`M5`/`M6`), puis valide immédiatement une session `Pair-Verify` (`M1`-`M4`) sur le **même socket TCP Keep-Alive**.

### FR-2 : Reconfiguration et Réauthentification
1. **Flux de reconfiguration (`async_step_reconfigure`)** : Permet de modifier l'adresse IP de la télécommande, vérifie la session chiffrée et contrôle la correspondance du `serial_number` avant de recharger l'entrée.
2. **Flux de réauthentification (`async_step_reauth`)** : Déclenché automatiquement sur `ConfigEntryAuthFailed` (ex: après un Factory Reset de la télécommande). Renouvelle les clés cryptographiques tout en préservant l'`entry_id`, les entités, l'URL du webhook et les automatisations existantes.

### FR-3 : Périmètre Strict des Entités Home Assistant
Conformément aux capacités réelles de l'API `/api/settings` du firmware `v0.76.4`, l'intégration expose uniquement **2 plateformes** (`Platform.BINARY_SENSOR` et `Platform.BUTTON`) totalisant **4 entités actives par défaut** :

| Plateforme | `entity_key` | Classe d'appareil / Catégorie | Comportement |
| :--- | :--- | :--- | :--- |
| `binary_sensor` | `connectivity` | `CONNECTIVITY` / `DIAGNOSTIC` | Toujours `available=True`. Indique `on` lorsque la télécommande est connectée ou en veille tolérée (< 3 échecs), et `off` au-delà. Expose l'attribut `consecutive_failures`. |
| `button` | `force_sync` | `DIAGNOSTIC` (`mdi:sync`) | Force un rafraîchissement immédiat du coordinateur (`async_request_refresh`), puis renvoie les boutons si une synchronisation précédente a échoué (`resync_pending`). Sinon, il ne renvoie rien. |
| `button` | `ping` | `DIAGNOSTIC` (`mdi:network-outline`) | Émet un `GET /api/hello` (servi en clair par la télécommande, seul le statut compte) puis rafraîchit le coordinateur. |
| `button` | `backup_config` | `DIAGNOSTIC` (`mdi:cloud-download`) | Récupère `GET /api/config` (`config_id`, `config_name`, `config_key`) ainsi que les écrans (ordre, noms et visibilité du carrousel), et enregistre le tout dans un fichier privé de `.storage`, supprimé avec l'intégration. Chaque appui remplace la sauvegarde précédente. Expose `config_id`, `config_name`, `saved_at` et le nombre d'écrans et de grilles dans ses attributs, jamais la clé. |

> [!NOTE]
> Aucune plateforme `sensor.py` ni capteur binaire `charging` ne doit être exposé, le firmware `v0.76.4` ne fournissant pas ces métriques sur l'API locale.

### FR-4 : Résilience Deep Sleep et Coordinateur (`coordinator.py`)
1. **Polling périodique** : Interroge `GET /api/settings` toutes les `60` secondes par défaut (configurable entre `15` et `300` secondes).
2. **Tolérance à la veille profonde (Deep Sleep)** :
   - La télécommande coupe son Wi-Fi après 30 à 60 secondes d'inactivité hors de son socle.
   - En cas d'erreur réseau (`SmartRemoteConnectionError`, `TimeoutError`, `OSError`), le coordinateur incrémente `consecutive_failures` et **conserve les données en cache** sans lever `UpdateFailed` tant que `consecutive_failures < 3` (`SLEEP_CONSECUTIVE_FAILURES_THRESHOLD`).
3. **Réveil événementiel (`async_handle_wake_up`)** :
   - Dès réception d'un appel webhook entrant ou d'une synchronisation Lua réussie, le compteur `consecutive_failures` est remis à `0` et un rafraîchissement est déclenché en tâche de fond.
4. **Reconnexion paresseuse Keep-Alive** :
   - Si le socket TCP a été fermé pendant la veille, `AsyncSmartRemoteClient` ré-exécute automatiquement et de façon transparente le handshake `Pair-Verify` (`M1`-`M4`) avant de rejouer la requête `/api/*`.

### FR-5 : Sélection d'Entités, Nettoyage et Injection Lua (`OptionsFlow` & `lua_injector.py`)
1. **Domaines Home Assistant supportés (`DEFAULT_EXPOSED_DOMAINS`)** :
   - `light` (`toggle`), `switch` (`toggle`), `scene` (`turn_on`), `script` (`turn_on`), `button` (`press`), `cover` (`toggle`), `fan` (`toggle`), `media_player` (`toggle`), `input_boolean` (`toggle`), `automation` (`trigger`).
2. **Gestion unifiée dans l'Options Flow** :
   - Permet d'ajouter/retirer les entités Home Assistant à injecter sur la télécommande.
   - Permet de supprimer définitivement de la télécommande les anciens appareils ou groupes d'appareils (`DELETE /api/devices`, `DELETE /api/components-groups`, et nettoyage de `carousel_order` via `PATCH /api/settings`).
3. **Automatisation de la machine à états Lua (`SmartRemoteLuaInjector`)** :
   - Remplace proprement les anciens appareils `sevenhugs.control.webhooks` du carrousel pour éviter les doublons.
   - Pilote la machine à états `/api/devices/sevenhugs.control.webhooks/setup` avec le cookie de session `7HUGS_SID` (`connect` $\rightarrow$ `main_page` $\rightarrow$ `add_choice` $\rightarrow$ `advanced_add_edit` $\rightarrow$ `post_advanced_add_edit` $\rightarrow$ `done`).
   - En cas de télécommande en veille lors de la synchronisation, absorbe l'erreur sans crash et active `_pending_resync = True`.
4. **Envoi au démarrage uniquement si nécessaire** :
   - L'envoi de démarrage attend que Home Assistant ait fini de démarrer (`async_at_started`) : avant, les entités des autres intégrations ne sont pas encore chargées et leurs noms conviviaux manquent.
   - Chaque écran Home Assistant a son empreinte (boutons), enregistrée avec l'appareil Webhooks créé pour lui (`pushed_screens`, dans `entry.data`) après chaque envoi réussi. Seuls les écrans dont l'empreinte a changé sont renvoyés.
   - Les noms des écrans et l'ordre du carrousel ont leur propre empreinte (`last_sync_fingerprint`) : ils s'appliquent par `PATCH /api/settings`, sans renvoyer de boutons. Quand rien n'a changé, le démarrage n'envoie aucune requête.
   - Un écran est quand même renvoyé s'il a disparu de la télécommande, ou si l'utilisateur enregistre les paramètres avancés ou appuie sur `force_sync` (renvoi de tous les écrans). Les appareils Webhooks qui ne correspondent à aucun écran sont supprimés. La raison de chaque envoi est journalisée.

### FR-6 : Ordonnancement du Carrousel et Écrans (`carousel.py` & `OptionsFlow`)
1. **Menu d'accueil de l'Options Flow (`⚙️ Configurer`)** : `async_show_menu` avec deux entrées traduites :
   - **`📋 Écrans`** (`async_step_screens`) : une seule liste de tous les écrans de la télécommande, dans l'ordre du carrousel, rendue par le sélecteur d'objets de Home Assistant (`fields` + `multiple`, HA 2025.7 et plus) : poignée de glisser-déposer, crayon qui ouvre la fenêtre de l'écran (nom, entités dont l'ordre donne celui des boutons, masquage), corbeille et bouton « Ajouter » (nouvel écran Home Assistant). Chaque ligne garde une clé cachée (`home_assistant:<id>` ou l'identifiant de l'appareil) ; le sélecteur d'objets refusant les clés hors de ses champs, une sous-classe (`_ScreensSelector`) ne vérifie que la forme de la liste. Les appareils `📟` ne prennent pas d'entités ; leur nom et leur visibilité sont écrits sur la télécommande à la validation (télécommande endormie : erreur, formulaire gardé avec les modifications). Une ligne supprimée retire l'écran Home Assistant, ou supprime définitivement l'appareil (`delete_devices`).
   - **`⚙️ Paramètres avancés`** : intervalle de rafraîchissement et délai d'attente ; les enregistrer renvoie tous les écrans.
2. **Plusieurs écrans Home Assistant (`screens.py`)** :
   - Les options gardent la liste `screens` (`id`, `name`, `entities`, `hidden`), dans l'ordre de la liste. Chaque écran devient un appareil `sevenhugs.control.webhooks:*` distinct sur la télécommande (plusieurs peuvent coexister, et un écran de 20 boutons défile : vérifié sur la vraie télécommande).
   - L'ordre enregistré (`carousel_order`) désigne un écran Home Assistant par `home_assistant:<id>`, résolu vers son appareil du moment. Sans ordre enregistré, les écrans Home Assistant passent en tête.
   - Migration de la 0.12 (`async_migrate_entry`, version mineure 2) : les entités et le titre deviennent un premier écran, placé en tête si l'option d'épinglage l'était, sinon à sa place.
3. **Ordonnancement non-destructif du carrousel** : le service `smart_remote_rebirth.set_carousel_order` réordonne, renomme ou masque n'importe quel écran par son nom convivial, l'alias `"home_assistant"` ou son `component_id`, et peut épingler les écrans Home Assistant en tête (`pin_ha_first`).
4. **Grilles `6x12` : hors périmètre depuis la 0.12** : l'éditeur de grilles et les services `set_custom_ui_layout` / `restore_custom_ui_layout` ont été retirés (complexes pour un usage rare). Les grilles déjà personnalisées restent sur la télécommande ; l'API `SrCustomUiApi` reste documentée dans `docs/PROTOCOL_AND_API.md`.

### FR-7 : Sauvegarde et Restauration des Écrans (`backup.py` & `restore_screens`)
1. **Sauvegarde** : le bouton `backup_config` (FR-3) enregistre l'ordre, les noms et la visibilité du carrousel.
2. **Restauration (`smart_remote_rebirth.restore_screens`)** :
   - Remet l'ordre, les noms et la visibilité du carrousel. Les grilles `6x12` des sauvegardes faites avant la 0.12 sont ignorées.
   - Les écrans supprimés depuis la sauvegarde sont ignorés et listés dans la réponse du service ; les écrans ajoutés depuis restent en fin de carrousel.
   - Les écrans Home Assistant, recréés sous un nouvel identifiant à chaque renvoi de leurs boutons, sont retrouvés par leur nom (ou, s'il n'y en a qu'un de chaque côté, par leur préfixe `sevenhugs.control.webhooks:`). Leurs noms ne sont pas réécrits : ils viennent des options.
3. **Limites** : la sauvegarde ne contient ni les appareils eux-mêmes ni leurs codes infrarouges. Un appareil supprimé puis rajouté obtient en général un nouvel identifiant, si bien qu'une réinitialisation d'usine ne peut pas être annulée ainsi.

---

## 6. Exigences Non-Fonctionnelles, Qualité et CI/CD

1. **Zéro dépendance externe additionnelle** : `manifest.json` déclare `"requirements": []` car l'intégration s'appuie uniquement sur `aiohttp`, `cryptography` et `voluptuous` déjà fournis par Home Assistant Core.
2. **Qualité du code (Ruff)** : Conformité stricte aux règles `E`, `W`, `F`, `UP`, `I` sur Python 3.12+, pour tout le dépôt : intégration, tests et outils (`ruff check .`).
3. **Conformité HACS & Hassfest** : Validation systématique à chaque push et Pull Request via `.github/workflows/ci.yml`.
4. **Bilinguisme Français / Anglais** : Toutes les clés de `strings.json` doivent être présentes à l'identique dans `translations/fr.json` et `translations/en.json`.

---

## 7. Feuille de Route (Roadmap)

### ✅ Jalon v0.4 — Fondations & Contrôle Bidirectionnel par Webhooks
- Implémentation complète du protocole cryptographique (`crypto.py`, `client.py`).
- Config Flow graphique (mDNS, IP, PIN SRP-6a, `reconfigure`, `reauth`).
- Coordinateur résilient au Deep Sleep, Webhooks locaux (`local_only=True`), Injecteur Lua et Options Flow.

### ✅ Jalon v0.5 — Alignement PRD, Nettoyage & Diagnostics HA
- **Suppression des capteurs fantômes** : Retrait de `custom_components/smart_remote_rebirth/sensor.py`, retrait de `SevenhugsChargingBinarySensor` dans `binary_sensor.py`, et retrait des propriétés inutilisées (`battery`, `wifi_signal`, `charging`, `active_screen`) dans `coordinator.py` et les fichiers de traduction.
- **Unification du nommage `SmartRemote*`** : Renommage des classes internes `Sevenhugs*` en `SmartRemote*` dans `custom_components/smart_remote_rebirth/` (avec alias de rétro-compatibilité) et `tests/`.
- **Normalisation du dossier `tests/`** : Conversion des harnais `adversarial_*_harness.py` avec le préfixe `test_` et `load_tests` pour que 100 % des tests du dossier `tests/` soient exécutés par `python -m unittest discover tests` en CI.
- **Support Diagnostics HA (`diagnostics.py`)** : Ajout du téléchargement de diagnostic anonymisé (`async_get_config_entry_diagnostics`) pour faciliter le support utilisateur.

### ✅ Jalon v0.6 — Ordonnancement du Carrousel & Grilles Custom UI (`6x12`)
- **Réorganisation du carrousel (`carousel_order`)** : Renommage automatique de l'écran Webhooks en `"Home Assistant"` et positionnement en 1ère place du carrousel via `PATCH /api/settings`, prise en compte du réordonnancement dans l'Options Flow et ajout du service `smart_remote_rebirth.set_carousel_order`.
- **Grilles tactiles `6x12` (`SrCustomUiApi` — `custom_ui.py`)** : Constructeur déclaratif avec placement automatique sur la grille `6x12`, détection de collisions, découpage multi-pages et mode expert `raw_layout` via les services `smart_remote_rebirth.set_custom_ui_layout` et `smart_remote_rebirth.restore_custom_ui_layout`.

### ✅ Jalons v0.7 à v0.9 — Éditeur Graphique & Compatibilité Firmware
- **v0.7** : éditeur graphique des grilles `6x12` dans l'Options Flow.
- **v0.8** : menu d'accueil en un clic, avec un bouton par appareil de la télécommande (FR-6).
- **v0.9** : négociation dynamique de la version d'API (`X-Version` / `X-Min-Version`) avec les anciens firmwares.

### ✅ Jalon v0.10 — Sécurité, Tests contre un vrai Home Assistant & Niveau Platinum
- **Webhook sécurisé** : URL contenant un secret de 256 bits, refus par défaut des entités non exposées, ancienne URL servie jusqu'au renvoi réussi des boutons, renvoi automatique au réveil de la télécommande.
- **Tests** : suite pytest exécutée contre un vrai Home Assistant et une télécommande virtuelle qui parle le vrai protocole (`docs/TEST_INFRA.md`), couverture minimale de 95 %, typage strict (mypy).
- **Qualité** : erreurs traduites, comportements relevés sur la vraie télécommande (`config_id` exigé, écrans renommés par leur appareil), niveaux Gold puis Platinum de l'Integration Quality Scale.

### ✅ Jalon v0.11 — Sauvegarde des Écrans & Envoi au Démarrage
- **Sauvegarde et restauration des écrans** (FR-7) : bouton `backup_config` étendu et service `smart_remote_rebirth.restore_screens`, y compris pour l'écran Home Assistant recréé.
- **Envoi au démarrage** (FR-5) : uniquement une fois Home Assistant démarré, et seulement si les boutons ont changé.
- **Nettoyage** : retrait des alias `Sevenhugs*` et du code de compatibilité devenu inutile.

### ✅ Jalon v0.12 — Simplification de la Configuration
- **Retrait de la personnalisation des grilles `6x12`** : éditeur, services `set_custom_ui_layout` et `restore_custom_ui_layout`, grilles de la sauvegarde.
- **Nouvel écran « Renommer ou masquer un écran »** dans `⚙️ Configurer`, et menu d'accueil traduit.

### ✅ Jalon v0.13 — Plusieurs Écrans Home Assistant
- **Écrans Home Assistant multiples** (FR-6) : chacun avec son nom, ses entités et l'ordre de ses boutons, gérés depuis `⚙️ Configurer > 🏠 Écrans Home Assistant`.
- **Ordre des écrans** : pastilles `🏠` et `📟` ensemble ; le titre et l'épinglage disparaissent des paramètres avancés.
- **Envoi au plus juste** (FR-5) : seuls les écrans modifiés sont renvoyés ; noms et ordre s'appliquent sans renvoi.

### ✅ Jalon v0.14 (Actuel) — Un Seul Écran « Écrans »
- **Liste unique** (FR-6) : ordre, noms, boutons, masquage, ajout et suppression de tous les écrans dans une seule liste à glisser-déposer, qui remplace « Écrans Home Assistant », « Ordre des écrans » et « Renommer ou masquer un écran ».
- **Masquage des écrans Home Assistant**, enregistré dans leurs options.

### 💡 Jalon v1.0 (Long Terme / Exploratoire) — Interfaces Riches Natives
- **Objectif** : piloter des entités Home Assistant avec les écrans riches du firmware (`sevenhugs.ui.light` avec variateur et couleurs, écrans média), au lieu des boutons de l'écran Webhooks.
- **Étude** (`docs/PROTOCOL_AND_API.md` §5) : un écran natif ne parle qu'à son paquet de contrôle. Il n'y a donc pas de voie directe, et les paquets `dummy_*` sont inutilisables (aucun réseau). Restent deux voies indirectes, par les intégrations officielles `emulated_hue` (lumières) et `emulated_roku` (commandes média).
- **Essai `emulated_hue`** (§5.5) : la télécommande découvre le pont émulé et crée de vrais écrans lumière qui pilotent des lumières Home Assistant. L'allumage et le blanc des lumières couleur échouent toutefois : `emulated_hue` transmet `hs_color` et `color_temp_kelvin` ensemble, ce que Home Assistant refuse. Piste en pause, en attendant une correction d'`emulated_hue`. `emulated_roku` n'a pas été essayé.
