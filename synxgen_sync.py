#!/usr/bin/env python3
"""
Synxgen / KIOT Smart Home Device Sync & Key Extractor
Syncs device keys, secrets, local IPs, and paired IR remotes/codesets from the cloud.
"""

from __future__ import annotations

import getpass
import hashlib
import hmac
import json
import os
import socket
import sys
import time
from typing import Any
import urllib.error
import urllib.request

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from custom_components.synxgen.ir import parse_cloud_ips

OUTPUT_FILE = os.path.join(SCRIPT_DIR, "synxgen_devices.json")
COMPONENT_DEVICES_FILE = os.path.join(
    SCRIPT_DIR, "custom_components", "synxgen", "devices.json"
)

PARTNER_ID = "5fbcb65eef712f30dafafd5f"
AUTH_URL = "https://api.kiot.io/user/authenticate_v2"
BASE_URL = "https://api.kiot.io/api/v1"
USER_AGENT = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36"


def make_meta(apikey: str, secret: str) -> tuple[str, str]:
    meta1 = str(int(time.time() * 1000))[2:11]
    sig_payload = f"{meta1},{apikey}"
    meta = hmac.new(secret.encode(), sig_payload.encode(), hashlib.sha256).hexdigest()
    return meta, meta1


def read_arp_table() -> dict[str, str]:
    """Read /proc/net/arp to map MAC addresses to local LAN IPs."""
    mac_to_ip: dict[str, str] = {}
    if os.path.exists("/proc/net/arp"):
        with open("/proc/net/arp", "r", encoding="utf-8") as fp:
            for line in fp.readlines()[1:]:
                parts = line.split()
                if len(parts) >= 4:
                    ip_addr = parts[0]
                    mac = parts[3].lower().replace(":", "")
                    if mac != "000000000000":
                        mac_to_ip[mac] = ip_addr
    return mac_to_ip


def load_existing_devices() -> dict[str, dict[str, Any]]:
    """Load existing synxgen_devices.json / devices.json entries keyed by clean MAC."""
    existing: dict[str, dict[str, Any]] = {}
    for path in (OUTPUT_FILE, COMPONENT_DEVICES_FILE):
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as fp:
                    for dev in json.load(fp):
                        mac = (
                            (dev.get("mac") or dev.get("kd_id") or "")
                            .lower()
                            .replace(":", "")
                        )
                        if mac and mac not in existing:
                            existing[mac] = dev
            except Exception:
                pass
    return existing


def load_existing_ips() -> dict[str, str]:
    """Preserve already-known MAC->IP mappings from existing synxgen_devices.json if present."""
    existing: dict[str, str] = {}
    for mac, dev in load_existing_devices().items():
        ip = dev.get("local_ip")
        if ip and ip != "Unknown":
            existing[mac] = ip
    return existing


def resolve_local_ip(
    clean_mac: str,
    wifi_local_name: str | None,
    arp_map: dict[str, str],
    existing_ips: dict[str, str],
    cloud_ips: dict[str, str] | None = None,
    kd_id: str = "",
) -> str:
    """Resolve local IP from ARP table, existing cache, cloud get_ips, or mDNS."""
    if clean_mac in arp_map:
        return arp_map[clean_mac]
    if clean_mac in existing_ips:
        return existing_ips[clean_mac]
    if cloud_ips:
        for candidate in (
            clean_mac,
            kd_id.lower(),
            (wifi_local_name or "").lower(),
            (wifi_local_name or "").lower().removesuffix(".local"),
        ):
            if candidate and candidate in cloud_ips:
                return cloud_ips[candidate]
    if wifi_local_name:
        try:
            return socket.gethostbyname(wifi_local_name)
        except OSError:
            pass
    return "Unknown"


