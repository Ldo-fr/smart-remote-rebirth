# Sevenhugs Smart Remote Rebirth (`SR1A`)

[🇬🇧 English](README.md) | **🇫🇷 Français**

---

[![hacs_badge](https://img.shields.io/badge/HACS-Custom%20Repository-orange.svg)](https://hacs.xyz/)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2025.2%2B-blue.svg)](https://www.home-assistant.io/)
[![Version](https://img.shields.io/github/v/release/Ldo-fr/smart-remote-rebirth?include_prereleases&color=yellow&label=version)](https://github.com/Ldo-fr/smart-remote-rebirth/releases)
[![Quality scale: Platinum](https://img.shields.io/badge/quality%20scale-platinum-E5E4E2?logo=homeassistant)](custom_components/smart_remote_rebirth/quality_scale.yaml)
[![CI](https://github.com/Ldo-fr/smart-remote-rebirth/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Ldo-fr/smart-remote-rebirth/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Intégration native **Home Assistant** (compatible HACS / Marketplace) et boîte à outils locale pour la télécommande universelle **Sevenhugs Smart Remote** (modèle `SR1A`, FCC ID `2AEVC-SR1A`).

---

> [!WARNING]
> ### ⚠️ PROJET EN VERSION DE TRAVAIL (ALPHA / EXPÉRIMENTAL)
> **Ce logiciel est une version de travail préliminaire fournie à des fins de test et de recherche communautaire.**
> - **Non destiné à la production :** Des instabilités, déconnexions ou changements de structure peuvent survenir au fil des mises à jour. Ne comptez pas sur cette intégration pour des systèmes d'alarme ou de sécurité critiques.
> - **Rétro-ingénierie indépendante :** Ce projet n'est ni affilié, ni soutenu par la société Sevenhugs (dont les serveurs cloud ont été définitivement arrêtés en mai 2022).
> - **Aucun cloud requis :** Toutes les communications s'effectuent à **100 % en local** sur votre réseau Wi-Fi (chiffrement SRP-6a, Ed25519, ChaCha20-Poly1305). Le firmware de la télécommande impose un nonce de chiffrement fixe, une faiblesse connue face à un attaquant présent sur votre réseau local : voir [`docs/PROTOCOL_AND_API.md` § 2.5](docs/PROTOCOL_AND_API.md).

> [!NOTE]
> ### 🎯 Périmètre & Objectif du projet
> **Le but de ce projet n'est pas de restaurer 100 % des fonctionnalités d'origine de la télécommande.**
> Les fonctionnalités qui dépendaient exclusivement des serveurs cloud ou de services tiers fermés — telles que la base de codes infrarouge cloud, le « Point Mode » avec ses balises UWB, le widget météo ou les intégrations propriétaires — ne sont pas recréées.
> L'objectif central est de **détourner et recycler la télécommande en contrôleur tactile 100 % local** : utiliser son écran pour déclencher des **webhooks locaux** et piloter instantanément vos entités, scénarios et automatisations **Home Assistant**.

> [!NOTE]
> ### 💡 Démarche du projet & Clause de non-affiliation
> **Je n'ai absolument rien à voir avec l'ancienne société Sevenhugs (Sevenhugs SAS) ou ses ayants droit.**
> Ce projet est une démarche personnelle, indépendante et bénévole de passionné. La Sevenhugs Smart Remote est un appareil matériel d'excellente facture qui s'est retrouvé prématurément privé de configuration suite à l'arrêt définitif des serveurs cloud en mai 2022.
> Mon unique objectif est de **redonner vie à un produit qui n'est plus supporté**, de sauver ces télécommandes de l'obsolescence programmée et d'éviter qu'elles ne finissent comme déchets électroniques au fond d'un tiroir, en leur offrant une seconde vie moderne et 100 % locale grâce à Home Assistant.

---

## 📊 État d'avancement des fonctionnalités

| Fonctionnalité | Statut | Description |
| :--- | :---: | :--- |
| **Appairage local graphique (Config Flow)** | ✅ Opérationnel | Découverte automatique mDNS (`_smart_remote._tcp.local.`), saisie du code PIN 8 chiffres dans l'UI Home Assistant, calcul SRP-6a non-bloquant. |
| **État & Connectivité (Diagnostic)** | ✅ Opérationnel | Suivi de l'état de connexion (en ligne / en veille / déconnecté) via scrutation locale périodique et récupération des métadonnées matérielles (firmware, MAC, série). |
| **Contrôle bidirectionnel (Webhooks locaux)** | ✅ Opérationnel | Réception sécurisée des appuis touches sur l'écran tactile (`local_only=True`, URL de webhook secrète, seules les entités exposées sont pilotables) et déclenchement instantané des services HA (`light`, `switch`, `scene`, `media_player`, etc.). |
| **Événements d'automatisation** | ✅ Opérationnel | Émission systématique de l'événement `smart_remote_button_pressed` sur le bus d'événements Home Assistant. |
| **Gestion de la veille (Deep Sleep)** | ✅ Opérationnel | Tolérance aux micro-coupures Wi-Fi lors de l'endormissement de la télécommande et reconnexion transparente lors de la reprise en main ; une synchronisation des boutons échouée pendant la veille est retentée automatiquement au réveil. |
| **Écrans Home Assistant (Options Flow)** | ✅ Opérationnel | Un ou plusieurs écrans Home Assistant sur la télécommande, chacun avec son nom et ses boutons (les entités choisies, dans votre ordre), gérés depuis l'interface de Home Assistant. |
| **Ordonnancement du carrousel & Renommage d'écrans** | ✅ Opérationnel | Réorganisation des écrans du carrousel (écrans Home Assistant compris), renommage/masquage et suppression définitive d'appareils via l'UI ou `smart_remote_rebirth.set_carousel_order`. |
| **Injecteur d'assistants Lua** | ✅ Opérationnel | Automatisation de la configuration des boutons webhooks via le serveur HTTP embarqué de la télécommande. |
| **Boutons de maintenance & Diagnostics HA** | ✅ Opérationnel | Entités boutons (`force_sync`, `ping`, `backup_config`), restauration des écrans depuis la sauvegarde (`restore_screens`) et téléchargement de diagnostic anonymisé Home Assistant (`diagnostics.py`). |
| **Écrans riches natifs (`sevenhugs.ui.light` / `sevenhugs.ui.media`)** | 🔬 Exploré, en pause | Utiliser les écrans du firmware (variateur, couleurs, contrôles multimédia) pour des entités Home Assistant. Un essai avec `emulated_hue` de Home Assistant a créé de vrais écrans lumière, mais l'allumage des lumières couleur échoue à cause d'un bug d'`emulated_hue`. Voir [`docs/PROTOCOL_AND_API.md` § 5](docs/PROTOCOL_AND_API.md). |

---

## 🚀 Installation dans Home Assistant

### Méthode 1 : Via HACS / Marketplace (Recommandé)

1. Assurez-vous que **HACS** (ou le nouveau menu **Marketplace** de Home Assistant 2026.11+) est installé.
2. Ouvrez **HACS / Marketplace** dans la barre latérale de Home Assistant.
3. Cliquez sur le menu en haut à droite (trois petits points) > **Dépôts personnalisés** (*Custom repositories*).
4. Renseignez :
   - **Dépôt** : `https://github.com/Ldo-fr/smart-remote-rebirth`
   - **Type** : `Intégration`
5. Cliquez sur **Ajouter**, puis recherchez **Smart Remote Rebirth**.
6. Cliquez sur **Télécharger**, puis **redémarrez Home Assistant**.

---

### Méthode 2 : Installation manuelle

1. Téléchargez ou clonez ce dépôt :
   ```bash
   git clone https://github.com/Ldo-fr/smart-remote-rebirth.git
   ```
2. Copiez le dossier `custom_components/smart_remote_rebirth` dans le répertoire `config/custom_components/` de votre Home Assistant :
   ```bash
   cp -r smart-remote-rebirth/custom_components/smart_remote_rebirth /chemin/vers/votre/config/custom_components/
   ```
3. **Redémarrez Home Assistant**.

---

## ⚙️ Configuration & Appairage

Une fois l'intégration installée et Home Assistant redémarré :

1. Allez dans **Paramètres > Appareils et Services > Ajouter une intégration**.
2. Recherchez **Smart Remote Rebirth**.
3. **Appairage assisté** :
   - Si votre télécommande est allumée et connectée au même Wi-Fi, elle est **détectée automatiquement** via mDNS. Sinon, entrez simplement son adresse IP locale.
   - Cliquez sur **Suivant**. L'intégration initialise le calcul d'empreinte matérielle SRP-6a (~16 secondes).
   - Un **code PIN à 8 chiffres** (`XXX-XX-XXX`) s'affiche sur l'écran tactile de la Smart Remote.
   - Saisissez ce code dans la fenêtre Home Assistant et validez sans attendre. *(Note : La télécommande affiche le code pendant environ 30 à 45 secondes avant de s'éteindre par sécurité. Si l'écran s'éteint ou si le code est refusé, la télécommande réinitialise la session : fermez la fenêtre de dialogue et relancez l'appairage pour générer un nouveau code).*
4. **C'est prêt !** Votre télécommande apparaît comme un appareil dans Home Assistant avec son capteur d'état de connectivité (`connectivity`) et ses boutons de diagnostic `force_sync` et `backup_config`. Un bouton `ping`, utile au dépannage, est désactivé par défaut : activez-le depuis la page de l'appareil.

> [!TIP]
> Une fois appairée, les clés cryptographiques de session sont conservées de manière sécurisée dans Home Assistant. Vous n'aurez **plus jamais besoin de ressaisir de code PIN**, même après un redémarrage de votre serveur ou de la télécommande.

> [!IMPORTANT]
> **Sécurité du webhook.** Les boutons de la télécommande appellent Home Assistant via une URL de webhook contenant un secret aléatoire, et seules les entités exposées dans **⚙️ Configurer** peuvent être pilotées par ce biais. Sans entité exposée, tous les appels sont refusés.
>
> **Mise à jour depuis la 0.9.x ou antérieure :** au premier démarrage après la mise à jour, l'intégration génère cette URL secrète et renvoie les boutons vers la télécommande. Si elle est en veille à ce moment-là, l'ancienne URL continue de fonctionner (avec les mêmes contrôles) jusqu'à ce que les boutons soient renvoyés avec succès. L'intégration réessaie automatiquement dès que la télécommande se réveille (prise en main, ou appui sur l'un de ses boutons) et à chaque démarrage de Home Assistant ; pour réessayer tout de suite, appuyez sur le bouton **Forcer la synchronisation**.

---

## 🎨 Écrans & ordre du carrousel (**⚙️ Configurer**)

Cliquez sur la roue crantée **⚙️ Configurer** de la carte **Smart Remote Rebirth** dans **Paramètres > Appareils et services**, puis choisissez :

1. **🏠 Écrans Home Assistant** : la liste de vos écrans Home Assistant avec leur nombre de boutons. Choisissez-en un pour le modifier, ou **➕ Ajouter un écran** :
   - **Nom** : le titre affiché sur la télécommande (par exemple `Salon`, `Chambre`) ;
   - **Entités** : les entités Home Assistant (`light`, `switch`, `scene`, `script`, `media_player`, etc.) affichées comme boutons sur cet écran. Faites-les glisser pour changer l'ordre des boutons ;
   - **Supprimer cet écran** : le retire de la télécommande.

   Seuls les écrans modifiés sont renvoyés à la télécommande. Un nouvel écran se place à la fin du carrousel.
2. **↕️ Ordre des écrans** : faites glisser les pastilles `🏠` (Home Assistant) et `📟` (autres appareils de la télécommande) pour changer l'ordre du carrousel. Cliquez sur `✕` sur une pastille `📟` pour supprimer définitivement l'appareil ; un écran Home Assistant se supprime depuis son propre formulaire.
3. **✏️ Renommer ou masquer un écran** : choisissez un écran `📟` de la télécommande, puis changez son nom ou masquez-le du carrousel. Réveillez la télécommande (prenez-la en main) avant de valider.
4. **⚙️ Paramètres avancés** : intervalle de rafraîchissement et délai d'attente. Les enregistrer renvoie aussi tous les écrans Home Assistant.

Les automatisations peuvent aussi utiliser ces actions (**Outils de développement > Actions**) :
- `smart_remote_rebirth.set_carousel_order` : réordonner, renommer ou masquer des écrans ;
- `smart_remote_rebirth.restore_screens` (voir [Sauvegarder et restaurer les écrans](#-sauvegarder-et-restaurer-les-écrans)).

Avec plusieurs Smart Remote, ces actions exigent le champ `entry_id` (le sélecteur **Smart Remote**) pour choisir la télécommande ciblée.

> [!NOTE]
> **Mise à jour vers la 0.13 :** vos entités deviennent un premier écran Home Assistant, avec le titre que vous aviez réglé, à la place qu'il occupait dans le carrousel. L'option *Épingler en premier* disparaît : c'est l'ordre des écrans qui décide. Le champ `webhook_screen_name` de `smart_remote_rebirth.restore_screens` est retiré (les noms des écrans Home Assistant viennent désormais de leurs propres réglages) ; retirez-le de vos automatisations si vous l'utilisiez.
>
> **La version 0.12 a retiré l'éditeur de grilles 6x12** ainsi que les actions `set_custom_ui_layout` et `restore_custom_ui_layout`. Les grilles déjà personnalisées restent telles quelles sur la télécommande. Retirez ces actions de vos automatisations si vous les utilisiez.

---

## 💾 Sauvegarder et restaurer les écrans

1. Appuyez sur le bouton **Sauvegarder la configuration** de la page de l'appareil. Home Assistant enregistre le carrousel (ordre, noms des écrans, écrans masqués). Ses attributs indiquent la date de la sauvegarde et le nombre d'écrans qu'elle contient. Chaque appui remplace la sauvegarde précédente.
2. Pour remettre les écrans, par exemple après une mauvaise manipulation, appelez l'action `smart_remote_rebirth.restore_screens` (**Outils de développement > Actions**). Les écrans supprimés depuis la sauvegarde sont ignorés et listés dans la réponse ; ceux ajoutés depuis restent à la fin du carrousel. Les écrans Home Assistant sont retrouvés par leur nom, bien que chacun soit recréé quand ses boutons sont renvoyés. La restauration ne change pas leurs noms : ils viennent de **⚙️ Configurer > 🏠 Écrans Home Assistant**.

> [!NOTE]
> La sauvegarde couvre ce que l'intégration sait réécrire. Elle ne contient **pas** les appareils eux-mêmes ni leurs codes infrarouges, et ne s'applique qu'aux appareils encore présents sur la télécommande : un appareil supprimé puis rajouté reçoit en général un nouvel identifiant, donc une réinitialisation ne se rattrape pas ainsi. L'application officielle rattachait une télécommande réinitialisée à sa configuration par le cloud Sevenhugs, qui n'existe plus.

---

## 🔄 Mise à jour des données

- Home Assistant interroge la télécommande sur votre réseau local toutes les **60 secondes** par défaut. Réglez cet intervalle dans **⚙️ Configurer > ⚙️ Paramètres avancés > Intervalle de rafraîchissement** (de 15 à 300 secondes).
- La télécommande coupe son Wi-Fi quand elle se met en veille. Un sondage manqué est donc normal : elle n'est déclarée **déconnectée** qu'après **3 sondages manqués d'affilée**, et redevient connectée au sondage réussi suivant.
- Prendre la télécommande en main ou appuyer sur l'un de ses boutons Home Assistant la réveille. L'intégration l'interroge aussitôt, et renvoie les boutons si un envoi précédent a échoué pendant sa veille.
- Une fois Home Assistant démarré, un écran Home Assistant n'est renvoyé à la télécommande que si ses boutons ont changé depuis son dernier envoi réussi ou s'il n'est plus sur la télécommande. Les noms des écrans et l'ordre du carrousel s'appliquent sans renvoyer les boutons. Pour renvoyer quand même tous les écrans, validez **⚙️ Configurer > ⚙️ Paramètres avancés** ou appuyez sur le bouton **Forcer la synchronisation**.
- Les appuis sur les boutons n'attendent pas le sondage : la télécommande appelle directement Home Assistant par le webhook.

---

## 💡 Exemples d'automatisations

**Réagir à un bouton de la télécommande.** Chaque appui émet l'événement `smart_remote_button_pressed`, avec `entity_id`, `domain` et `action` dans ses données :

```yaml
automation:
  - alias: "Smart Remote : mode cinéma"
    triggers:
      - trigger: event
        event_type: smart_remote_button_pressed
        event_data:
          entity_id: scene.cinema
    actions:
      - action: light.turn_off
        target:
          entity_id: light.salon
```

**Afficher l'écran de la télé en premier le soir :**

```yaml
automation:
  - alias: "Smart Remote : télé en premier le soir"
    triggers:
      - trigger: time
        at: "19:00:00"
    actions:
      - action: smart_remote_rebirth.set_carousel_order
        data:
          items:
            - "Panasonic TV"
            - "Home Assistant"
```

---

## ⚠️ Limites connues

- **Télécommande en veille :** pendant sa veille, Home Assistant ne peut pas la joindre. Les changements de carrousel, les modifications d'écran et la sauvegarde de la configuration échouent jusqu'à son réveil (prenez-la en main et réessayez).
- **Renvoyer un écran le recrée :** le firmware ne sait pas modifier les boutons d'un écran existant, donc un écran Home Assistant dont les boutons ont changé est recréé (même nom et même place dans le carrousel, nouvel identifiant sur la télécommande).
- **Firmware figé :** la télécommande tourne avec le firmware `0.76.4`, qui ne sera plus jamais mis à jour. Les fonctions qui dépendaient du cloud Sevenhugs (base de codes infrarouges, Point Mode, météo) ont disparu et ne sont pas recréées.
- **Pas de capteur de batterie :** ce firmware ne donne ni le niveau de batterie ni l'état de charge par son API locale.
- **Renommer un écran renomme son appareil** sur la télécommande, car le firmware tire le nom d'un écran de celui de son appareil.
- **Nonce de chiffrement fixe :** une faiblesse du firmware face à un attaquant présent sur votre réseau local, voir [`docs/PROTOCOL_AND_API.md` § 2.5](docs/PROTOCOL_AND_API.md).

---

## 🩺 Dépannage

- **La télécommande n'est pas découverte :** vérifiez qu'elle est sur le même réseau que Home Assistant, puis saisissez son adresse IP à la main. Une réservation DHCP sur votre box évite les changements d'adresse ; si l'adresse change quand même, la découverte la met à jour, ou utilisez **⋮ > Reconfigurer** sur l'intégration.
- **« La télécommande réinitialise sa session de sécurité » ou « a mis trop de temps à répondre » pendant l'appairage :** attendez une minute et réessayez. Si le problème persiste, redémarrez la télécommande.
- **Le PIN est refusé :** la télécommande annule la session quand son écran s'éteint. Fermez la boîte de dialogue et relancez l'appairage pour obtenir un nouveau PIN.
- **La télécommande apparaît déconnectée :** elle est sans doute en veille ; prenez-la en main. Pour tester la connexion à la demande, activez le bouton **Ping** (désactivé par défaut) sur la page de l'appareil.
- **Les boutons de la télécommande ne font rien :**
  - vérifiez que l'entité est exposée dans **⚙️ Configurer**, car les entités non exposées sont refusées ;
  - la télécommande appelle l'URL **Réseau local** définie dans **Paramètres > Système > Réseau** : ce doit être une adresse que la télécommande peut joindre sur votre Wi-Fi ;
  - après l'avoir changée, appuyez sur **Forcer la synchronisation** (ou validez **⚙️ Configurer > ⚙️ Paramètres avancés**) : les boutons sont renvoyés avec la nouvelle URL.
- **Home Assistant demande de s'authentifier à nouveau :** la télécommande a été réinitialisée ou a oublié Home Assistant. Suivez la notification pour l'appairer de nouveau ; les options et le webhook sont conservés.
- **Signaler un bug :** activez les journaux de débogage, puis téléchargez les diagnostics depuis la page de l'appareil (ils ne contiennent ni clé ni secret) et joignez les deux au ticket.

  ```yaml
  logger:
    logs:
      custom_components.smart_remote_rebirth: debug
  ```

---

## 🗑️ Supprimer l'intégration

1. *(Facultatif)* Ouvrez **⚙️ Configurer > 🏠 Écrans Home Assistant** et supprimez chaque écran pour le retirer de la télécommande. Sinon ils restent dans le carrousel, mais leurs boutons ne répondent plus une fois l'intégration supprimée.
2. Dans **Paramètres > Appareils et services**, ouvrez la carte **Smart Remote Rebirth**, cliquez sur le menu **⋮** de la télécommande puis sur **Supprimer**. Le webhook, les entités et la sauvegarde de configuration sont supprimés avec elle.
3. Pour désinstaller aussi les fichiers : dans **HACS**, ouvrez **Smart Remote Rebirth**, cliquez sur **⋮ > Supprimer**, puis redémarrez Home Assistant. En installation manuelle, supprimez le dossier `custom_components/smart_remote_rebirth` et redémarrez.

La télécommande conserve ses autres écrans ; vous pourrez la rajouter plus tard avec la procédure d'appairage habituelle.

---

## 🧪 Lancer les tests

La suite de tests fait tourner l'intégration dans un vrai Home Assistant, face à une télécommande virtuelle qui parle le vrai protocole : aucun matériel n'est nécessaire (Python 3.14 requis).
```bash
python3.14 -m venv .venv
.venv/bin/pip install -r requirements_test.txt
.venv/bin/python -m pytest
```
Détails dans [`docs/TEST_INFRA.md`](docs/TEST_INFRA.md).

---

## 🛠️ Documentation de référence & Outils CLI (`docs/` & `tools/`)

Pour les développeurs et passionnés souhaitant comprendre l'architecture ou manipuler directement l'API de la télécommande hors Home Assistant :

- [**`docs/PRD.md`**](docs/PRD.md) : **Product Requirements Document (Source Unique de Vérité)** — vision produit, périmètre, architecture en 4 piliers, contrats d'interfaces (`smart_remote_*`) et feuille de route (v0.5 $\rightarrow$ v1.0).
- [**`docs/PROTOCOL_AND_API.md`**](docs/PROTOCOL_AND_API.md) : Spécification complète et documentée du protocole (SRP-6a 3072-bit, Ed25519, X25519, ChaCha20-Poly1305, endpoints `/api/*`, assistants Lua `/rom/webapp/resources/setup.lua`, étude des écrans natifs et essai d'`emulated_hue`).
- [**`docs/TEST_INFRA.md`**](docs/TEST_INFRA.md) : Suite de tests (pytest contre un vrai Home Assistant et une télécommande virtuelle).
- [**`tools/pair_and_verify.py`**](tools/pair_and_verify.py) : Script autonome de jumelage initial en ligne de commande.
- [**`tools/pair_verify.py`**](tools/pair_verify.py) : Test rapide de session chiffrée et extraction des dumps d'état.
- [**`tools/sevenhugs_bridge.py`**](tools/sevenhugs_bridge.py) : Passerelle et studio Web local de configuration.
- [**`tools/diagnose_factory_reset.py`**](tools/diagnose_factory_reset.py) : Boîte à outils de diagnostic et sniffer MQTT 3.1.1 local (Python pur) pour les anciens firmwares (`X-Version: 21`) et télécommandes réinitialisées d'usine.

---

## 🤝 Contribution & Signalement de bugs

Les contributions sont les bienvenues ! N'hésitez pas à :
1. Ouvrir une **Issue** pour signaler un comportement anormal ou suggérer une amélioration.
2. Soumettre une **Pull Request** pour enrichir le support des entités ou affiner la documentation.

---

## 📄 Licence

Ce projet est distribué sous licence libre **MIT**. Consultez le fichier [LICENSE](LICENSE) pour plus d'informations.

