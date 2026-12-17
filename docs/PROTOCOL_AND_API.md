# Spécification Technique : Protocole & API de la Sevenhugs Smart Remote (`SR1A`)

Ce document rassemble l'ensemble des découvertes issues de la rétro-ingénierie réseau et logicielle de la **Sevenhugs Smart Remote** (modèle `SR1A`, firmware `0.76.4-19.6.3-ae`) et de l'application Android officielle (`com.sevenhugs.smartremote` v1.13.3).

**Sources.** Chaque information vient de l'une de ces trois sources, indiquée quand ce n'est pas évident :
- **APK** : code décompilé de l'application officielle (interfaces Retrofit `com.sevenhugs.smartremote.swagger.remote.Sr*Api`, modèles Moshi, intercepteurs OkHttp `com.sevenhugs.smartremote.business.api.*`). Les routes, méthodes HTTP, noms de champs JSON et types de réponse en sont tirés.
- **Appareil** : comportement constaté sur une vraie télécommande (firmware v0.76.4) par l'intégration.
- **Déduit** : hypothèse cohérente avec les deux, mais pas vérifiée.

Le moteur d'assistants Lua (section 4) n'est **pas** dans l'APK : son interface web était servie par un CDN Sevenhugs aujourd'hui éteint. Tout ce qui le concerne a été établi en interrogeant la télécommande.

---

## 1. Découverte réseau mDNS (`Bonjour / Zeroconf`)

