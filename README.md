# Sevenhugs Smart Remote Rebirth (`SR1A`)

**🇬🇧 English** | [🇫🇷 Français](README.fr.md)

---

[![hacs_badge](https://img.shields.io/badge/HACS-Custom%20Repository-orange.svg)](https://hacs.xyz/)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2024.1%2B%20%7C%202026.11%2B-blue.svg)](https://www.home-assistant.io/)
[![Version](https://img.shields.io/github/v/release/Ldo-fr/smart-remote-rebirth?include_prereleases&color=yellow&label=version)](https://github.com/Ldo-fr/smart-remote-rebirth/releases)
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
| **Entity Management & Cleanup (Options Flow)** | ✅ Operational | Graphical UI in Home Assistant to select exposed entities and permanently delete legacy carousel devices/groups. |
| **Carousel Ordering & Screen Renaming** | ✅ Operational | Reorder screens in the remote carousel, rename or hide screens, and pin the Home Assistant screen first via UI or `smart_remote_rebirth.set_carousel_order`. |
| **6x12 Custom UI Touchscreen Grid Builder** | ✅ Operational | 1-click per-device graphical editor in **⚙️ Configure** (and `set_custom_ui_layout` / `restore_custom_ui_layout` services) to customize the `6x12` grid (`volume_channel`, `navigation`, `numpad`, `2x2` buttons, long-press, multi-page auto-pagination). |
| **Lua Assistant Injector** | ✅ Operational | Automated webhook button provisioning pushed directly to the remote's embedded HTTP server. |
| **Maintenance Buttons & HA Diagnostics** | ✅ Operational | Dedicated buttons (`force_sync`, `ping`, `backup_config`) and anonymized Home Assistant diagnostics download (`diagnostics.py`). |
| **Native Rich UI Injection (`sevenhugs.ui.light` / `sevenhugs.ui.media`)** | 💡 Planned Later | Exploratory research track to leverage the firmware's built-in UI templates (dimmer sliders, color wheels, dedicated media controls). |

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
4. **All set!** Your remote appears as a device in Home Assistant with its connectivity status sensor (`connectivity`) and its 3 diagnostic action buttons (`force_sync`, `ping`, `backup_config`).

> [!TIP]
> Once paired, cryptographic session keys are securely stored in Home Assistant. You will **never need to re-enter a PIN code**, even after restarting Home Assistant or rebooting the remote control.

> [!IMPORTANT]
> **Webhook security.** The remote's buttons call Home Assistant through a webhook URL containing a random secret, and only the entities you expose in **⚙️ Configure** can be controlled through it. With no exposed entity, every call is rejected.
>
> **Upgrading from 0.9.x or earlier:** on the first start after the update, the integration generates this secret URL and pushes the buttons again to the remote. If the remote is asleep at that moment, the old URL keeps working (with the same checks) until the buttons are pushed successfully. The integration retries automatically as soon as the remote wakes up (picked up, or a button pressed on it) and at every Home Assistant start; you can also retry right away with the **Force sync** button.

---

## 🎨 Customizing Screens & Carousel Order (**⚙️ Configure**)

Click the **⚙️ Configure** gear icon on the **Smart Remote Rebirth** integration card in **Settings > Devices & Services** to open the 1-click action menu:

1. **🏠 Carousel & Home Assistant Entities**:
   - Add or remove Home Assistant entities (`light`, `switch`, `scene`, `script`, `media_player`, etc.) exposed on the remote.
   - Reorder the `📟` device chips to change the carousel order on the remote, or click `✕` on a device chip to permanently delete it.
   - Under **Advanced settings**, customize the Home Assistant screen title (default: `"Home Assistant"`) and choose whether to pin it in 1st position of the carousel.
2. **🎨 Customize: `<Device Name>` (1-click per device)**:
   - Each device on the remote appears directly in the menu as a clickable button.
   - Clicking a device immediately opens its **`6x12` Touchscreen Grid Editor**:
     - Rename or hide the screen in the carousel.
     - Choose the top header button (e.g. `power`), the main central block (`volume_channel`, `navigation`, `arrows_trackpad`, `numpad`, `abcd`, or `none`), and any number of `2x2` buttons (automatically placed in rows of 3 with multi-page overflow).
     - Or select **Restore factory layout** to revert the screen to its original firmware layout.
   - Advanced automations can also use the **Developer Tools > Actions (Services)**:
     - `smart_remote_rebirth.set_carousel_order`
     - `smart_remote_rebirth.set_custom_ui_layout`
     - `smart_remote_rebirth.restore_custom_ui_layout`
   - With several Smart Remotes, these actions require the `entry_id` field (the **Smart Remote** picker) to choose the target remote.

---

## 🗑️ Removing the Integration

1. *(Optional)* Open **⚙️ Configure > 🏠 Carousel & Home Assistant Entities** and click `✕` on the Home Assistant screen chip to remove it from the remote. Otherwise it stays in the carousel, but its buttons stop working once the integration is removed.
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
- [**`docs/PROTOCOL_AND_API.md`**](docs/PROTOCOL_AND_API.md): Full documented protocol specification (SRP-6a 3072-bit, Ed25519, X25519, ChaCha20-Poly1305, `/api/*` endpoints, and `/rom/webapp/resources/setup.lua` assistants).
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
