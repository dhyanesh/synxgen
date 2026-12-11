#!/usr/bin/env python3
"""
Synxgen <-> Home Assistant MQTT Discovery Bridge
Enables seamless auto-discovery and bi-directional local control of lights, switches,
5-step ceiling fan regulators, and IR blasters in Home Assistant.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import socket
import sys
import threading
import time
from typing import Any
import urllib.error
import urllib.request

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from custom_components.synxgen.const import classify_switch, is_ir_blaster
from custom_components.synxgen.ir import MaskToggleTracker, parse_ir_command

try:
    import paho.mqtt.client as mqtt
except ImportError:  # pragma: no cover
    mqtt = None  # type: ignore[assignment]

# Logging configuration
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("synxgen_bridge")

DEVICES_FILE = os.path.join(SCRIPT_DIR, "synxgen_devices.json")
USER_AGENT = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36"

# Default MQTT broker (Home Assistant OS hostname/IP)
MQTT_HOST = os.environ.get("MQTT_HOST", "homeassistant.local")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "1883"))
MQTT_USER = os.environ.get("MQTT_USER", "")
MQTT_PASS = os.environ.get("MQTT_PASSWORD", "")

POLL_INTERVAL = int(os.environ.get("POLL_INTERVAL", "5"))


def get_meta(apikey: str, secret: str) -> tuple[str, str]:
    meta1 = str(int(time.time() * 1000))[2:11]
    sig_payload = f"{meta1},{apikey}"
    meta = hmac.new(secret.encode(), sig_payload.encode(), hashlib.sha256).hexdigest()
    return meta, meta1


def read_arp_table() -> dict[str, str]:
    """Read /proc/net/arp to map clean MACs to local LAN IPs."""
    mac_to_ip: dict[str, str] = {}
    if os.path.exists("/proc/net/arp"):
        try:
            with open("/proc/net/arp", "r", encoding="utf-8") as fp:
                for line in fp.readlines()[1:]:
                    parts = line.split()
                    if len(parts) >= 4:
                        ip_addr = parts[0]
                        mac = parts[3].lower().replace(":", "")
                        if mac != "000000000000":
                            mac_to_ip[mac] = ip_addr
        except OSError:
            pass
    return mac_to_ip


def _parse_http_body(text: str, *, default_ok: bool = False) -> dict[str, Any]:
    stripped = text.strip()
    if stripped:
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict):
                return parsed
            return {"status": "ok", "data": parsed, "raw": text}
        except json.JSONDecodeError:
            pass
    if default_ok:
        return {"status": "ok", "raw": text}
    return {"raw": text}


class SynxgenBridge:
    def __init__(
        self,
        devices_file: str,
        mqtt_host: str,
        mqtt_port: int,
        mqtt_user: str = "",
        mqtt_pass: str = "",
    ) -> None:
        self.devices_file = devices_file
        self.mqtt_host = mqtt_host
        self.mqtt_port = mqtt_port
        self.mqtt_user = mqtt_user
        self.mqtt_pass = mqtt_pass
        self.devices: list[dict[str, Any]] = []
        self.device_map: dict[str, dict[str, Any]] = {}
        self.client: Any = None
        self.running = False
        self.state_cache: dict[tuple[str, Any], Any] = {}
        self._resolved_ips: dict[str, str] = {}
        self.mask_tracker = MaskToggleTracker()

    def load_devices(self) -> bool:
        if not os.path.exists(self.devices_file):
            logger.error(f"Devices file not found: {self.devices_file}")
            return False
        with open(self.devices_file, "r", encoding="utf-8") as f:
            self.devices = json.load(f)
        for d in self.devices:
            self.device_map[d["kd_id"]] = d
        logger.info(f"Loaded {len(self.devices)} devices from {self.devices_file}")
        return True

    def resolve_host(self, dev: dict[str, Any]) -> str | None:
        """Resolve device IP via cache, local_ip, /proc/net/arp, or mDNS."""
        kd_id = dev.get("kd_id", "")
        if kd_id in self._resolved_ips:
            return self._resolved_ips[kd_id]

        local_ip = dev.get("local_ip")
        if local_ip and local_ip != "Unknown":
            self._resolved_ips[kd_id] = local_ip
            return local_ip

        clean_mac = (dev.get("mac") or kd_id).lower().replace(":", "")
        arp_map = read_arp_table()
        if clean_mac and clean_mac in arp_map:
            self._resolved_ips[kd_id] = arp_map[clean_mac]
            return arp_map[clean_mac]

        mdns_name = dev.get("wifi_local_name")
        if mdns_name:
            for candidate in (
                [mdns_name]
                if mdns_name.endswith(".local")
                else [mdns_name, f"{mdns_name}.local"]
            ):
                try:
                    resolved = socket.gethostbyname(candidate)
                    if resolved:
                        self._resolved_ips[kd_id] = resolved
                        return resolved
                except OSError:
                    continue

        return None

    def _evict_host(self, dev: dict[str, Any]) -> None:
        kd_id = dev.get("kd_id", "")
        if kd_id:
            self._resolved_ips.pop(kd_id, None)

    def query_device_status(self, dev: dict[str, Any]) -> dict[str, Any] | None:
        ip = self.resolve_host(dev)
        if not ip:
            return None
        apikey = dev.get("apikey")
        secret = dev.get("apiSecret")
        if not apikey or not secret:
            return None
        meta, meta1 = get_meta(apikey, secret)
        url = f"http://{ip}/api/switch?apikey={apikey}&meta={meta}&meta1={meta1}"
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=2.5) as resp:
                if resp.status == 200:
                    return _parse_http_body(
                        resp.read().decode("utf-8", errors="replace")
                    )
        except Exception as e:
            self._evict_host(dev)
            logger.debug(f"Status query error for {dev['name']} ({ip}): {e}")
        return None

    def set_switch_state(
        self, dev: dict[str, Any], switch_no: int, state: bool
    ) -> dict[str, Any] | None:
        ip = self.resolve_host(dev)
        if not ip:
            return None
        apikey = dev.get("apikey")
        secret = dev.get("apiSecret")
        if not apikey or not secret:
            return None
        meta, meta1 = get_meta(apikey, secret)
        url = f"http://{ip}/api/switch?apikey={apikey}&meta={meta}&meta1={meta1}"
        val = 1 if state else 0
        body = f"key={switch_no}&value={val}".encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "User-Agent": USER_AGENT,
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=3) as resp:
                if resp.status == 200:
                    return _parse_http_body(
                        resp.read().decode("utf-8", errors="replace"),
                        default_ok=True,
                    )
        except Exception as e:
            self._evict_host(dev)
            logger.error(f"Failed to set state for {dev['name']} sw#{switch_no}: {e}")
        return None

    def set_dimmer(
        self, dev: dict[str, Any], switch_no: int, percentage: int
    ) -> dict[str, Any] | None:
        """Set 5-step fan speed regulator percentage via local HTTP POST /api/switch."""
        if percentage <= 0:
            return self.set_switch_state(dev, switch_no, False)
        ip = self.resolve_host(dev)
        if not ip:
            return None
        apikey = dev.get("apikey")
        secret = dev.get("apiSecret")
        if not apikey or not secret:
            return None
        dimm_val = 99 if percentage >= 100 else max(1, min(99, int(percentage)))
        meta, meta1 = get_meta(apikey, secret)
        url = f"http://{ip}/api/switch?apikey={apikey}&meta={meta}&meta1={meta1}"
        body = f"key={switch_no}&value={dimm_val}&is_dimmer=true".encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "User-Agent": USER_AGENT,
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=3) as resp:
                if resp.status == 200:
                    return _parse_http_body(
                        resp.read().decode("utf-8", errors="replace"),
                        default_ok=True,
                    )
        except Exception as e:
            self._evict_host(dev)
            logger.error(f"Failed to set dimmer for {dev['name']} sw#{switch_no}: {e}")
        return None

    def send_ir_command(
        self, dev: dict[str, Any], command_str: str
    ) -> dict[str, Any] | None:
        """Encode and transmit an IR command via HTTP POST /custom/ir."""
        ip = self.resolve_host(dev)
        if not ip:
            return None
        apikey = dev.get("apikey")
        secret = dev.get("apiSecret")
        if not apikey or not secret:
            return None
        ir_body = parse_ir_command(
            command_str,
            paired_remotes=dev.get("ir_remotes", []),
            mask_tracker=self.mask_tracker,
        )
        meta, meta1 = get_meta(apikey, secret)
        url = f"http://{ip}/custom/ir?apikey={apikey}&meta={meta}&meta1={meta1}"
        req = urllib.request.Request(
            url,
            data=ir_body.encode("utf-8"),
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "User-Agent": USER_AGENT,
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=4) as resp:
                if resp.status == 200:
                    return _parse_http_body(
                        resp.read().decode("utf-8", errors="replace"),
                        default_ok=True,
                    )
        except Exception as e:
            self._evict_host(dev)
            logger.error(f"Failed to send IR on {dev['name']} ({ip}): {e}")
        return None

    def publish_discovery(self) -> None:
        logger.info("Publishing Home Assistant MQTT Discovery payloads...")
        for dev in self.devices:
            kd_id = dev["kd_id"]
            room = dev.get("room", "Home")
            dev_name = dev.get("name", "Switchboard")
            model = dev.get("device_type", "Smart Switch")
            avail_topic = f"synxgen/{kd_id}/availability"

            device_info = {
                "identifiers": [f"synxgen_{kd_id}"],
                "name": f"{dev_name} ({room})",
                "model": model,
                "manufacturer": "Synxgen / KIOT",
                "suggested_area": room,
            }

            for sw in dev.get("switches", []):
                sw_no = sw["switch_no"]
                sw_name = sw["name"].strip()
                sw_type = sw.get("type", "toggle")
                unique_id = f"synxgen_{kd_id}_{sw_no}"

                cmd_topic = f"synxgen/{kd_id}/{sw_no}/set"
                state_topic = f"synxgen/{kd_id}/{sw_no}/state"

                sw_kind = classify_switch(dev, sw)
                if sw_kind == "fan":
                    component = "fan"
                    disc_topic = f"homeassistant/fan/{unique_id}/config"
                    pct_cmd_topic = f"synxgen/{kd_id}/{sw_no}/percentage/set"
                    pct_state_topic = f"synxgen/{kd_id}/{sw_no}/percentage/state"
                    payload: dict[str, Any] = {
                        "name": sw_name,
                        "unique_id": unique_id,
                        "command_topic": cmd_topic,
                        "state_topic": state_topic,
                        "percentage_command_topic": pct_cmd_topic,
                        "percentage_state_topic": pct_state_topic,
                        "speed_range_min": 1,
                        "speed_range_max": 5,
                        "availability_topic": avail_topic,
                        "payload_on": "ON",
                        "payload_off": "OFF",
                        "payload_available": "online",
                        "payload_not_available": "offline",
                        "device": device_info,
                    }
                elif sw_kind == "light":
                    component = "light"
                    disc_topic = f"homeassistant/light/{unique_id}/config"
                    payload = {
                        "name": sw_name,
                        "unique_id": unique_id,
                        "command_topic": cmd_topic,
                        "state_topic": state_topic,
                        "availability_topic": avail_topic,
                        "payload_on": "ON",
                        "payload_off": "OFF",
                        "payload_available": "online",
                        "payload_not_available": "offline",
                        "device": device_info,
                    }
                else:
                    component = "switch"
                    disc_topic = f"homeassistant/switch/{unique_id}/config"
                    payload = {
                        "name": sw_name,
                        "unique_id": unique_id,
                        "command_topic": cmd_topic,
                        "state_topic": state_topic,
                        "availability_topic": avail_topic,
                        "payload_on": "ON",
                        "payload_off": "OFF",
                        "payload_available": "online",
                        "payload_not_available": "offline",
                        "device": device_info,
                    }

                self.client.publish(disc_topic, json.dumps(payload), retain=True)
                logger.info(
                    f"  + Registered {component.upper()}: '{sw_name}' [{room}] -> {disc_topic}"
                )

            if is_ir_blaster(dev):
                ir_uid = f"synxgen_{kd_id}_ir"
                ir_cmd_topic = f"synxgen/{kd_id}/ir/set"
                ir_state_topic = f"synxgen/{kd_id}/ir/state"
                ir_disc_topic = f"homeassistant/text/{ir_uid}/config"
                ir_payload = {
                    "name": "IR Command",
                    "unique_id": ir_uid,
                    "command_topic": ir_cmd_topic,
                    "state_topic": ir_state_topic,
                    "availability_topic": avail_topic,
                    "payload_available": "online",
                    "payload_not_available": "offline",
                    "icon": "mdi:remote",
                    "device": device_info,
                }
                self.client.publish(ir_disc_topic, json.dumps(ir_payload), retain=True)
                logger.info(
                    f"  + Registered IR_BLASTER: '{dev_name}' [{room}] -> {ir_cmd_topic}"
                )

            # Publish initial availability only if known host, else poll_devices updates it
            initial_avail = "online" if self.resolve_host(dev) else "offline"
            self.client.publish(avail_topic, initial_avail, retain=True)

    def on_connect(self, client: Any, userdata: Any, flags: Any, rc: Any, properties: Any = None) -> None:
        if rc == 0:
            logger.info(
                f"Successfully connected to MQTT broker at {self.mqtt_host}:{self.mqtt_port}"
            )
            self.publish_discovery()
            client.subscribe("synxgen/+/+/set")
            client.subscribe("synxgen/+/+/percentage/set")
            client.subscribe("synxgen/+/ir/set")
            logger.info(
                "Subscribed to command topics: 'synxgen/+/+/set', 'synxgen/+/+/percentage/set', 'synxgen/+/ir/set'"
            )
        else:
            logger.error(f"MQTT connection failed with code {rc}")

    def on_message(self, client: Any, userdata: Any, msg: Any) -> None:
        try:
            topic = msg.topic
            raw_payload = msg.payload.decode("utf-8").strip()
            logger.info(f"Received MQTT command: {topic} -> {raw_payload}")

            parts = topic.split("/")
            if len(parts) < 4 or parts[0] != "synxgen":
                return

            kd_id = parts[1]
            dev = self.device_map.get(kd_id)
            if not dev:
                logger.warning(f"Device {kd_id} not found in inventory")
                return

            # IR Blaster command: synxgen/<kd_id>/ir/set
            if len(parts) == 4 and parts[2] == "ir" and parts[3] == "set":
                res = self.send_ir_command(dev, raw_payload)
                if res is not None:
                    self.client.publish(
                        f"synxgen/{kd_id}/ir/state", raw_payload, retain=True
                    )
                    self.client.publish(
                        f"synxgen/{kd_id}/availability", "online", retain=True
                    )
                    logger.info(f"Sent IR command on {dev['name']}: {raw_payload}")
                return

            # 5-step fan regulator percentage: synxgen/<kd_id>/<switch_no>/percentage/set
            if (
                len(parts) == 5
                and parts[3] == "percentage"
                and parts[4] == "set"
            ):
                switch_no = int(parts[2])
                val = int(round(float(raw_payload)))
                if val <= 0:
                    res = self.set_switch_state(dev, switch_no, False)
                    if res is not None:
                        self.client.publish(
                            f"synxgen/{kd_id}/{switch_no}/state", "OFF", retain=True
                        )
                        self.client.publish(
                            f"synxgen/{kd_id}/{switch_no}/percentage/state",
                            "0",
                            retain=True,
                        )
                        self.state_cache[(kd_id, switch_no)] = "OFF"
                        self.state_cache[(kd_id, switch_no, "step")] = 0
                    return

                # Accept 1..5 step value from HA MQTT Fan or 6..100 raw percentage
                pct = val * 20 if val <= 5 else min(100, val)
                step_val = max(1, min(5, round(pct / 20)))
                if self.state_cache.get((kd_id, switch_no)) != "ON":
                    self.set_switch_state(dev, switch_no, True)
                res = self.set_dimmer(dev, switch_no, pct)
                if res is not None:
                    self.client.publish(
                        f"synxgen/{kd_id}/{switch_no}/state", "ON", retain=True
                    )
                    self.client.publish(
                        f"synxgen/{kd_id}/{switch_no}/percentage/state",
                        str(step_val),
                        retain=True,
                    )
                    self.state_cache[(kd_id, switch_no)] = "ON"
                    self.state_cache[(kd_id, switch_no, "step")] = step_val
                    logger.info(
                        f"Updated fan speed for {dev['name']} sw#{switch_no} -> step {step_val} ({pct}%)"
                    )
                return

            # Standard switch/light/fan ON/OFF: synxgen/<kd_id>/<switch_no>/set
            if len(parts) == 4 and parts[3] == "set":
                switch_no = int(parts[2])
                new_state = raw_payload.upper() == "ON"
                res = self.set_switch_state(dev, switch_no, new_state)

                if res is not None:
                    relays = res.get("relays", [])
                    is_on = (
                        bool(relays[switch_no - 1])
                        if isinstance(relays, list) and len(relays) >= switch_no
                        else new_state
                    )
                    state_str = "ON" if is_on else "OFF"
                    state_topic = f"synxgen/{kd_id}/{switch_no}/state"
                    self.client.publish(state_topic, state_str, retain=True)
                    self.state_cache[(kd_id, switch_no)] = state_str
                    logger.info(
                        f"Updated state for {dev['name']} sw#{switch_no} -> {state_str}"
                    )
        except Exception as e:
            logger.error(f"Error handling message: {e}")

    def poll_devices(self) -> None:
        while self.running:
            for dev in self.devices:
                kd_id = dev["kd_id"]
                res = self.query_device_status(dev)
                avail_topic = f"synxgen/{kd_id}/availability"

                if res is not None:
                    self.client.publish(avail_topic, "online", retain=True)
                    relays = res.get("relays", [])
                    raw_dimmer = res.get("dimmer", 0)
                    try:
                        dimmer_int = int(raw_dimmer)
                    except (ValueError, TypeError):
                        dimmer_int = 0
                    if dimmer_int >= 99:
                        dimmer_int = 100

                    if isinstance(relays, list):
                        for sw in dev.get("switches", []):
                            sw_no = sw["switch_no"]
                            if len(relays) >= sw_no:
                                is_on = bool(relays[sw_no - 1])
                                state_str = "ON" if is_on else "OFF"
                                cache_key = (kd_id, sw_no)
                                if self.state_cache.get(cache_key) != state_str:
                                    state_topic = f"synxgen/{kd_id}/{sw_no}/state"
                                    self.client.publish(
                                        state_topic, state_str, retain=True
                                    )
                                    self.state_cache[cache_key] = state_str

                                sw_type = sw.get("type", "toggle")
                                sw_name = (sw.get("name") or "").lower()
                                if sw_type == "regulator" or "fan" in sw_name:
                                    step_val = (
                                        0
                                        if not is_on
                                        else (
                                            max(1, min(5, round(dimmer_int / 20)))
                                            if dimmer_int > 0
                                            else 5
                                        )
                                    )
                                    step_key = (kd_id, sw_no, "step")
                                    if self.state_cache.get(step_key) != step_val:
                                        pct_topic = f"synxgen/{kd_id}/{sw_no}/percentage/state"
                                        self.client.publish(
                                            pct_topic, str(step_val), retain=True
                                        )
                                        self.state_cache[step_key] = step_val
                else:
                    self.client.publish(avail_topic, "offline", retain=True)

            time.sleep(POLL_INTERVAL)

    def start(self) -> bool:
        if not self.load_devices():
            return False
        if mqtt is None:
            logger.error("paho-mqtt is not installed.")
            return False

        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2, client_id="synxgen_bridge"
        )
        if self.mqtt_user and self.mqtt_pass:
            self.client.username_pw_set(self.mqtt_user, self.mqtt_pass)

        self.client.on_connect = self.on_connect
        self.client.on_message = self.on_message

        logger.info(
            f"Connecting to MQTT broker at {self.mqtt_host}:{self.mqtt_port}..."
        )
        try:
            self.client.connect(self.mqtt_host, self.mqtt_port, 60)
        except Exception as e:
            logger.error(f"Cannot connect to MQTT broker: {e}")
            logger.info(
                "Make sure the Mosquitto broker add-on is installed and running in Home Assistant."
            )
            return False

        self.running = True
        self.client.loop_start()

        poll_thread = threading.Thread(target=self.poll_devices, daemon=True)
        poll_thread.start()
        logger.info(
            f"Synxgen Bridge is RUNNING (polling interval: {POLL_INTERVAL}s)."
        )
        return True

    def stop(self) -> None:
        self.running = False
        if self.client:
            self.client.loop_stop()
            self.client.disconnect()
        logger.info("Synxgen Bridge stopped.")


if __name__ == "__main__":
    host = sys.argv[1] if len(sys.argv) > 1 else MQTT_HOST
    port = int(sys.argv[2]) if len(sys.argv) > 2 else MQTT_PORT
    user = sys.argv[3] if len(sys.argv) > 3 else MQTT_USER
    passwd = sys.argv[4] if len(sys.argv) > 4 else MQTT_PASS

    bridge = SynxgenBridge(DEVICES_FILE, host, port, user, passwd)
    if bridge.start():
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            bridge.stop()