La télécommande annonce un service HTTP sur le port TCP `80` sous le type `_smart_remote._tcp.local.` (clés TXT relevées sur le réseau ; l'application officielle ne les lit pas : elle identifie la télécommande en appelant `GET /api/hello`) :

| Clé TXT | Exemple de valeur | Signification |
| :--- | :--- | :--- |
| `md` | `SR1A` | Modèle matériel (`Smart Remote 1A`) |
| `id` | `5726` | Identifiant court de la télécommande (utilisé dans `Pair-Setup` M6 et `Pair-Verify` M2) |
| `sn` | `a06fe048b48b260139` | Numéro de série matériel |
| `fw` | `0.76.4-19.6.3-ae` | Version du firmware embarqué |
| `pv` | `1.0` | Version du protocole de jumelage |
| `sf` | `0` ou `1` | Status Flags (`1` = non jumelée, `0` = déjà jumelée) |
| `c#` | `1` | Compteur de configuration |
| `s#` | `1` | Numéro d'état |
| `ci` | `1` | Identifiant de catégorie d'accessoire |

---

## 2. Authentification et Cryptographie (`HAP` modifié)

La Smart Remote utilise une variante du **HomeKit Accessory Protocol (HAP)** sur HTTP standard (`port 80`), avec encodage **TLV8** (`Content-Type: application/pairing+tlv8`).

Toute cette section est vérifiée sur l'appareil : l'intégration s'appaire et ouvre ses sessions avec exactement ces paramètres.

### 2.1. En-têtes HTTP obligatoires
L'application officielle ajoute à **chaque** requête vers la télécommande (APK) :
```http
X-UUID: <controller_id>
X-Version: 31
X-Min-Version: 24
```
- `X-UUID` est ajouté par `CryptoInterceptor` sur toutes les requêtes, y compris `/pair-setup` et `/pair-verify`. Il contient l'identifiant du contrôleur (`controller_id`) enregistré lors de l'étape `M5` de `Pair-Setup`.
- `X-Version` / `X-Min-Version` sont ajoutés par `CheckApiInterceptor`, qui lit en retour les mêmes en-têtes dans la réponse de la télécommande. L'application exige une mise à jour d'elle-même si la télécommande annonce `X-Min-Version` > 31, et une mise à jour de la télécommande si celle-ci annonce `X-Version` < 24.
- `X-Version: 31` correspond à `api_version = 31` du firmware `0.76.4` (avec `min_api_version = 24`), valeurs que la télécommande renvoie aussi dans `RemoteInfo` (`GET /api/hello`).
- **Anciens firmwares (ex. API `21` / min `17`)** (appareil) : la télécommande rejette en `HTTP 403` toute requête dont `X-Min-Version` dépasse sa propre version d'API. `AsyncSmartRemoteClient` et `SmartRemoteConfigFlow` lisent ses en-têtes (y compris sur une réponse `403` ou `404` sur `/api/hello`) et abaissent les leurs en conséquence.
- `Connection: Keep-Alive` n'est pas exigé par l'APK (OkHttp réutilise les connexions de lui-même) mais il l'est par `/pair-verify` (section 2.3).

### 2.2. `POST /pair-setup` (Jumelage initial avec code PIN)
1. **M1 (Client $\rightarrow$ Remote)** :
   - TLV : `Tag 0x00 (Method) = 0x01`, `Tag 0x06 (State) = 0x01`.
   - **Particularité matérielle** : Le processeur embarqué de la télécommande met **~16 secondes** à calculer l'exponentiation modulaire SRP-6a 3072 bits avant de répondre avec `M2` et d'afficher le code PIN (`XXX-XX-XXX`) à l'écran. Le timeout HTTP client sur `M1` doit donc être d'au moins 30 à 60 secondes.
   - Si une session `Pair-Setup` précédente a expiré, le premier appel `M1` peut renvoyer `HTTP 500` (qui réinitialise l'état interne) ; il suffit alors de renvoyer `M1`.
2. **M2 (Remote $\rightarrow$ Client)** :
   - TLV : `Tag 0x06 (State) = 0x02`, `Tag 0x02 (Salt)` (16 octets), `Tag 0x03 (Public Key B)` (384 octets).
3. **Calculs SRP-6a (RFC 5054, groupe 3072-bit, $g = 5$, `SHA-512`)** :
   - Identifiant SRP : `I = "Pair-Setup"`, mot de passe : `P = "<XXX-XX-XXX>"` (avec les tirets).
   - Multiplicateur : $k = \text{SHA512}(\text{pad}_{384}(N) \parallel \text{pad}_{384}(g))$.
   - Paramètre de brouillage : $u = \text{SHA512}(\text{pad}_{384}(A) \parallel \text{pad}_{384}(B))$.
   - Clé privée dérivée du PIN : $x = \text{SHA512}(s \parallel \text{SHA512}(I \parallel \text{":"} \parallel P))$.
   - Secret partagé : $S = (B - k \cdot g^x)^ {a + u \cdot x} \bmod N$, puis $K = \text{SHA512}(S)$.
4. **M3 / M4 (Vérification SRP)** :
   - Envoi de `Tag 0x06 = 0x03`, `Tag 0x03 = A`, `Tag 0x04 = M1_proof`.
   - Réception de `Tag 0x06 = 0x04`, `Tag 0x04 = M2_proof`.
5. **M5 / M6 (Échange des clés permanentes Ed25519)** :
   - Clé de chiffrement dérivée via `HKDF-SHA512` (`salt="Pair-Setup-Encrypt-Salt"`, `info="Pair-Setup-Encrypt-Info"`, 32 octets).
   - Clé de signature contrôleur via `HKDF-SHA512` (`salt="Pair-Setup-Controller-Sign-Salt"`, `info="Pair-Setup-Controller-Sign-Info"`, 32 octets).
   - Signature Ed25519 sur `controller_sign_key || controller_id || client_ed25519_pk`.
   - Sub-TLV chiffré avec `ChaCha20-Poly1305` et nonce `\x00\x00\x00\x00PS-Msg05` : `Tag 0x03 (PublicKey)`, `Tag 0x01 (Identifier)`, `Tag 0x0A (Signature)`.
   - Réponse `M6` déchiffrée avec nonce `\x00\x00\x00\x00PS-Msg06` : contient `remote_id` (`Tag 0x01`, ex: `"5726"`) et `remote_public_key` (`Tag 0x03`, 32 octets Ed25519).

### 2.3. `POST /pair-verify` (Ouverture de session sans code PIN)
> [!CAUTION]
> **Deux conditions critiques pour que `M3` ne échoue pas en `HTTP 400` (`{'0x06': '04', '0x07': '02'}`)** :
> 1. **Même socket TCP (`Keep-Alive`)** : Les requêtes `POST /pair-verify` (M1) et `POST /pair-verify` (M3) **doivent impérativement transiter sur la même connexion TCP**. Si le client ferme le socket après M2, la télécommande détruit la clé éphémère X25519 et rejette M3.
> 2. **En-tête `X-UUID`** : L'en-tête HTTP `X-UUID: <controller_id>` doit être présent dès les requêtes `/pair-verify`.

1. **M1 (Client $\rightarrow$ Remote)** :
   - TLV : `Tag 0x03 = client_eph_x25519_pk` (32 octets), `Tag 0x06 = 0x01`.
2. **M2 (Remote $\rightarrow$ Client)** :
   - TLV : `Tag 0x03 = remote_eph_x25519_pk` (32 octets), `Tag 0x05 = encrypted_m2`, `Tag 0x06 = 0x02`.
   - Secret partagé X25519 : `shared_secret = X25519(client_eph_sk, remote_eph_pk)`.
   - Clé `verify_key` = `HKDF-SHA512(shared_secret, salt="Pair-Verify-Encrypt-Salt", info="Pair-Verify-Encrypt-Info", length=32)`.
   - `encrypted_m2` est déchiffré via `ChaCha20-Poly1305(verify_key, nonce=b"\x00\x00\x00\x00PV-Msg02")`.
3. **M3 (Client $\rightarrow$ Remote)** :
   - Signature Ed25519 : `sig = Ed25519.sign(client_sk, client_eph_pk + controller_id.encode('utf-8') + remote_eph_pk)`.
   - Sub-TLV : `encode_tlv([(0x0A, sig), (0x01, controller_id)])`.
   - Chiffrement : `enc_m3 = ChaCha20-Poly1305(verify_key, nonce=b"\x00\x00\x00\x00PV-Msg03").encrypt(sub_m3)`.
   - TLV externe : `encode_tlv([(0x05, enc_m3), (0x06, 0x03)])`.
4. **M4 (Remote $\rightarrow$ Client)** :
   - Réponse `HTTP 200` avec TLV `Tag 0x06 = 0x04`.

### 2.4. Dérivation des clés de session et chiffrement de `/api/*` (`CryptoInterceptor`)
Une fois `M4` reçu sur `/pair-verify`, deux clés symétriques de 32 octets sont dérivées de `shared_secret` via `HKDF-SHA512` avec `salt = b"Control-Salt"` :
- **`session_write_key`** (Client $\rightarrow$ Remote) : `info = b"Control-Write-Encryption-Key"`
- **`session_read_key`** (Remote $\rightarrow$ Client) : `info = b"Control-Read-Encryption-Key"`

D'après `CryptoInterceptor` (APK), tout chemin contenant `api` voit son corps de requête chiffré (s'il n'est pas vide) et son corps de réponse déchiffré (s'il n'est pas vide), d'un seul bloc avec **`ChaCha20-Poly1305`** et un **nonce fixe de 12 octets** :
```python
API_NONCE = b"\x00\x00\x00\x00HuMiThFr"  # 4 octets nuls + "HuMiThFr"
```
Il n'y a **aucun** découpage par blocs de 1024 octets ni préfixe de longueur de 2 octets (contrairement au HAP d'Apple) : le corps HTTP contient directement `ciphertext || poly1305_tag_16_bytes`.

**Exceptions constatées (appareil) :**
- `GET /api/hello` : l'application attend une réponse chiffrée (`RemoteInfo`), mais le firmware v0.76.4 répond en clair, parfois par un `404`. L'intégration ne s'en sert que pour savoir si la télécommande répond, sans en lire le contenu.
- L'assistant Lua `/api/devices/<package_id>/setup` (section 4) est entièrement en clair.

**Réponses d'erreur (APK et appareil).** Pour une réponse hors `2xx`, l'application tente de déchiffrer le corps ; si le déchiffrement échoue, elle garde le corps tel quel (pour une réponse `2xx`, un échec de déchiffrement est une erreur). Le corps est ensuite lu comme un `SrApiError` :
```json
{"code": 2075406, "message": "Configurations mismatch"}
```
Une erreur chiffrée avec la clé de session prouve que la session est valide : la requête a été refusée, se reconnecter n'y changera rien (`SmartRemoteRequestError` dans l'intégration). Une erreur en clair, ou un échec de déchiffrement sur une réponse `2xx`, signale au contraire une session que la télécommande ne reconnaît plus.

