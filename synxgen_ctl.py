#!/usr/bin/env python3
"""
Synxgen / KIOT Local Switch & IR Blaster Controller CLI
Enables instant local control of any Synxgen light, switch, fan, or IR blaster on your LAN.
"""

from __future__ import annotations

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

from custom_components.synxgen.const import is_ir_blaster
from custom_components.synxgen.ir import parse_ir_command

DEVICES_FILE = os.path.join(SCRIPT_DIR, "synxgen_devices.json")
USER_AGENT = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36"


def get_meta(apikey: str, secret: str) -> tuple[str, str]:
    meta1 = str(int(time.time() * 1000))[2:11]
    sig_payload = f"{meta1},{apikey}"
    meta = hmac.new(secret.encode(), sig_payload.encode(), hashlib.sha256).hexdigest()
    return meta, meta1


def read_arp_table() -> dict[str, str]:
    """Read /proc/net/arp to map clean MAC addresses to local LAN IPs."""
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


def resolve_device_host(
    dev: dict[str, Any], arp_map: dict[str, str] | None = None
) -> str:
    """Resolve local IP from config, ARP table, or mDNS wifi_local_name."""
    local_ip = dev.get("local_ip")
    if local_ip and local_ip != "Unknown":
        return local_ip

    arp = arp_map if arp_map is not None else read_arp_table()
    clean_mac = (dev.get("mac") or dev.get("kd_id") or "").lower().replace(":", "")
    if clean_mac and clean_mac in arp:
        return arp[clean_mac]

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
                    return resolved
            except OSError:
                continue

    return "Unknown"


def _parse_response(text: str, *, default_ok: bool = False) -> dict[str, Any]:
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


def load_devices() -> list[dict[str, Any]]:
    if not os.path.exists(DEVICES_FILE):
        print(f"[-] {DEVICES_FILE} not found. Run synxgen_sync.py first.")
        sys.exit(1)
    with open(DEVICES_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def find_switch(query: str) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    devices = load_devices()
    query_lower = query.strip().lower()

    matches: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for d in devices:
        for sw in d.get("switches", []):
            if query_lower in sw.get("name", "").lower():
                matches.append((d, sw))

    if not matches:
        for d in devices:
            if (
                query_lower in d.get("name", "").lower()
                or query_lower in d.get("room", "").lower()
                or query_lower == d.get("kd_id", "").lower()
            ):
                for sw in d.get("switches", []):
                    matches.append((d, sw))

    return matches


def find_ir_target(
    query: str,
) -> list[tuple[dict[str, Any], dict[str, Any] | None]]:
    """Find matching (device, paired_remote_or_None) for IR status or transmit."""
    devices = load_devices()
    q_low = query.strip().lower()
    results: list[tuple[dict[str, Any], dict[str, Any] | None]] = []

    # 1. Match paired ir_remotes by remote name or id
    for d in devices:
        for rem in d.get("ir_remotes", []):
            if not isinstance(rem, dict):
                continue
            if (
                q_low == str(rem.get("name") or "").strip().lower()
                or q_low == str(rem.get("id") or "").strip().lower()
                or q_low in str(rem.get("name") or "").strip().lower()
            ):
                results.append((d, rem))

    if results:
        return results

    # 2. Match IR blaster devices by name, kd_id, wifi_local_name, or room
    for d in devices:
        if not is_ir_blaster(d):
            continue
        if (
            q_low in str(d.get("name") or "").lower()
            or q_low == str(d.get("kd_id") or "").lower()
            or q_low in str(d.get("wifi_local_name") or "").lower()
            or q_low in str(d.get("room") or "").lower()
        ):
            results.append((d, None))

    # 3. Convenience: if query is "ir" or "blaster" and there are IR blasters
    if not results and q_low in ("ir", "blaster", "ir_blaster"):
        for d in devices:
            if is_ir_blaster(d):
                results.append((d, None))

    return results


def _require_host(dev: dict[str, Any]) -> str:
    host = resolve_device_host(dev)
    if not host or host == "Unknown":
        mdns = dev.get("wifi_local_name")
        if mdns:
            return mdns
        raise RuntimeError(
            f"Could not resolve local IP for '{dev.get('name')}' ({dev.get('kd_id')})"
        )
    return host


def get_status(dev: dict[str, Any]) -> dict[str, Any]:
    ip = _require_host(dev)
    apikey = dev["apikey"]
    secret = dev["apiSecret"]
    meta, meta1 = get_meta(apikey, secret)
    url = f"http://{ip}/api/switch?apikey={apikey}&meta={meta}&meta1={meta1}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=3) as resp:
        return _parse_response(resp.read().decode("utf-8", errors="replace"))


def set_state(dev: dict[str, Any], switch_no: int, state: bool) -> dict[str, Any]:
    ip = _require_host(dev)
    apikey = dev["apikey"]
    secret = dev["apiSecret"]
    meta, meta1 = get_meta(apikey, secret)
    url = f"http://{ip}/api/switch?apikey={apikey}&meta={meta}&meta1={meta1}"
    body = f"key={switch_no}&value={1 if state else 0}".encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": USER_AGENT,
        },
    )
    with urllib.request.urlopen(req, timeout=3) as resp:
        return _parse_response(
            resp.read().decode("utf-8", errors="replace"), default_ok=True
        )