def _fetch_json(url: str, headers: dict[str, str], timeout: float = 15.0) -> Any:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def sync_devices(username: str, password: str) -> bool:
    print("=" * 65)
    print(" Synxgen / KIOT Smart Home Cloud & Local Key Sync")
    print("=" * 65)

    arp_map = read_arp_table()
    existing_by_mac = load_existing_devices()
    existing_ips = load_existing_ips()

    print(f"[*] Authenticating with Synxgen as {username}...")
    login_payload = {
        "email": username,
        "password": password,
        "loginType": "password",
        "partner": PARTNER_ID,
    }
    req = urllib.request.Request(
        AUTH_URL,
        data=json.dumps(login_payload).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "okhttp/4.9.1"},
    )
    try:
        resp = urllib.request.urlopen(req, timeout=15)
        auth_data = json.loads(resp.read().decode())
        token = auth_data["token"]
        user_info = auth_data.get("user", {})
        print(f"[+] Login successful! Welcome {user_info.get('name', username)}.")
    except Exception as e:
        print(f"[-] Authentication failed: {e}")
        return False

    auth_headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "User-Agent": "okhttp/4.9.1",
    }

    # 1. Fetch homes
    homes = _fetch_json(f"{BASE_URL}/homes/myhomes", auth_headers)
    home = homes[0]
    home_id = home["_id"]
    home_name = home.get("display_name") or home.get("name") or "Home"
    print(f"[+] Identified Home: '{home_name}' (ID: {home_id})")

    # 1b. Best-effort cloud local IPs (/userdevices/get_ips)
    cloud_ips: dict[str, str] = {}
    try:
        ips_raw = _fetch_json(
            f"{BASE_URL}/userdevices/get_ips?home_id={home_id}", auth_headers
        )
        cloud_ips = parse_cloud_ips(ips_raw)
    except Exception as e:
        print(f"[*] Note: /userdevices/get_ips unavailable ({e}); using ARP/mDNS.")

    # 2. Fetch rooms
    rooms_resp = _fetch_json(f"{BASE_URL}/rooms/myrooms?home={home_id}", auth_headers)
    rooms_list = rooms_resp.get("rooms", [])
    room_names = {r["_id"]: r.get("name", "Home") for r in rooms_list if "_id" in r}

    # 3. Fetch device metadata from userdevices/mydevices
    devs_resp = _fetch_json(
        f"{BASE_URL}/userdevices/mydevices?home={home_id}", auth_headers
    )
    ud_lookup: dict[str, dict[str, Any]] = {}
    for r in devs_resp.get("rooms", []):
        r_id_obj = r.get("room_id")
        entry_r_id = r_id_obj.get("_id") if isinstance(r_id_obj, dict) else r_id_obj
        entry_r_name = (
            r_id_obj.get("name") if isinstance(r_id_obj, dict) else r.get("room_name")
        )
        for d in r.get("devices", []):
            if entry_r_id and "room_id" not in d:
                d["room_id"] = entry_r_id
            if entry_r_name and "room_name" not in d:
                d["room_name"] = entry_r_name
            ud_lookup[d["_id"]] = d
    for d in devs_resp.get("other_devices", []):
        if isinstance(d, dict) and "_id" in d:
            ud_lookup[d["_id"]] = d

    # 4. Fetch keys and switch appliances per room
    inventory: list[dict[str, Any]] = []
    seen_kd_ids: set[str] = set()
    print("\n[*] Synchronizing rooms, switchboards, and IR blasters...")
    for room in rooms_list:
        r_id = room["_id"]
        r_name = room["name"]
        byroom_data = _fetch_json(
            f"{BASE_URL}/userdevices/byroom?room={r_id}", auth_headers
        )

        devices_info = byroom_data.get("devicesInfo", {})
        switch_appliances = byroom_data.get("switchAppliances", [])

        switches_by_udid: dict[str, list[dict[str, Any]]] = {}
        for sw in switch_appliances:
            udid = sw.get("UDid")
            switches_by_udid.setdefault(udid, []).append(
                {
                    "id": sw.get("_id"),
                    "name": sw.get("name"),
                    "type": sw.get("switch_type"),
                    "switch_no": sw.get("switch_no"),
                    "dimmable": sw.get("dimming_steps", 0) > 0
                    or sw.get("switch_type") == "regulator",
                }
            )

        for kd_id, dinfo in devices_info.items():
            clean_mac = kd_id.lower().replace(":", "")
            wifi_local_name = dinfo.get("wifi_local_name")
            local_ip = resolve_local_ip(
                clean_mac,
                wifi_local_name,
                arp_map,
                existing_ips,
                cloud_ips=cloud_ips,
                kd_id=kd_id,
            )

            matching_ud = next(
                (ud for ud in ud_lookup.values() if ud.get("kd_id") == kd_id), {}
            )
            ud_id = matching_ud.get("_id")
            dev_name = (
                matching_ud.get("device_name") or dinfo.get("name") or "Switchboard"
            )
            dev_type = (
                matching_ud.get("device_type") or dinfo.get("device_type") or "SW"
            )

            seen_kd_ids.add(kd_id)
            item: dict[str, Any] = {
                "room": r_name,
                "room_id": r_id,
                "name": dev_name,
                "device_type": dev_type,
                "kd_id": kd_id,
                "mac": clean_mac,
                "local_ip": local_ip,
                "wifi_local_name": wifi_local_name,
                "apikey": dinfo.get("apikey"),
                "apiSecret": dinfo.get("apiSecret"),
                "switches": switches_by_udid.get(ud_id, []),
            }
            inventory.append(item)
            sw_count = len(item["switches"])
            print(
                f"  [{r_name:<14}] {dev_name:<24} | {dev_type:<12} | IP: {local_ip:<14} | {sw_count} switches"
            )

    # Preserve standalone devices from ud_lookup (such as IR_BLASTERs not in room switchAppliances)
    for ud in ud_lookup.values():
        kd_id = ud.get("kd_id")
        if not kd_id or kd_id in seen_kd_ids:
            continue
        clean_mac = kd_id.lower().replace(":", "")
        prev_dev = existing_by_mac.get(clean_mac, {})
        dinfo = ud.get("device_info") if isinstance(ud.get("device_info"), dict) else {}
        wifi_local_name = (
            ud.get("wifi_local_name")
            or dinfo.get("wifi_local_name")
            or prev_dev.get("wifi_local_name")
        )
        local_ip = resolve_local_ip(
            clean_mac,
            wifi_local_name,
            arp_map,
            existing_ips,
            cloud_ips=cloud_ips,
            kd_id=kd_id,
        )
        r_id_raw = ud.get("room_id")
        r_id = r_id_raw.get("_id") if isinstance(r_id_raw, dict) else r_id_raw
        r_name = (
            (r_id_raw.get("name") if isinstance(r_id_raw, dict) else None)
            or room_names.get(str(r_id or ""))
            or ud.get("room_name")
            or prev_dev.get("room")
            or "Home"
        )
        dev_name = ud.get("device_name") or prev_dev.get("name") or "IR Blaster"
        dev_type = (
            ud.get("device_type") or prev_dev.get("device_type") or "IR_BLASTER"
        )
        seen_kd_ids.add(kd_id)
        item = {
            "room": r_name,
            "room_id": r_id,
            "name": dev_name,
            "device_type": dev_type,
            "kd_id": kd_id,
            "mac": clean_mac,
            "local_ip": local_ip,
            "wifi_local_name": wifi_local_name,
            "apikey": ud.get("apikey")
            or dinfo.get("apikey")
            or prev_dev.get("apikey"),
            "apiSecret": ud.get("apiSecret")
            or dinfo.get("apiSecret")
            or prev_dev.get("apiSecret"),
            "switches": prev_dev.get("switches", []),
        }
        inventory.append(item)
        print(
            f"  [{r_name:<14}] {dev_name:<24} | {dev_type:<12} | IP: {local_ip:<14} | standalone"
        )

    # 4b. Best-effort sync of IR appliances, codesets, and extra_keys
    inv_by_kd = {d["kd_id"]: d for d in inventory}
    try:
        ir_resp = _fetch_json(
            f"{BASE_URL}/ir_appliances/myapps?append=paired_ud,room_id,paired_appliance&home={home_id}",
            auth_headers,
        )
        appliances = (
            ir_resp.get("appliances", [])
            if isinstance(ir_resp, dict)
            else (ir_resp if isinstance(ir_resp, list) else [])
        )
        if appliances:
            print(f"\n[*] Synchronizing {len(appliances)} IR remote appliance(s)...")
        for app in appliances:
            if not isinstance(app, dict):
                continue
            raw_id = str(app.get("_id") or "")
            id_parts = raw_id.split("_")
            app_id = (
                id_parts[3]
                if raw_id.startswith("remote_") and len(id_parts) > 3
                else raw_id
            )
            paired_ud = app.get("paired_ud")
            paired_kd: str | None = None
            if isinstance(paired_ud, dict):
                paired_kd = paired_ud.get("kd_id")
                if not paired_kd and paired_ud.get("_id") in ud_lookup:
                    paired_kd = ud_lookup[paired_ud["_id"]].get("kd_id")
            elif isinstance(paired_ud, str) and paired_ud in ud_lookup:
                paired_kd = ud_lookup[paired_ud].get("kd_id")

            if not paired_kd or paired_kd not in inv_by_kd:
                continue

            app_type = app.get("type") or "TV"
            raw_cs_id = app.get("remote_codeset")
            cs_id = (
                raw_cs_id[0]
                if isinstance(raw_cs_id, list) and raw_cs_id
                else raw_cs_id
            )

            codeset_data: dict[str, Any] = {}
            cs_urls: list[str] = []
            if str(app_type).strip().lower() == "air conditioner":
                if cs_id:
                    cs_urls.append(f"{BASE_URL}/codesets/ac?id={cs_id}")
                if app_id:
                    cs_urls.append(f"{BASE_URL}/codesets/ac?id={app_id}")
            else:
                if app_id:
                    cs_urls.append(f"{BASE_URL}/ir_appliances/codeset?id={app_id}")
                if cs_id:
                    cs_urls.append(f"{BASE_URL}/ir_appliances/codeset?id={cs_id}")

            for cs_url in cs_urls:
                try:
                    cs_json = _fetch_json(cs_url, auth_headers)
                    if isinstance(cs_json, list) and cs_json:
                        codeset_data = cs_json[0]
                        break
                    if isinstance(cs_json, dict) and cs_json:
                        codeset_data = cs_json
                        break
                except Exception:
                    continue

            extra_keys_data: Any = {}
            if app_id:
                try:
                    extra_keys_data = _fetch_json(
                        f"{BASE_URL}/ir_appliances/extra_keys?id={app_id}",
                        auth_headers,
                    )
                except Exception:
                    pass

            r_obj = app.get("room_id")
            app_room_id = r_obj.get("_id") if isinstance(r_obj, dict) else r_obj
            rem_entry = {
                "id": app_id,
                "name": app.get("name") or app_type,
                "type": app_type,
                "brand": app.get("brand"),
                "room_id": app_room_id,
                "remote_codeset": cs_id,
                "codeset": codeset_data,
                "extra_keys": extra_keys_data,
            }
            inv_by_kd[paired_kd].setdefault("ir_remotes", []).append(rem_entry)
            print(
                f"  + Paired IR Remote '{rem_entry['name']}' ({app_type}) -> {paired_kd}"
            )
    except Exception as e:
        print(f"[*] Note: IR appliances sync skipped ({e})")

    # Save to disk (gitignored local files)
    for target_path in (OUTPUT_FILE, COMPONENT_DEVICES_FILE):
        os.makedirs(os.path.dirname(target_path), exist_ok=True)
        with open(target_path, "w", encoding="utf-8") as f:
            json.dump(inventory, f, indent=2)
        os.chmod(target_path, 0o600)
    print(f"\n[+] Saved {len(inventory)} devices to {OUTPUT_FILE} (chmod 600)")

    # 5. Live test against first available online device
    test_target = next(
        (
            d
            for d in inventory
            if d["local_ip"] != "Unknown" and d["apikey"] and d["apiSecret"]
        ),
        None,
    )
    if test_target:
        ip = test_target["local_ip"]
        apikey = test_target["apikey"]
        secret = test_target["apiSecret"]
        meta, meta1 = make_meta(apikey, secret)
        test_url = f"http://{ip}/api/switch?apikey={apikey}&meta={meta}&meta1={meta1}"
        print(
            f"\n[*] Testing live local LAN connection to '{test_target['name']}' at {ip}..."
        )
        try:
            req = urllib.request.Request(test_url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=3) as resp:
                print(
                    f"[SUCCESS] Handshake verified! HTTP {resp.status} Response: {resp.read().decode()}"
                )
        except Exception as e:
            print(f"[-] Local test error: {e}")

    print("\n[+] Done! All keys and secrets are ready for Home Assistant.")
    return True


if __name__ == "__main__":
    if len(sys.argv) >= 3:
        user_arg, pass_arg = sys.argv[1], sys.argv[2]
    else:
        user_arg = (
            os.environ.get("SYNXGEN_USERNAME") or input("Synxgen Phone/Email: ").strip()
        )
        pass_arg = os.environ.get("SYNXGEN_PASSWORD") or getpass.getpass(
            "Synxgen Password: "
        )
    sync_devices(user_arg, pass_arg)
