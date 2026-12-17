# Sevenhugs Smart Remote Rebirth (`SR1A`)

**🇬🇧 English** | [🇫🇷 Français](README.fr.md)

---

[![hacs_badge](https://img.shields.io/badge/HACS-Custom%20Repository-orange.svg)](https://hacs.xyz/)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2025.2%2B-blue.svg)](https://www.home-assistant.io/)
[![Version](https://img.shields.io/github/v/release/Ldo-fr/smart-remote-rebirth?include_prereleases&color=yellow&label=version)](https://github.com/Ldo-fr/smart-remote-rebirth/releases)
[![Quality scale: Platinum](https://img.shields.io/badge/quality%20scale-platinum-E5E4E2?logo=homeassistant)](custom_components/smart_remote_rebirth/quality_scale.yaml)
[![CI](https://github.com/Ldo-fr/smart-remote-rebirth/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Ldo-fr/smart-remote-rebirth/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Native **Home Assistant** integration (compatible with HACS / Marketplace) and local reverse-engineering toolkit for the **Sevenhugs Smart Remote** universal remote control (model `SR1A`, FCC ID `2AEVC-SR1A`).

---

> [!WARNING]
> ### ⚠️ WORK-IN-PROGRESS PROJECT (ALPHA / EXPERIMENTAL)
> **This software is a preliminary work-in-progress provided for testing and community research purposes.**
> - **Not intended for production:** Instabilities, temporary disconnects, or structure adjustments may occur across updates. Do not rely on this integration for critical alarm or security systems.
> - **Independent reverse-engineering:** This project is neither affiliated with nor endorsed by Sevenhugs Inc. / SAS (whose cloud servers were permanently decommissioned in May 2022).
> - **100% local, no cloud required:** All communications take place strictly **locally over your Wi-Fi network** (SRP-6a, Ed25519, ChaCha20-Poly1305 encryption). The remote's firmware imposes a fixed encryption nonce, a known weakness against an attacker on your local network: see [`docs/PROTOCOL_AND_API.md` § 2.5](docs/PROTOCOL_AND_API.md).

> [!NOTE]
> ### 🎯 Project Scope & Purpose
> **The goal of this project is not to restore 100% of the original features.**
> Proprietary cloud-dependent features — such as the online infrared code database, the "Point Mode" room beacons (UWB), the weather widget, or native legacy cloud integrations — are not being recreated.
> The primary objective is to **repurpose the remote as a 100% local touch controller**: leverage its display and touchscreen to trigger **local webhooks** and effortlessly drive your **Home Assistant** entities, scenes, and automations.

> [!NOTE]
> ### 💡 Project Motivation & Non-Affiliation Disclaimer
> **I have absolutely no affiliation with the former Sevenhugs company (Sevenhugs SAS) or its successors.**
> This project is an independent, non-profit personal initiative driven by hobbyist passion. The Sevenhugs Smart Remote is a beautifully engineered piece of hardware that became prematurely unusable following the permanent shutdown of its original cloud servers in May 2022.
> My sole purpose is to **bring a discontinued product back to life**, save these remotes from planned obsolescence and prevent them from ending up as electronic waste in drawers, giving them a modern, 100% local second life powered by Home Assistant.

---

## 📊 Feature Status & Roadmap

| Feature | Status | Description |
| :--- | :---: | :--- |
| **Local Graphical Pairing (Config Flow)** | ✅ Operational | Automatic mDNS discovery (`_smart_remote._tcp.local.`), 8-digit PIN entry in Home Assistant UI, non-blocking asynchronous SRP-6a computation. |
| **Status & Connectivity (Diagnostics)** | ✅ Operational | Connection status tracking (online / deep sleep / disconnected) via periodic local polling and hardware metadata inspection (firmware, MAC, serial). |
| **Bidirectional Control (Local Webhooks)** | ✅ Operational | Secure touch screen button presses reception (`local_only=True`, secret webhook URL, only the entities you expose can be controlled) triggering instantaneous HA services (`light`, `switch`, `scene`, `media_player`, etc.). |
| **Automation Events** | ✅ Operational | Systematic firing of the `smart_remote_button_pressed` event on the Home Assistant event bus. |
| **Deep Sleep Management** | ✅ Operational | Tolerance to Wi-Fi sleep cycles when the remote sleeps and seamless keep-alive reconnection when picked up; a button sync that failed while the remote was asleep is retried automatically on wake-up. |
| **Home Assistant Screens (Options Flow)** | ✅ Operational | One or more Home Assistant screens on the remote, each with its own name and buttons (the entities you choose, in your order), managed from the Home Assistant UI. |
| **Carousel Ordering & Screen Renaming** | ✅ Operational | Reorder screens in the remote carousel (Home Assistant screens included), rename or hide screens, and permanently delete devices, via UI or `smart_remote_rebirth.set_carousel_order`. |
| **Lua Assistant Injector** | ✅ Operational | Automated webhook button provisioning pushed directly to the remote's embedded HTTP server. |
| **Maintenance Buttons & HA Diagnostics** | ✅ Operational | Dedicated buttons (`force_sync`, `ping`, `backup_config`), screen restore from the backup (`restore_screens`) and anonymized Home Assistant diagnostics download (`diagnostics.py`). |
| **Native Rich UI Screens (`sevenhugs.ui.light` / `sevenhugs.ui.media`)** | 🔬 Explored, on hold | Using the firmware's own screens (dimmer, colours, media controls) for Home Assistant entities. A trial through Home Assistant's `emulated_hue` created real light screens, but turning colour lights on fails because of an `emulated_hue` bug. See [`docs/PROTOCOL_AND_API.md` § 5](docs/PROTOCOL_AND_API.md). |

---

## 🚀 Installation in Home Assistant

### Method 1: Via HACS / Marketplace (Recommended)

1. Ensure **HACS** (or the new **Marketplace** menu in Home Assistant 2026.11+) is installed.
2. Open **HACS / Marketplace** in the Home Assistant sidebar.
3. Click the top-right menu (three dots) > **Custom repositories**.
4. Fill in:
   - **Repository**: `https://github.com/Ldo-fr/smart-remote-rebirth`
   - **Type**: `Integration`
5. Click **Add**, then search for **Smart Remote Rebirth**.
6. Click **Download**, then **restart Home Assistant**.

---

### Method 2: Manual Installation

1. Download or clone this repository:
   ```bash
   git clone https://github.com/Ldo-fr/smart-remote-rebirth.git
   ```
2. Copy the `custom_components/smart_remote_rebirth` folder into your Home Assistant's `config/custom_components/` directory:
   ```bash
   cp -r smart-remote-rebirth/custom_components/smart_remote_rebirth /path/to/your/config/custom_components/
   ```
3. **Restart Home Assistant**.

---

## ⚙️ Configuration & Pairing

Once the integration is installed and Home Assistant has restarted:

1. Navigate to **Settings > Devices & Services > Add Integration**.
2. Search for **Smart Remote Rebirth**.
3. **Guided Pairing**:
   - If your remote is powered on and connected to the same Wi-Fi network, it will be **discovered automatically** via mDNS. Otherwise, manually enter its local IP address.
   - Click **Next**. The integration initiates the SRP-6a hardware calculation (~16 seconds).
   - An **8-digit PIN code** (`XXX-XX-XXX`) will appear on the touchscreen of your Smart Remote.
   - Enter this PIN in Home Assistant and validate promptly. *(Note: The remote displays the PIN for about 30 to 45 seconds before putting its screen to sleep. If the screen turns off or the code is rejected, the remote cancels the session: close the dialog and restart pairing to generate a new PIN).*
4. **All set!** Your remote appears as a device in Home Assistant with its connectivity status sensor (`connectivity`) and its diagnostic buttons `force_sync` and `backup_config`. A `ping` button, useful for troubleshooting, is disabled by default: enable it from the device page.

> [!TIP]
> Once paired, cryptographic session keys are securely stored in Home Assistant. You will **never need to re-enter a PIN code**, even after restarting Home Assistant or rebooting the remote control.

> [!IMPORTANT]
> **Webhook security.** The remote's buttons call Home Assistant through a webhook URL containing a random secret, and only the entities you expose in **⚙️ Configure** can be controlled through it. With no exposed entity, every call is rejected.
>
> **Upgrading from 0.9.x or earlier:** on the first start after the update, the integration generates this secret URL and pushes the buttons again to the remote. If the remote is asleep at that moment, the old URL keeps working (with the same checks) until the buttons are pushed successfully. The integration retries automatically as soon as the remote wakes up (picked up, or a button pressed on it) and at every Home Assistant start; you can also retry right away with the **Force sync** button.

---

## 🎨 Screens & Carousel Order (**⚙️ Configure**)

Click the **⚙️ Configure** gear icon on the **Smart Remote Rebirth** integration card in **Settings > Devices & Services**, then choose:

1. **🏠 Home Assistant screens**: the list of your Home Assistant screens with their number of buttons. Pick one to change it, or **➕ Add a screen**:
   - **Name**: the title shown on the remote (for example `Living room`, `Bedroom`);
   - **Entities**: the Home Assistant entities (`light`, `switch`, `scene`, `script`, `media_player`, etc.) shown as buttons on this screen. Drag them to change the order of the buttons;
   - **Delete this screen**: removes it from the remote.

   Only the screens you changed are pushed again to the remote. A new screen goes to the end of the carousel.
2. **↕️ Screen order**: drag the `🏠` (Home Assistant) and `📟` (other devices of the remote) chips to change the carousel order. Click `✕` on a `📟` chip to permanently delete that device; a Home Assistant screen is deleted from its own form instead.
3. **✏️ Rename or hide a screen**: pick a `📟` screen of the remote, then change its name or hide it from the carousel. Wake the remote (pick it up) before submitting.
4. **⚙️ Advanced settings**: polling interval and timeout. Saving them also pushes all the Home Assistant screens again.

Automations can also use these actions (**Developer Tools > Actions**):
- `smart_remote_rebirth.set_carousel_order`: reorder, rename or hide screens;
- `smart_remote_rebirth.restore_screens` (see [Backing Up & Restoring Screens](#-backing-up--restoring-screens)).

With several Smart Remotes, these actions require the `entry_id` field (the **Smart Remote** picker) to choose the target remote.

> [!NOTE]
> **Upgrading to 0.13:** your entities become a first Home Assistant screen, with the title you had set, at the place it had in the carousel. The *Pin first* option is gone: the screen order decides. The `webhook_screen_name` field of `smart_remote_rebirth.restore_screens` is removed (the names of Home Assistant screens now come from their own settings); remove it from your automations if you used it.
>
> **Version 0.12 removed the 6x12 grid editor** and the `set_custom_ui_layout` / `restore_custom_ui_layout` actions. Grids you already customized stay as they are on the remote. Remove these actions from your automations if you used them.

---

## 💾 Backing Up & Restoring Screens

1. Press the **Backup configuration** button on the device page. Home Assistant saves the carousel (order, screen names, hidden screens). Its attributes show when it was taken and how many screens it holds. Each press replaces the previous backup.
2. To put the screens back, for example after a wrong edit, call the `smart_remote_rebirth.restore_screens` action (**Developer Tools > Actions**). Screens deleted since the backup are skipped and listed in the response; screens added since stay at the end of the carousel. Home Assistant screens are found by their name, even though each one is recreated when its buttons are pushed again. Their names are not changed by a restore: they come from **⚙️ Configure > 🏠 Home Assistant screens**.

> [!NOTE]
> The backup covers what the integration can write back. It does **not** contain the devices themselves or their infrared codes, and it only applies to devices still on the remote: a device deleted and added again usually gets a new identifier, so a factory reset cannot be undone this way. The official app relinked a reset remote to its configuration through the Sevenhugs cloud, which no longer exists.

---

## 🔄 Data Updates

- Home Assistant polls the remote over your local network every **60 seconds** by default. Change it under **⚙️ Configure > ⚙️ Advanced settings > Polling interval** (15 to 300 seconds).
- The remote turns its Wi-Fi off while it sleeps. A missed poll is normal: the remote is only marked **disconnected** after **3 missed polls in a row**, and it is marked connected again on the next successful poll.
- Picking up the remote or pressing one of its Home Assistant buttons wakes it. The integration polls it right away, and pushes the buttons again if an earlier push failed while it was asleep.
- When Home Assistant has finished starting, a Home Assistant screen is pushed to the remote only if its buttons changed since its last successful push or if it is missing from the remote. Screen names and the carousel order are applied without pushing the buttons again. To push all the screens anyway, open **⚙️ Configure > ⚙️ Advanced settings** and submit the form, or press the **Force sync** button.
- Button presses do not wait for polling: the remote calls Home Assistant directly through the webhook.

---

## 💡 Automation Examples

**React to a button of the remote.** Every press fires the `smart_remote_button_pressed` event, with `entity_id`, `domain` and `action` in its data:

```yaml
automation:
  - alias: "Smart Remote: movie mode"
    triggers:
      - trigger: event
        event_type: smart_remote_button_pressed
        event_data:
          entity_id: scene.movie
    actions:
      - action: light.turn_off
        target:
          entity_id: light.living_room
```

**Show the TV screen first in the evening:**

```yaml
automation:
  - alias: "Smart Remote: TV first in the evening"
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

## ⚠️ Known Limitations

- **Sleeping remote:** while the remote sleeps, Home Assistant cannot reach it. Carousel changes, screen edits and the configuration backup fail until it wakes up (pick it up and try again).
- **Pushing a screen recreates it:** the firmware cannot change the buttons of an existing screen, so a Home Assistant screen whose buttons changed is recreated (same name and place in the carousel, new identifier on the remote).
- **Frozen firmware:** the remote runs firmware `0.76.4`, which will never be updated. Features that depended on the Sevenhugs cloud (infrared code database, Point Mode, weather) are gone and are not recreated.
- **No battery sensor:** this firmware does not report the battery level or the charging state over its local API.
- **Renaming a screen renames its device** on the remote, because the firmware takes a screen's name from its device.
- **Fixed encryption nonce:** a weakness of the firmware against an attacker on your local network, see [`docs/PROTOCOL_AND_API.md` § 2.5](docs/PROTOCOL_AND_API.md).

---

## 🩺 Troubleshooting

- **The remote is not discovered:** check that it is on the same network as Home Assistant, then enter its IP address manually. A DHCP reservation on your router avoids address changes; if the address changes anyway, discovery updates it, or use **⋮ > Reconfigure** on the integration.
- **"The remote is busy resetting its security session" or "took too long" while pairing:** wait a minute and retry. If it keeps happening, restart the remote.
- **The PIN is rejected:** the remote cancels the session when its screen turns off. Close the dialog and start the pairing again to get a new PIN.
- **The remote shows as disconnected:** it is probably asleep; pick it up. To test the connection on demand, enable the **Ping** button (disabled by default) on the device page.
- **Buttons of the remote do nothing:**
  - check that the entity is exposed in **⚙️ Configure**, since entities that are not exposed are refused;
  - the remote calls the **Local network** URL set in **Settings > System > Network**: it must be an address the remote can reach on your Wi-Fi;
  - after changing it, press **Force sync** (or save **⚙️ Configure > ⚙️ Advanced settings**): the buttons are pushed again with the new URL.
- **Home Assistant asks to authenticate again:** the remote was reset or forgot Home Assistant. Follow the notification to pair it again; options and the webhook are kept.
- **Reporting a bug:** enable debug logs, then download the diagnostics from the device page (no keys or secrets are included) and attach both to the issue.

  ```yaml
  logger:
    logs:
      custom_components.smart_remote_rebirth: debug
  ```

---

## 🗑️ Removing the Integration

1. *(Optional)* Open **⚙️ Configure > 🏠 Home Assistant screens** and delete each screen to remove it from the remote. Otherwise they stay in the carousel, but their buttons stop working once the integration is removed.
2. In **Settings > Devices & Services**, open the **Smart Remote Rebirth** card, click the **⋮** menu of the remote and select **Delete**. The webhook, the entities and the saved configuration backup are deleted with it.
3. To uninstall the files as well: in **HACS**, open **Smart Remote Rebirth**, click **⋮ > Remove**, then restart Home Assistant. With a manual installation, delete the `custom_components/smart_remote_rebirth` folder and restart.

The remote keeps its other screens; you can add it again later through the normal pairing procedure.

---

## 🧪 Running the Tests

The test suite runs the integration inside a real Home Assistant against a virtual Smart Remote that speaks the real protocol, so no hardware is needed (Python 3.14 required):
```bash
python3.14 -m venv .venv
.venv/bin/pip install -r requirements_test.txt
.venv/bin/python -m pytest
```
See [`docs/TEST_INFRA.md`](docs/TEST_INFRA.md) for details.

---

## 🛠️ Reference Documentation & CLI Tools (`docs/` & `tools/`)

For developers and enthusiasts wishing to understand the architecture or interact directly with the remote's raw API outside Home Assistant:

- [**`docs/PRD.md`**](docs/PRD.md): **Product Requirements Document (Single Source of Truth)** — product vision, scope, 4-pillar repository structure, interface contracts (`smart_remote_*`), and roadmap (v0.5 $\rightarrow$ v1.0).
- [**`docs/PROTOCOL_AND_API.md`**](docs/PROTOCOL_AND_API.md): Full documented protocol specification (SRP-6a 3072-bit, Ed25519, X25519, ChaCha20-Poly1305, `/api/*` endpoints, `/rom/webapp/resources/setup.lua` assistants, and the native screens study and `emulated_hue` trial).
- [**`docs/TEST_INFRA.md`**](docs/TEST_INFRA.md): Test suite (pytest against a real Home Assistant and a virtual Smart Remote).
- [**`tools/pair_and_verify.py`**](tools/pair_and_verify.py): Standalone CLI script for initial pairing and cryptographic handshake.
- [**`tools/pair_verify.py`**](tools/pair_verify.py): Quick encrypted session check and state dumps extractor.
- [**`tools/sevenhugs_bridge.py`**](tools/sevenhugs_bridge.py): Local Web gateway and configuration studio.
- [**`tools/diagnose_factory_reset.py`**](tools/diagnose_factory_reset.py): Diagnostic toolkit & pure-Python local MQTT 3.1.1 sniffer for older firmware (`X-Version: 21`) and factory-reset remotes.

---

## 🤝 Contributing & Bug Reports

Contributions are warmly welcomed! Feel free to:
1. Open an **Issue** to report unexpected behavior, disconnects, or suggest an improvement.
2. Submit a **Pull Request** to expand entity support or enhance the documentation.

---

## 📄 License

This project is licensed under the **MIT License**. See the [LICENSE](LICENSE) file for details.