def set_dimmer(dev: dict[str, Any], switch_no: int, percentage: int) -> dict[str, Any]:
    if percentage <= 0:
        return set_state(dev, switch_no, False)
    ip = _require_host(dev)
    apikey = dev["apikey"]
    secret = dev["apiSecret"]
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
    with urllib.request.urlopen(req, timeout=3) as resp:
        return _parse_response(
            resp.read().decode("utf-8", errors="replace"), default_ok=True
        )


def send_ir(
    dev: dict[str, Any],
    command: str,
    target_remote: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Encode and transmit a local IR command via POST /custom/ir."""
    ip = _require_host(dev)
    apikey = dev["apikey"]
    secret = dev["apiSecret"]
    ir_body = parse_ir_command(
        command,
        paired_remotes=dev.get("ir_remotes", []),
        target_device=target_remote.get("name") if target_remote else None,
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
    with urllib.request.urlopen(req, timeout=4) as resp:
        return _parse_response(
            resp.read().decode("utf-8", errors="replace"), default_ok=True
        )


def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print("Usage:")
        print("  synxgen_ctl.py list")
        print("  synxgen_ctl.py on <switch_name>")
        print("  synxgen_ctl.py off <switch_name>")
        print("  synxgen_ctl.py speed <fan_name> <0-100>")
        print("  synxgen_ctl.py status <switch_or_ir_blaster>")
        print("  synxgen_ctl.py ir <device_or_remote> <command>")
        sys.exit(0)

    cmd = sys.argv[1].lower()

    if cmd == "list":
        devices = load_devices()
        arp_map = read_arp_table()
        print(
            f"{'Room':<16} {'Device':<22} {'Entity / Remote':<18} {'No.':<4} {'Type':<12} {'IP / Host'}"
        )
        print("-" * 92)
        for d in devices:
            host = resolve_device_host(d, arp_map)
            disp_host = (
                host
                if host != "Unknown"
                else f"Unknown ({d.get('wifi_local_name') or d.get('kd_id')})"
            )
            for sw in d.get("switches", []):
                print(
                    f"{d['room']:<16} {d['name']:<22} {sw['name']:<18} {sw['switch_no']:<4} {sw['type']:<12} {disp_host}"
                )
            if is_ir_blaster(d):
                print(
                    f"{d['room']:<16} {d['name']:<22} {'<IR Blaster>':<18} {'-':<4} {'ir_blaster':<12} {disp_host}"
                )
                for rem in d.get("ir_remotes", []):
                    if isinstance(rem, dict):
                        rem_name = str(rem.get("name") or "Remote")
                        rem_type = f"ir:{rem.get('type') or 'remote'}"[:12]
                        print(
                            f"{d['room']:<16} {d['name']:<22} {rem_name:<18} {'-':<4} {rem_type:<12} {disp_host}"
                        )
        return

    if cmd == "ir":
        if len(sys.argv) < 4:
            print("[-] Usage: synxgen_ctl.py ir <device_or_remote> <command>")
            sys.exit(1)
        ir_cmd = sys.argv[-1]
        target_query = " ".join(sys.argv[2:-1])
        ir_matches = find_ir_target(target_query)
        if not ir_matches:
            print(
                f"[-] No IR blaster or paired remote found matching '{target_query}'."
            )
            sys.exit(1)
        dev, rem = ir_matches[0]
        host = resolve_device_host(dev)
        label = f"{rem['name']} via {dev['name']}" if rem else dev["name"]
        print(f"[*] Transmitting IR '{ir_cmd}' on {dev['room']} -> {label} ({host})...")
        res = send_ir(dev, ir_cmd, target_remote=rem)
        print(f"[+] IR command transmitted! (Response: {res})")
        return

    if len(sys.argv) < 3:
        print(f"[-] Missing target name for '{cmd}'")
        sys.exit(1)

    if cmd == "speed":
        if len(sys.argv) < 4:
            print("[-] Usage: synxgen_ctl.py speed <fan_name> <0-100>")
            sys.exit(1)
        try:
            pct = int(sys.argv[-1])
        except ValueError:
            print("[-] Speed percentage must be an integer between 0 and 100.")
            sys.exit(1)
        query = " ".join(sys.argv[2:-1])
    else:
        pct = None
        query = " ".join(sys.argv[2:])

    if cmd == "status":
        ir_exact = [
            (d, r)
            for (d, r) in find_ir_target(query)
            if not d.get("switches")
            or query.strip().lower() in str(d.get("name") or "").lower()
            or (r and query.strip().lower() in str(r.get("name") or "").lower())
        ]
        sw_matches = find_switch(query)
        if ir_exact and not sw_matches:
            dev, rem = ir_exact[0]
            host = resolve_device_host(dev)
            print(
                f"[*] Target: {dev['room']} -> '{dev['name']}' (IR Blaster on {host})"
            )
            res = get_status(dev)
            print(f"[+] Status of '{dev['name']}': ONLINE (Response: {res})")
            return

    matches = find_switch(query)

    if not matches:
        print(
            f"[-] No switch found matching '{query}'. Use 'synxgen_ctl.py list' to see all."
        )
        sys.exit(1)

    if len(matches) > 1:
        print(f"[!] Multiple matches for '{query}':")
        for i, (d, sw) in enumerate(matches):
            print(
                f"  [{i+1}] {d['room']} -> {d['name']} -> {sw['name']} (switch {sw['switch_no']})"
            )
        print("Selecting the first match...")

    dev, sw = matches[0]
    switch_name = sw["name"]
    switch_no = sw["switch_no"]
    room = dev["room"]
    ip = resolve_device_host(dev)

    print(f"[*] Target: {room} -> '{switch_name}' (Switch #{switch_no} on {ip})")

    if cmd == "status":
        res = get_status(dev)
        relays = res.get("relays", [])
        dimmer = res.get("dimmer")
        is_on = bool(relays[switch_no - 1]) if len(relays) >= switch_no else False
        state_str = "ON" if is_on else "OFF"
        extra = f", Dimmer: {dimmer}%" if dimmer is not None else ""
        print(f"[+] Status of '{switch_name}': {state_str} (Relays: {relays}{extra})")

    elif cmd in ("on", "off"):
        new_state = cmd == "on"
        res = set_state(dev, switch_no, new_state)
        relays = res.get("relays", [])
        is_on = (
            bool(relays[switch_no - 1]) if len(relays) >= switch_no else new_state
        )
        state_str = "ON" if is_on else "OFF"
        print(f"[+] '{switch_name}' turned {state_str}! (Device response: {res})")

    elif cmd == "speed":
        assert pct is not None
        if pct > 0:
            set_state(dev, switch_no, True)
        res = set_dimmer(dev, switch_no, pct)
        print(f"[+] '{switch_name}' speed set to {pct}%! (Device response: {res})")

    else:
        print(f"[-] Unknown command: {cmd}")
        sys.exit(1)


if __name__ == "__main__":
    main()
