# Synxgen Smart Home (Local LAN)

<!-- ha-marketplace:exclude-start -->
[![Validate with hassfest](https://github.com/dhyanesh/synxgen/actions/workflows/hassfest.yaml/badge.svg)](https://github.com/dhyanesh/synxgen/actions/workflows/hassfest.yaml)
[![Validate with HACS](https://github.com/dhyanesh/synxgen/actions/workflows/hacs.yaml/badge.svg)](https://github.com/dhyanesh/synxgen/actions/workflows/hacs.yaml)
[![Unit Tests](https://github.com/dhyanesh/synxgen/actions/workflows/tests.yaml/badge.svg)](https://github.com/dhyanesh/synxgen/actions/workflows/tests.yaml)
<!-- ha-marketplace:exclude-end -->

100% local LAN control for **Synxgen / KIOT Innovations** smart switchboards, lights, ceiling fan regulators, and **IR Blasters** (`KIOT_FIRMWARE 4.x`) with **zero runtime cloud dependency**.

<!-- ha-marketplace:exclude-start -->
## Installation

### Home Assistant Marketplace (Recommended)

[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=dhyanesh&repository=synxgen&category=integration)

1. Click the badge above (or search for **Synxgen Smart Home (Local LAN)** in the Home Assistant Marketplace / HACS).
2. Download and install the integration.
3. Restart Home Assistant.

### Manual Installation

Copy `custom_components/synxgen` into your Home Assistant `/config/custom_components/synxgen` directory, restart Home Assistant, and add **Synxgen Smart Home (Local LAN)** under **Settings → Devices & Services → Add Integration** (or add `synxgen:` to `configuration.yaml` for automatic import when using a local `devices.json`).

### Automated HAOS VM Installer (`install_haos.py`)

If you run Home Assistant OS in a libvirt/QEMU VM named `HAOS`:

```bash
# Deploy custom_components/synxgen, ensure `synxgen:` in configuration.yaml, restart HA Core, and verify
python3 install_haos.py

# Run non-secret verification checks only (config entries, areas, devices, entities, LAN HTTP, and HA logs)
python3 install_haos.py --verify-only
```

---
<!-- ha-marketplace:exclude-end -->

## Features

- **100% Local Polling & Control** over LAN HTTP port 80 using rolling HMAC-SHA256 request signing — zero runtime cloud dependency.
- **Auto-creates Rooms/Areas** in Home Assistant and assigns every switchboard and IR blaster to its room.
- **Supports Lights, Switches, 5-Step Fan Regulators, IR Blasters, IR Remotes, and IR Air Conditioners** (`light`, `switch`, `fan`, `remote`, `climate`). Switches whose name contains `unused` are registered disabled by default.
- **Standalone & Paired IR Blaster Support**: Every `IR_BLASTER` device is registered as a `RemoteEntity` (supporting protocol codes, raw timing pulses, AC state commands, JSON payloads, and paired remote buttons). Paired non-AC IR remotes become `RemoteEntity` devices (with prioritized `available_buttons` and automatic double `POWER OFF` confirmation for projectors) and paired Air Conditioners become full `ClimateEntity` thermostats (`via_device_id` linked to the parent blaster).
- **Guided UI Setup with One-Time Cloud Sync**: Onboard directly from the Home Assistant UI via a one-time Synxgen Cloud key and IR codeset sync (or offline using a local `devices.json` file).
- **Self-Healing Automatic IP Discovery**: Resolves device IPs via local configuration, `/proc/net/arp`, and mDNS (`<wifi_local_name>.local`), automatically re-resolving if DHCP reassigns an address.

<!-- ha-marketplace:exclude-start -->
### Additional Companion Tools (GitHub Repository)

- **Command-Line Controller (`synxgen_ctl.py`)**: Query status, toggle switches ON/OFF, adjust fan regulator speed (`0-100%`), or transmit local IR commands directly from your terminal.
- **One-Time Key & Codeset Extractor (`synxgen_sync.py`)**: Extracts `apikey`/`apiSecret` keys, cloud-known LAN IPs (`/userdevices/get_ips`), standalone IR blasters, and paired IR remotes + AC/appliance codesets into `synxgen_devices.json` and `custom_components/synxgen/devices.json`.
- **Optional Standalone MQTT Discovery Bridge (`synxgen_bridge.py`)**: Publishes Home Assistant MQTT Discovery payloads (including 5-step fan percentage topics and `synxgen/<kd_id>/ir/set` IR blaster command topics) when running outside Home Assistant OS.
- **Automated HAOS VM Installer (`install_haos.py`)**: Packages `custom_components/synxgen` (excluding Python bytecode), uploads it to an HAOS VM over `virsh console HAOS --force` (with temporary local HTTP fast path and paced serial base64 fallback), ensures `synxgen:` is in `configuration.yaml`, restarts Home Assistant Core, and runs non-secret deployment verification.
<!-- ha-marketplace:exclude-end -->

---

## Setup in Home Assistant

1. Open **Settings → Devices & Services → Add Integration** and search for **Synxgen Smart Home (Local LAN)**.
2. Choose **Sync keys from Synxgen Cloud (`api.kiot.io`)** (selected by default on fresh Marketplace installations) and optionally adjust the **Local Polling Interval** (default: 5 seconds).
3. Enter your Synxgen mobile app credentials (phone number/email and password) for a **one-time** key and IR codeset sync.
4. Once setup completes, all device keys and IR codesets are stored in Home Assistant and all ongoing state polling and control happen **100% locally over your LAN** — your credentials are never saved and no cloud requests are made during normal operation.
5. You can update the polling interval anytime under **Settings → Devices & Services → Synxgen Smart Home (Local LAN) → Configure**.

> **Offline Local File Option:** If you have placed a pre-extracted `devices.json` inside `custom_components/synxgen/`, the setup flow automatically detects it and defaults to **Use bundled local LAN keys (100% Offline, Instant)**.

---

## Home Assistant `remote.send_command` Formats

On any `SynxgenBlasterRemote` entity (e.g., `remote.ir_blaster_hall`), `remote.send_command` accepts:

- **Protocol strings**: `"NEC:0x20DF10EF"`, `"NEC:0x20DF10EF:32"`, `"SAMSUNG:0xE0E040BF:32:1"`
- **Raw pulse timings**: `"raw:38:9000,4500,560,560,..."` or `"raw:9000,4500,560,..."` (defaults to 38 kHz)
- **AC state commands**: `"AC:COOLIX:ON:24:COOL:AUTO"` or `"AC:COOLIX:OFF"`
- **JSON strings**: `'{"proto":"NEC","code":"0x20DF10EF","length":32}'` or `'{"raw":"9000,4500,560,560","freq":38}'`
- **Paired remote buttons**: `"POWER"` (with `device: "Living Room TV"`), `"Living Room TV:VOL UP"`, or directly on the paired `SynxgenApplianceRemote` entity.

<!-- ha-marketplace:exclude-start -->

---

## Local Protocol Specification

Synxgen / KIOT smart switchboards and IR blasters expose a local HTTP server on port `80`:

1. **Rolling Timestamp (`meta1`)**:
   ```python
   meta1 = str(int(time.time() * 1000))[2:11]  # 9-digit millisecond substring
   ```
2. **HMAC-SHA256 Signature (`meta`)**:
   ```python
   meta = hmac.new(apiSecret.encode(), f"{meta1},{apikey}".encode(), hashlib.sha256).hexdigest()
   ```
3. **Required Header**:
   - Requests must include a browser/mobile `User-Agent` (e.g. `Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36`).
4. **Endpoints**:
   - **Query Status / Availability (`GET`)**:
     `GET http://<device_ip>/api/switch?apikey=<apikey>&meta=<meta>&meta1=<meta1>`
     Switchboards return JSON `{"relays": [1, 0, 0], "dimmer": "75"}`; `IR_BLASTER` devices also respond HTTP `200` (empty JSON `{}` or status text).
   - **Toggle Relay (`POST`)**:
     `POST http://<device_ip>/api/switch?apikey=<apikey>&meta=<meta>&meta1=<meta1>`
     `Content-Type: application/x-www-form-urlencoded`
     Body: `key=<switch_no>&value=<1|0>`
   - **Set Fan Regulator / Dimmer (`POST`)**:
     Body: `key=<switch_no>&value=<1..99>&is_dimmer=true`
   - **Transmit Local IR (`POST`)**:
     `POST http://<device_ip>/custom/ir?apikey=<apikey>&meta=<meta>&meta1=<meta1>`
     `Content-Type: application/x-www-form-urlencoded`
     - **Type 1 Protocol IR**:
       `type=protocol&irdata={"codes":["0x20DF10EF"],"proto":2,"length":32,"repeat":1}`
     - **Type 2 Raw Timing IR**:
       `type=ircustom&rawlen=<total_len>&rawStr=<rpt:02d>:<total_len:04d>:<first_seq:03d>:<sec_seq:03d>:<freq:02d>:<timings>&raw=anything`
     - **Type 3 AC Protocol IR**:
       `type=protocol&irdata={"proto":101,"t":24,"f":"AUTO","p":"ON","m":"COOL","pAc":1,"codes":["x"]}`

---

## Standalone CLI, Key Extractor & MQTT Bridge

### 1. Extract Device Keys & IR Remotes (One-Time)

```bash
python3 synxgen_sync.py
```

This creates a local `synxgen_devices.json` (and `custom_components/synxgen/devices.json`) with `chmod 600` permissions. Both files are excluded by `.gitignore` so your keys and local device inventory are never committed. See [`devices.example.json`](devices.example.json) for the schema.

### 2. CLI Usage (`synxgen_ctl.py`)

```bash
# List all discovered rooms, switchboards, switches, IR blasters, and paired remotes
./synxgen_ctl.py list

# Check status of a switch, fan, or IR blaster
./synxgen_ctl.py status "<switch_or_ir_blaster>"

# Turn ON / OFF
./synxgen_ctl.py on "<switch_name>"
./synxgen_ctl.py off "<switch_name>"

# Set ceiling fan speed (0-100%)
./synxgen_ctl.py speed "<fan_name>" 60

# Transmit local IR command via an IR blaster or paired remote
./synxgen_ctl.py ir "IR blaster" "NEC:0x20DF10EF:32"
./synxgen_ctl.py ir "IR blaster" "AC:COOLIX:ON:24:COOL:AUTO"
./synxgen_ctl.py ir "Living Room TV" "VOL UP"
```

### 3. Optional Standalone MQTT Discovery Bridge (`synxgen_bridge.py`)

```bash
python3 synxgen_bridge.py <mqtt_host> [port] [user] [password]
```

Optional environment variables (`MQTT_HOST`, `MQTT_PORT`, `MQTT_USER`, `MQTT_PASSWORD`) can also be used instead of positional arguments (defaults: `homeassistant.local`, port `1883`).

Publishes Home Assistant MQTT Discovery topics for switches, lights, 5-step fans, and IR blasters (`synxgen/<kd_id>/ir/set`).

---

## Running Tests

```bash
python3 -W error -m unittest discover -s tests -v
```
<!-- ha-marketplace:exclude-end -->