| Code | Message | Cause constatée |
| :--- | :--- | :--- |
| `2075406` | `Configurations mismatch` | `PATCH /api/settings` sans le `config_id` de la configuration active (appareil) |

### 2.5. Limite de sécurité connue : nonce fixe (imposé par le firmware)
Le nonce `HuMiThFr` est **le même pour tous les messages** chiffrés avec une même paire de clés de session. Or `ChaCha20-Poly1305` exige un nonce unique par message et par clé. Ce n'est pas un choix de l'intégration : le firmware `v0.76.4` n'accepte que ce nonce, et l'intégration ne peut pas le changer.

**Conséquences pour un attaquant qui capture le trafic Wi-Fi local** entre Home Assistant et la télécommande :
- **Confidentialité affaiblie :** deux messages chiffrés avec la même clé utilisent le même flux de chiffrement. Le XOR de deux messages capturés révèle le XOR de leurs contenus en clair, exploitable car ces contenus sont des JSON très prévisibles.
- **Intégrité affaiblie :** la clé Poly1305 à usage unique est elle aussi réutilisée. Avec deux messages capturés sous la même clé, un attaquant peut en principe forger un message accepté comme authentique.

**Atténuation dans l'intégration :** `AsyncSmartRemoteClient` renouvelle les clés de session par un nouveau `Pair-Verify` toutes les `MAX_REQUESTS_PER_SESSION_KEY` requêtes (50), ainsi qu'à chaque reconnexion. Cela limite le nombre de messages chiffrés sous une même clé, sans supprimer la réutilisation du nonce.

**Ce qui n'est pas affecté :** le jumelage (`/pair-setup`) et l'ouverture de session (`/pair-verify`) utilisent des nonces distincts par étape et des clés éphémères. La clé privée Ed25519 du contrôleur et le code PIN ne sont pas exposés.

En pratique, le risque suppose un attaquant déjà présent sur le réseau local et capable d'en capturer le trafic. Isoler la télécommande sur un réseau ou un VLAN dédié aux objets connectés le réduit.

---

## 3. Cartographie complète de l'API REST chiffrée (`/api/*`)

Tirée des interfaces Retrofit `com.sevenhugs.smartremote.swagger.remote.Sr*Api` de l'APK (URL de base : `http://<ip>/api/`). « Vérifié » signale les routes que l'intégration utilise sur une vraie télécommande.

| Interface APK | Méthode | Route | Corps envoyé | Réponse | Vérifié |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `SrHelloApi` | `GET` | `/api/hello` | — | `RemoteInfo` (servie en clair, cf. 2.4) | ✅ statut seul |
| `SrConfigApi` | `GET` | `/api/config` | — | `ConfigInfo` | ✅ |
| `SrConfigApi` | `POST` | `/api/config` | `HomeInfo` (configuration initiale) | — | |
| `SrConfigApi` | `PATCH` | `/api/config` | `SmartphoneInfo` | — | |
| `SrConfigApi` | `PUT` | `/api/config` | `ConfigInfo` (rattachement à une configuration existante, cf. § 3.2) | — | |
| `SrDeviceApi` | `GET` | `/api/devices` | — | `List<DeviceSummary>` | ✅ |
| `SrDeviceApi` | `POST` | `/api/devices` | `Control7H` (manifeste) | `Redirect` vers l'assistant Lua | ✅ |
| `SrDeviceApi` | `PATCH` | `/api/devices` | `DeviceInfo` (édition) | `Redirect` vers l'assistant Lua | |
| `SrDeviceApi` | `PUT` | `/api/devices` | `DeviceInfo` (mise à jour, renommage) | — | |
| `SrDeviceApi` | `DELETE` | `/api/devices` | `DeviceInfo` (corps requis) | — | ✅ |
| `SrDiscoverApi` | `GET` | `/api/discover` | — | `List<Control7H>` (appareils trouvés sur le réseau local) | |
| `SrManifestApi` | `GET` | `/api/manifests?types=…` | — | `List<Control7H>` (plugins embarqués) | ✅ |
| `SrCustomUiApi` | `GET` | `/api/custom/widgets` | — | `List<WidgetLayout>` | ✅ |
| `SrCustomUiApi` | `GET` | `/api/custom/{package_id}:{device_id}` | — | `CustomDevice` | ✅ |
| `SrCustomUiApi` | `PUT` | `/api/custom/{package_id}:{device_id}` | `CustomDevice` | — | ✅ |
| `SrCustomUiApi` | `GET` | `/api/custom/{package_id}:{device_id}/commands` | — | `List<DeviceCommands>` | |
| `SrCustomUiApi` | `PUT` | `/api/custom/restore` | `CustomDevice` | — | ✅ |
| `SrComponentsGroupApi` | `GET` | `/api/components-groups?categories=…` | — | `List<ComponentsGroup>` | |
| `SrComponentsGroupApi` | `POST` / `PUT` / `DELETE` | `/api/components-groups` | `ComponentsGroup` (corps requis pour `DELETE`) | — | ✅ `DELETE` |
| `SrAvSceneApi` | `GET` | `/api/av-scenes` | — | `List<AvScene>` | |
| `SrAvSceneApi` | `POST` / `PUT` / `DELETE` | `/api/av-scenes` | `AvScene` (corps requis pour `DELETE`) | — | |
| `SrAvSceneApi` | `GET` | `/api/av-scenes/{id}/sequences` | — | `List<Sequence>` | |
| `SrAvSceneApi` | `PUT` | `/api/av-scenes/{id}/sequences/{sequence_id}` | `Sequence` | — | |
| `SrAvSceneApi` | `PUT` | `/api/av-scenes/{id}/sequences/{sequence_id}/restore` | — | — | |
| `SrHomeSceneApi` | `GET` | `/api/home-scenes` | — | `List<HomeScene>` | |
| `SrHomeSceneApi` | `POST` / `PUT` / `DELETE` | `/api/home-scenes` | `HomeScene` (corps requis pour `DELETE`) | — | |
| `SrHomeSceneApi` | `PUT` | `/api/home-scenes/sources/{source}` | `List<…>` (scènes de la source) | — | |
| `SrSettingsApi` | `GET` | `/api/settings` | — | `Settings` | ✅ |
| `SrSettingsApi` | `PATCH` | `/api/settings` | `Settings` | — | ✅ |
| `SrRulesApi` | `GET` | `/api/settings/rules` | — | `Rules` | |
| `SrPasscodeApi` | `GET` | `/api/passcode` | — | `Passcode` | |
| `SrPasscodeApi` | `POST` | `/api/passcode` | `Passcode` | — | |
| `SrOsmApi` | `POST` | `/api/osm` | `Osm` (assistant infrarouge) | — | |
| `SrEntertainmentCenterApi` | `POST` | `/api/entertainment-center` | `EntertainmentCenter` | — | |
| `SrHomeKitApi` | `GET` / `POST` / `DELETE` | `/api/homekit/pairing` | `HomeKitInfo` (`POST`) | non typée (`GET`) | |

Les `DELETE` avec corps passent par `@HTTP(method="DELETE", hasBody=true)` : la télécommande identifie l'élément à supprimer par le corps, pas par l'URL.

### 3.1. Modèles JSON (APK)

Noms de champs tels que sérialisés par Moshi. Tous les champs sont facultatifs côté application, et Moshi n'envoie pas les champs vides.

| Modèle | Champs |
| :--- | :--- |
| `RemoteInfo` | `mac_address`, `firmware_version`, `serial_number`, `bootloader_version`, `environment`, `target`, `api_version` (entier), `min_api_version` (entier), `hk_home_id`, `is_hk_paired` (booléen), `config_id`, `config_name` |
| `ConfigInfo` | `config_id`, `config_key`, `config_name` |
| `Settings` | `config_id`, `carousel_order` (`List<CarouselOrder>`), `remotes` (`List<Remote>`), `av_scenes_order` (`List<AvSceneOrder>`), `home_scenes_order` (`List<HomeSceneOrder>`), `time_convention`, `passcode`, `units` (`{temperature}`), `location` (`{pos: {lat, lon}, city, state, country, timezone}`) |
| `CarouselOrder` | `id` (`<package_id>:<device_id>`), `name`, `category`, `hidden` (booléen), `ui_package_id`, `icon` |
| `Remote` | `id`, `ssid`, `mac_address`, `serial_number`, `firmware_version` |
| `DeviceSummary` | `category`, `devices_info` (`List<DeviceInfo>`) |
| `DeviceInfo` | `package_id`, `device_id`, `ui_package_id`, `device_type`, `name`, `brand_name`, `detail`, `model_name`, `customizable_ui` (booléen), `attached_av_scenes`, `attached_components_groups`, `av_scenes_compatibilities`, `home_scenes_compatibility` (booléen), `beta` (booléen), `type` |
| `Redirect` | `url` |
| `Control7H` | `id`, `name`, `type`, `version`, `api_level`, `author`, `contributors`, `bugs`, `description`, `device`, `img`, `keywords`, `id_code_set`, `category_uei`, `languages`, `license`, `official`, `preferred`, `ratings`, `beta`, `uis`, `url`, `store`, `scenes`, `setup` (`{fake_desktop}`) |
| `ComponentsGroup` | `package_id`, `id`, `name`, `icon`, `category`, `suggested_status`, `components` (`List<{id, package_id, device_id}>`), `hidden` |
| `CustomDevice` | `package_id`, `device_id`, `customized`, `components`, `layout` (`{fragments, top}`), `custom_limit_reached` |
| `HomeInfo` | `metadata` (`{name, lang}`), `user` (`{first_name, last_name, email}`), `smartphone` (`SmartphoneInfo`), `location`, `settings` (`{units, time_convention}`) |
| `SmartphoneInfo` | `model`, `os`, `version`, `public_key` |
| `Rules` | `sequence` (`{max_actions_nb, max_delay_per_action, max_delay_per_sequence}`) |
| `Passcode` | `passcode` |
| `HomeKitInfo` | `home_id`, `home_name` |
| `Osm` | `category`, `brand`, `location` |
| `SrApiError` | `code` (entier), `message` |

### 3.2. Comportements constatés sur l'appareil

- **`GET /api/settings`** (firmware v0.76.4) renvoie `location` (`timezone` seul), `time_convention`, `units`, `remotes`, `carousel_order`, `av_scenes_order`, `home_scenes_order` et `config_id`. Il n'y a ni batterie, ni nom, ni modèle : le numéro de série, l'adresse MAC et la version du firmware se lisent dans `remotes[0]`.
- **`PATCH /api/settings`** doit rappeler le `config_id` renvoyé par le `GET` (le modèle `Settings` le contient, l'application l'envoie donc à chaque modification) ; sans lui, la télécommande répond `HTTP 400` `{"code":2075406,"message":"Configurations mismatch"}`. L'ordre de `carousel_order` est appliqué, mais le `name` d'un écran est ignoré : il suit le nom de l'appareil. Pour renommer un écran, l'application renvoie le `DeviceInfo` complet de l'appareil (tel que lu dans `GET /api/devices`) avec le nouveau `name`, par `PUT /api/devices` (`DeviceRepositoryImpl.renameDevice` dans l'APK) ; l'intégration fait de même, et `PUT /api/components-groups` pour un groupe (déduit, pas encore constaté sur l'appareil).
- **`GET /api/config`** renvoie `ConfigInfo`, la clé `config_key` comprise (appareil).
- **`PUT /api/config`** n'est appelé que par l'écran d'installation de l'application (`PushHomePresenterImpl`) : pour une télécommande neuve ou réinitialisée, l'application cherche une « Home » dans sa base locale (`HomeRepositoryImpl`, qui ne garde que `id`, `key` et `name`) et l'envoie à la télécommande pour la rattacher à cette configuration ; sans Home, elle en crée une par `POST /api/config` (`HomeInfo`). `ConfigInfo` ne contient donc ni appareils ni écrans : leur contenu ne pouvait venir que du cloud Sevenhugs (déduit de l'APK, non vérifié dans le firmware), fermé depuis 2022. Ce n'est pas un moyen de restaurer une télécommande, et l'intégration ne l'appelle pas : son service `restore_screens` réécrit à la place le carrousel (`PATCH /api/settings`, `PUT /api/devices`) et les grilles 6x12 (`PUT /api/custom/{id}`, `PUT /api/custom/restore`) sauvegardés par le bouton de sauvegarde.

## 4. Moteur d'assistants Lua embarqué (`/rom/webapp/resources/setup.lua`)

### 4.1. Pourquoi l'application officielle affiche un écran blanc
Lorsqu'on ajoute un service Wi-Fi ou le plugin `sevenhugs.control.webhooks` via `POST /api/devices`, la télécommande prépare une session Lua interne et renvoie :
```json
{"url": "/api/devices/sevenhugs.control.webhooks/setup"}
```
Lorsque le WebView de l'application officielle effectue `GET http://<IP>/api/devices/sevenhugs.control.webhooks/setup` (en HTTP **non chiffré**), la télécommande renvoie :
- Un en-tête `Set-Cookie: 7HUGS_SID=<id_session>`
- Une coquille HTML de 677 octets qui charge `https://cdn.prod.cobra.sevenhugs.com/webapp/v2/static/js/app.js`.

Le domaine `cdn.prod.cobra.sevenhugs.com` étant éteint, le WebView reste blanc. Mais le moteur backend Lua (`/rom/webapp/resources/setup.lua`) est **intégralement hébergé dans la mémoire ROM de la télécommande**.

### 4.2. Protocole Server-Driven UI (`POST /api/devices/<package_id>/setup`)
En envoyant des requêtes `POST` en JSON (en clair, avec l'en-tête `Cookie: 7HUGS_SID=<id_session>`) à `/api/devices/<package_id>/setup`, `setup.lua` exécute la machine à états du plugin et renvoie la description JSON de chaque écran :

1. **Initialisation (Étape 1)** :
   - Requête : `POST /api/devices/sevenhugs.control.webhooks/setup` avec corps `{}`
   - Réponse :
     ```json
     {
       "title": "Add Webhooks",
       "state": "connect",
       "components": [
         {"resource": "me/banner_setup.png", "type": "image"},
         {"type": "spacer"},
         {"text": "Connect other services with Smart Remote through web requests...", "align": "center", "type": "text"},
         {"main": "Connect", "onclick": "main_page", "main_color": "#4eabff", "type": "list_button"}
       ]
     }
     ```
2. **Page principale des déclencheurs (`state = "main_page"`)** :
   - Requête : `{"state": "main_page"}`
   - Réponse : Liste `"id": "triggers_id"` contenant `"Add a trigger"` (`"onclick": "add_choice"`) et un bouton de validation finale `"Next"` (`"onclick": "done"`).
3. **Choix du type de déclencheur (`state = "add_choice"`)** :
   - Requête : `{"state": "add_choice"}`
   - Réponse : Propose `IFTTT Webhook trigger` (`"onclick": "ifttt_authentication"`) ainsi que la liste `"id": "methods_id"` contenant 4 méthodes HTTP locales :
     - `"id": "delete"` (`HTTP DELETE trigger`, `"onclick": "advanced_add_edit"`)
     - `"id": "get"` (`HTTP GET trigger`, `"onclick": "advanced_add_edit"`)
     - `"id": "post"` (`HTTP POST trigger`, `"onclick": "advanced_add_edit"`)
     - `"id": "put"` (`HTTP PUT trigger`, `"onclick": "advanced_add_edit"`)
4. **Formulaire d'ajout d'une requête HTTP (`state = "advanced_add_edit"`)** :
   - Requête : Transition vers `"state": "advanced_add_edit"` avec sélection de la méthode (`post`, `get`, `put` ou `delete`).
   - Réponse : Affiche les champs `"type": "input_text"` :
     - `"id": "url"` (*Request URL*, obligatoire)
     - `"id": "body"` (*Request Body (Optional)*, présent pour `POST` et `PUT`)
     - `"id": "name"` (*Display Name*, obligatoire)
     - Bouton `"onclick": "post_advanced_add_edit"`
5. **Enregistrement du déclencheur (`state = "post_advanced_add_edit"`)** :
   - Ajoute le déclencheur à la liste `triggers_id` et ramène à `main_page`.
6. **Finalisation (`state = "done"`)** :
   - Crée et persiste l'appareil `sevenhugs.control.webhooks` et ses commandes sur la télécommande.
   - Chaque passage par l'assistant crée un **nouvel** appareil, avec un nouvel identifiant (`sevenhugs.control.webhooks:<8 caractères hexadécimaux>`) : l'intégration supprime ensuite l'ancien avec `DELETE /api/devices`.
   - Plusieurs appareils Webhooks peuvent coexister : un essai de décembre 2026 (firmware v0.76.4) a créé un deuxième appareil à côté de l'écran Home Assistant, sans toucher le premier. Chacun est un écran distinct du carrousel, nommé « Webhooks » par défaut et ajouté en fin de carrousel. L'appareil d'essai a reçu 20 déclencheurs, tous enregistrés (`GET /api/custom/sevenhugs.control.webhooks:<id>/commands`) et affichés dans un écran qui défile. `DELETE /api/devices` le supprime ensuite sans effet sur l'autre.

### 4.3. Limite connue : format exact des requêtes
Le format attendu par `setup.lua` pour désigner un élément d'une liste ou remplir un champ n'est pas connu : il était défini par l'application web du CDN, absente de l'APK. `AsyncSmartRemoteClient.build_lua_payload` envoie donc la même valeur sous plusieurs noms de champs (`id`, `item`, `value`, `method`…) et dans plusieurs conteneurs (`values`, `inputs`, `form`…). Cela fonctionne sur le firmware v0.76.4, sans qu'on sache lequel est réellement lu.

Une précision a été établie lors de l'essai Hue (§5.5) : la valeur d'une `selection_list` doit être une **liste** d'identifiants, sous le nom du composant (`{"devices_selection": [1]}`, `{"lights_selection": [1, 2]}`), même quand la liste est à choix unique. Une valeur simple fait échouer l'étape avec l'écran « Uh Oh! » et le message `Error 2103506`.


---

## 5. Écrans natifs du firmware : étude de faisabilité (décembre 2026)

Objectif : savoir si les écrans riches du firmware (variateur et couleurs de `sevenhugs.ui.light`, écrans média) peuvent piloter des entités Home Assistant, au lieu des simples boutons de l'écran Webhooks. Sources : l'APK officiel (`SrDeviceApi`, `SrManifestApi`, `SrDiscoverApi`, modèles `Control7H` et `DeviceInfo`) et les dumps de la télécommande de novembre 2026 (`tools/dumps/`, non versionnés). Les sections 5.1 à 5.4 ont été écrites sans rien envoyer à la télécommande ; la section 5.5 rend compte de l'essai réel d'`emulated_hue` qui a suivi.

### 5.1. Comment un écran est créé

Un écran est un **appareil** composé de deux paquets intégrés au firmware :

- un paquet de contrôle (`package_id`, ex. `sevenhugs.control.hue`) : le pilote Lua qui parle à l'appareil réel ;
- un paquet d'interface (`ui_package_id`, ex. `sevenhugs.ui.light`) : l'écran affiché.

L'écran ne parle qu'à son paquet de contrôle, qui seul parle au réseau. Il n'existe pas d'écran `sevenhugs.ui.light` « générique » branché sur une URL : pour l'alimenter, il faut un paquet de contrôle qui parle à quelque chose que Home Assistant sait imiter.

Le parcours de l'application officielle :

1. `GET /api/manifests` : liste des paquets de contrôle du firmware (`List<Control7H>`), chacun avec sa méthode de découverte (`discover`) et ses écrans (`uis`) ;
2. `GET /api/discover` : appareils trouvés par la télécommande elle-même sur le réseau local (SSDP, UDP, nUPnP) ;
3. `POST /api/devices` avec le `Control7H` choisi : renvoie `{"url": "/api/devices/<package_id>/setup"}` ;
4. l'assistant Lua de ce paquet (§4.2), comme pour les Webhooks ; pour Hue, c'est là qu'on appuie sur le bouton du pont.

### 5.2. Paquets de contrôle du firmware (v0.76.4)

| Paquet | Type | Découverte | Écran |
| :--- | :--- | :--- | :--- |
| `hue` | wifi | SSDP (`SERVER` contient `IpBridge`, cible `urn:schemas-upnp-org:device:basic:1`) ; nUPnP via `meethue.com` | `ui.light` |
| `lifx` | wifi | UDP broadcast 56700 (protocole LIFX LAN) | `ui.light` |
| `tplink` | wifi | UDP broadcast 9999 (protocole Kasa chiffré XOR) | `ui.light`, `ui.plug` |
| `wemo` | wifi | SSDP / DLNA Belkin | `ui.plug` |
| `roku` | wifi | SSDP (`ST: roku:ecp`) | `ui.roku` (personnalisable) |
| `kodi` | wifi | SSDP MediaRenderer (`Kodi`) | `ui.kodi` (personnalisable) |
| `sonos`, `spotify`, `amazon_alexa`, `nest` | cloud | — | services hors ligne depuis la fin du cloud Sevenhugs |
| `apple_tv`, `android_tv`, `amazon_fire_tv`, `freebox` | wifi | protocoles propriétaires | écrans dédiés |
| `infrared`, `groups`, `av_scenes`, `webhooks` | — | — | déjà connus |
| `dummy_light`, `dummy_plug`, `dummy_speaker`, `dummy_tv`, `dummy_ble` | — | aucune | appareils de démonstration, sans réseau : inutilisables |

### 5.3. Verdict

**Pas de voie directe, mais deux voies indirectes prometteuses, qui reposent sur des intégrations officielles de Home Assistant.**

1. **Lumières via `emulated_hue` (le plus prometteur).** Home Assistant sait se faire passer pour un pont Hue v1 et y exposer n'importe quelle lumière, prise ou scène. Sa réponse SSDP correspond exactement à ce que cherche le paquet `hue` : `SERVER: FreeRTOS/6.0.5, UPnP/1.0, IpBridge/1.16.0` et `ST: urn:schemas-upnp-org:device:basic:1`. Il accepte l'appairage sans bouton physique (`POST /api` renvoie toujours un nom d'utilisateur). Les lumières Home Assistant apparaîtraient alors comme des lumières Hue, avec le vrai écran lumière : allumage, variateur, couleur ou température selon l'entité, et l'état réel affiché.
   - Prérequis probable : `emulated_hue` à l'écoute sur le **port 80** (les ponts Hue n'utilisent que ce port, et la sonde nUPnP du paquet est codée sur `:80`). Sur Home Assistant OS, ce port est libre sauf si un module complémentaire l'occupe.
   - Inconnues, à vérifier sur la télécommande : le pilote Lua accepte-t-il un second pont à côté d'un vrai pont Hue (la télécommande de test en a déjà un, avec 8 lumières) ? Utilise-t-il des points d'API v1 qu'`emulated_hue` ne fournit pas ?
2. **Commandes média via `emulated_roku`.** Home Assistant sait se faire passer pour un Roku (protocole ECP) : chaque touche reçue déclenche un événement `roku_command` utilisable dans les automatisations. Le paquet `roku` le découvrirait par SSDP (`ST: roku:ecp`), et son écran est personnalisable avec la grille 6×12 déjà prise en charge par l'intégration. On obtiendrait un écran de télécommande média (flèches, lecture, volume…) dont chaque touche pilote ce qu'on veut dans Home Assistant, sans écran d'état.

Écartés : `lifx` et `tplink` (aucune émulation dans Home Assistant, protocoles UDP à réimplémenter), `kodi` (il faudrait imiter l'API JSON-RPC de Kodi), les paquets `dummy_*` (aucun réseau) et les paquets cloud.

### 5.4. Ce que l'intégration aurait à faire

Rien côté émulation : `emulated_hue` et `emulated_roku` font partie de Home Assistant. L'intégration ajouterait un parcours d'ajout, sur le modèle des Webhooks : `GET /api/discover`, choix du pont ou du Roku émulé, `POST /api/devices`, puis l'assistant Lua du paquet. La première étape est un essai manuel sur la télécommande : activer `emulated_hue` sur le port 80, vérifier que `GET /api/discover` le trouve, puis dérouler l'assistant `sevenhugs.control.hue`.

### 5.5. Essai réel d'`emulated_hue` (17 décembre 2026)

Essai manuel sur la télécommande de test (firmware v0.76.4), avec cette configuration YAML de Home Assistant :

```yaml
emulated_hue:
  host_ip: 192.168.1.40   # adresse de Home Assistant sur le réseau de la télécommande
  listen_port: 80
  expose_by_default: false
  entities:
    light.lit:              # température de couleur seulement
      hidden: false
    light.nanoleaf_bedroom: # couleur hs + température
      hidden: false
    light.dressing:         # ampoule Hue, couleur xy + température
      hidden: false
```

**Résultat : l'écran lumière natif pilote bien des lumières Home Assistant, mais l'allumage et le blanc des lumières couleur échouent à cause d'`emulated_hue`.** L'essai s'arrête là pour le moment et l'intégration n'en tire aucun parcours d'ajout ; `emulated_hue` a été retiré de la configuration de test.

#### Découverte

- Home Assistant avait deux interfaces (Ethernet sur un autre sous-réseau, Wi-Fi sur celui de la télécommande). Sans `host_ip`, `emulated_hue` écoute et s'annonce sur la première adresse trouvée, ici l'Ethernet : la télécommande ne le voit pas et `GET /api/discover` renvoie `[]`. **`host_ip` doit être l'adresse de Home Assistant sur le sous-réseau de la télécommande** : la découverte SSDP est en multicast et ne traverse pas les sous-réseaux.
- Avec `host_ip`, la réponse SSDP (`SERVER: FreeRTOS/6.0.5, UPnP/1.0, IpBridge/1.16.0`) est reconnue et `GET /api/discover` renvoie le manifeste `sevenhugs.control.hue` (sans adresse : c'est l'assistant qui liste les ponts). Le port 80 était libre sur le Home Assistant de test.

#### Déroulé de l'assistant `sevenhugs.control.hue`

`POST /api/devices` avec le manifeste sans son bloc `discover`, puis l'assistant Lua (§4.2) sur `/api/devices/sevenhugs.control.hue/setup` :

| Écran (`state`) | Contenu | Requête suivante |
| :--- | :--- | :--- |
| `select` | « Philips Hue found! », liste `devices_selection` des ponts (ici « Home Assistant Bridge (192.168.1.40) ») | `post_select` avec `{"devices_selection": [1]}` |
| `press_button` | « Press the Hue Bridge button », chargement automatique d'une seconde | `post_press_button` ; `emulated_hue` accepte l'appairage dès la première interrogation |
| `scan_lights` | « Looking for light bulbs... », chargement automatique | `post_scan_lights` |
| `select_lights` | « N Light bulbs found! », liste à choix multiple `lights_selection` ; les lumières déjà ajoutées sont grisées (`enabled: false`) | `post_select_lights` avec `{"lights_selection": [1, 2]}` |
| — | `{"redirect": "/api/done"}` | — |

- Lors d'un second passage, la télécommande a gardé l'appairage : `post_select` mène directement à `scan_lights`.
- Chaque lumière devient un appareil `sevenhugs.control.hue:<uniqueid>` avec l'écran `sevenhugs.ui.light`, ajouté en fin de carrousel. Le nom est celui que donne le pont (le nom de l'entité, modifiable par `name:` dans la configuration d'`emulated_hue`).
- Les écrans existants ne sont pas touchés.

#### Fonctionnement

- **Température de couleur seule (`light.lit`) :** allumage, extinction et variateur fonctionnent.
- **Lumières couleur :** le choix d'une couleur fonctionne. L'allumage et le choix d'un blanc échouent sans message : la télécommande envoie alors à la fois `hue`/`sat` et `ct`, qu'`emulated_hue` transmet tels quels :

  ```
  homeassistant.turn_on  light.dressing  brightness: 255, hs_color: [54, 1], color_temp_kelvin: 6535
  ```

  Home Assistant refuse `hs_color` et `color_temp_kelvin` dans le même appel. L'appel, non bloquant, est rejeté sans trace dans le journal, et la lumière reste éteinte. `emulated_hue` attend 5 secondes un changement d'état qui ne vient pas, puis répond quand même par un succès. Un choix de couleur n'envoie que `hue`/`sat` (`hs_color: [224, 74]`) et passe.
- **Latence :** `emulated_hue` ne répond à un allumage ou une extinction qu'une fois le nouvel état reçu dans Home Assistant (5 secondes au plus). La télécommande attend cette réponse, et interroge la lumière affichée toutes les 2,5 secondes environ. On a mesuré environ 2 secondes pour `light.lit`, moins d'une seconde pour un appel réussi sur `light.dressing`, et 5 secondes pour chaque appel rejeté.

#### Pour reprendre plus tard

- **Correction nécessaire dans `emulated_hue`** (Home Assistant), pas dans l'intégration : quand une requête contient à la fois `hue`/`sat` et `ct`, n'en transmettre qu'un, par exemple la température quand la saturation est quasi nulle comme ici. Ni la configuration ni une lumière `template` ne contournent le refus, qui a lieu dans le service `light.turn_on` lui-même.
- **Ensuite, côté intégration :** un parcours d'ajout qui détecte `emulated_hue`, vérifie que la télécommande le découvre, puis déroule l'assistant ci-dessus. La configuration d'`emulated_hue` resterait à la charge de l'utilisateur (YAML uniquement).
- **Méthode de diagnostic :** le journal `aiohttp.access` en debug (`logger.set_level`) montre chaque requête de la télécommande vers le pont émulé avec sa durée ; les appels de service et leurs données se lisent dans le logbook des appels de service (réservé aux administrateurs).
- **`emulated_roku` (§5.3) n'a pas été essayé.**
