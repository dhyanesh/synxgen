"""Local LAN HTTP and Cloud Sync API client for Synxgen / KIOT devices."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import socket
import time
from typing import Any

import aiohttp

from .const import AUTH_URL, BASE_URL, PARTNER_ID, USER_AGENT
from .ir import parse_cloud_ips

_LOGGER = logging.getLogger(__name__)


def generate_meta(apikey: str, api_secret: str) -> tuple[str, str]:
    """Generate the rolling 9-digit timestamp (meta1) and HMAC-SHA256 signature (meta)."""
    meta1 = str(int(time.time() * 1000))[2:11]
    sig_payload = f"{meta1},{apikey}"
    meta = hmac.new(
        api_secret.encode("utf-8"),
        sig_payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return meta, meta1


def load_bundled_devices() -> list[dict[str, Any]]:
    """Load the local devices.json file if present in the integration directory."""
    comp_dir = os.path.dirname(os.path.abspath(__file__))
    devices_path = os.path.join(comp_dir, "devices.json")
    if not os.path.exists(devices_path):
        return []
    with open(devices_path, encoding="utf-8") as fp:
        return json.load(fp)


def read_arp_table() -> dict[str, str]:
    """Read the host/container ARP table (/proc/net/arp) to map clean MACs to local IPs."""
    mac_to_ip: dict[str, str] = {}
    arp_path = "/proc/net/arp"
    if not os.path.exists(arp_path):
        return mac_to_ip
    try:
        with open(arp_path, encoding="utf-8") as fp:
            lines = fp.readlines()[1:]
        for line in lines:
            parts = line.split()
            if len(parts) >= 4:
                ip_addr = parts[0]
                mac_addr = parts[3].lower().replace(":", "")
                if mac_addr != "000000000000":
                    mac_to_ip[mac_addr] = ip_addr
    except OSError:
        pass
    return mac_to_ip


def _parse_http_body(text: str, *, default_ok: bool = False) -> dict[str, Any]:
    """Parse HTTP 200 response text into a dictionary even if plain text or empty."""
    stripped = text.strip()
    if stripped:
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict):
                return parsed
            res: dict[str, Any] = {"data": parsed, "raw": text}
            if default_ok:
                res["status"] = "ok"
            return res
        except json.JSONDecodeError:
            pass
    if default_ok:
        return {"status": "ok", "raw": text}
    return {"raw": text}


class SynxgenLocalClient:
    """Async client for controlling Synxgen/KIOT devices over local HTTP port 80."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        """Initialize the local client."""
        self._session = session
        self._resolved_ips: dict[str, str] = {}

    async def _resolve_arp_or_mdns(
        self, device: dict[str, Any], *, cache: bool = True
    ) -> str | None:
        """Resolve IP dynamically via ARP table or mDNS wifi_local_name."""
        kd_id = device.get("kd_id", "")
        clean_mac = (device.get("mac") or kd_id).lower().replace(":", "")
        loop = asyncio.get_running_loop()

        arp_map = await loop.run_in_executor(None, read_arp_table)
        if clean_mac and clean_mac in arp_map:
            if cache and kd_id:
                self._resolved_ips[kd_id] = arp_map[clean_mac]
            return arp_map[clean_mac]

        mdns_name = device.get("wifi_local_name")
        if mdns_name:
            candidates = [mdns_name]
            if not mdns_name.endswith(".local"):
                candidates.append(f"{mdns_name}.local")
            for hostname in candidates:
                try:
                    resolved = await loop.run_in_executor(
                        None, socket.gethostbyname, hostname
                    )
                    if resolved:
                        if cache and kd_id:
                            self._resolved_ips[kd_id] = resolved
                        return resolved
                except OSError:
                    continue
        return None

    async def _resolve_host(
        self, device: dict[str, Any], *, force_dynamic: bool = False
    ) -> str | None:
        """Return the best reachable IP/host for a Synxgen device."""
        kd_id = device.get("kd_id", "")
        if not force_dynamic and kd_id in self._resolved_ips:
            return self._resolved_ips[kd_id]

        local_ip = device.get("local_ip")
        if not force_dynamic and local_ip and local_ip != "Unknown":
            self._resolved_ips[kd_id] = local_ip
            return local_ip

        dynamic_ip = await self._resolve_arp_or_mdns(device)
        if dynamic_ip:
            return dynamic_ip

        if local_ip and local_ip != "Unknown":
            self._resolved_ips[kd_id] = local_ip
            return local_ip

        return None

    def _handle_connect_failure(self, device: dict[str, Any]) -> None:
        """Evict cached IP on failure so DHCP/ARP/mDNS resolution is self-healing."""
        kd_id = device.get("kd_id", "")
        if kd_id:
            self._resolved_ips.pop(kd_id, None)

    async def async_get_status(self, device: dict[str, Any]) -> dict[str, Any] | None:
        """Query local device status via HTTP GET /api/switch."""
        host = await self._resolve_host(device)
        if not host:
            return None

        apikey = device.get("apikey")
        secret = device.get("apiSecret")
        if not apikey or not secret:
            return None

        for attempt in range(2):
            meta, meta1 = generate_meta(apikey, secret)
            url = f"http://{host}/api/switch?apikey={apikey}&meta={meta}&meta1={meta1}"
            headers = {"User-Agent": USER_AGENT}
            try:
                async with self._session.get(
                    url, headers=headers, timeout=aiohttp.ClientTimeout(total=3.0)
                ) as resp:
                    if resp.status == 200:
                        text = await resp.text()
                        return _parse_http_body(text, default_ok=False)
                    _LOGGER.debug(
                        "Non-200 status (%s) from %s (%s)",
                        resp.status,
                        device.get("name"),
                        host,
                    )
                    return None
            except (TimeoutError, aiohttp.ClientError, OSError) as err:
                self._handle_connect_failure(device)
                _LOGGER.debug(
                    "Error polling %s (%s): %s", device.get("name"), host, err
                )
                if attempt == 0:
                    alt_host = await self._resolve_arp_or_mdns(device, cache=False)
                    if alt_host and alt_host != host:
                        self._resolved_ips[device.get("kd_id", "")] = alt_host
                        host = alt_host
                        continue
                break
        return None

    async def async_set_switch(
        self, device: dict[str, Any], switch_no: int, state: bool
    ) -> dict[str, Any] | None:
        """Toggle a switch ON or OFF via HTTP POST /api/switch."""
        host = await self._resolve_host(device)
        if not host:
            return None

        apikey = device.get("apikey")
        secret = device.get("apiSecret")
        if not apikey or not secret:
            return None

        meta, meta1 = generate_meta(apikey, secret)
        url = f"http://{host}/api/switch?apikey={apikey}&meta={meta}&meta1={meta1}"
        val = 1 if state else 0
        body = f"key={switch_no}&value={val}"
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": USER_AGENT,
        }

        try:
            async with self._session.post(
                url,
                data=body,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=3.5),
            ) as resp:
                if resp.status == 200:
                    text = await resp.text()
                    return _parse_http_body(text, default_ok=True)
                _LOGGER.warning(
                    "Failed to set switch %s #%d on %s: HTTP %s",
                    device.get("name"),
                    switch_no,
                    host,
                    resp.status,
                )
        except (TimeoutError, aiohttp.ClientError, OSError) as err:
            self._handle_connect_failure(device)
            _LOGGER.error(
                "Error setting switch %s #%d on %s: %s",
                device.get("name"),
                switch_no,
                host,
                err,
            )
        return None

    async def async_set_dimmer(
        self, device: dict[str, Any], switch_no: int, percentage: int
    ) -> dict[str, Any] | None:
        """Set regulator/fan speed percentage (0-100) via HTTP POST /api/switch."""
        if percentage <= 0:
            return await self.async_set_switch(device, switch_no, False)

        host = await self._resolve_host(device)
        if not host:
            return None

        apikey = device.get("apikey")
        secret = device.get("apiSecret")
        if not apikey or not secret:
            return None

        # KIOT firmware uses 1..99 for dimmer values (100% maps to 99 in the official app)
        dimm_val = 99 if percentage >= 100 else max(1, min(99, int(percentage)))

        meta, meta1 = generate_meta(apikey, secret)
        url = f"http://{host}/api/switch?apikey={apikey}&meta={meta}&meta1={meta1}"
        body = f"key={switch_no}&value={dimm_val}&is_dimmer=true"
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": USER_AGENT,
        }

        try:
            async with self._session.post(
                url,
                data=body,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=3.5),
            ) as resp:
                if resp.status == 200:
                    text = await resp.text()
                    return _parse_http_body(text, default_ok=True)
                _LOGGER.warning(
                    "Failed to set dimmer %s #%d on %s: HTTP %s",
                    device.get("name"),
                    switch_no,
                    host,
                    resp.status,
                )
        except (TimeoutError, aiohttp.ClientError, OSError) as err:
            self._handle_connect_failure(device)
            _LOGGER.error(
                "Error setting dimmer %s #%d on %s: %s",
                device.get("name"),
                switch_no,
                host,
                err,
            )
        return None

    async def async_send_ir(
        self, device: dict[str, Any], body: str
    ) -> dict[str, Any] | None:
        """Transmit an IR signal locally via HTTP POST /custom/ir."""
        host = await self._resolve_host(device)
        if not host:
            return None

        apikey = device.get("apikey")
        secret = device.get("apiSecret")
        if not apikey or not secret:
            return None

        for attempt in range(2):
            meta, meta1 = generate_meta(apikey, secret)
            url = f"http://{host}/custom/ir?apikey={apikey}&meta={meta}&meta1={meta1}"
            headers = {
                "Content-Type": "application/x-www-form-urlencoded",
                "User-Agent": USER_AGENT,
            }
            try:
                async with self._session.post(
                    url,
                    data=body,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=4.0),
                ) as resp:
                    if resp.status == 200:
                        text = await resp.text()
                        return _parse_http_body(text, default_ok=True)
                    _LOGGER.warning(
                        "Failed to transmit IR on %s (%s): HTTP %s",
                        device.get("name"),
                        host,
                        resp.status,
                    )
                    return None
            except (TimeoutError, aiohttp.ClientError, OSError) as err:
                self._handle_connect_failure(device)
                _LOGGER.error(
                    "Error transmitting IR on %s (%s): %s",
                    device.get("name"),
                    host,
                    err,
                )
                if attempt == 0:
                    alt_host = await self._resolve_arp_or_mdns(device, cache=False)
                    if alt_host and alt_host != host:
                        self._resolved_ips[device.get("kd_id", "")] = alt_host
                        host = alt_host
                        continue
                break
        return None


def _lookup_cloud_ip(
    clean_mac: str,
    kd_id: str,
    wifi_local_name: str | None,
    cloud_ips: dict[str, str],
) -> str | None:
    """Match a device against parsed /userdevices/get_ips mappings."""
    for candidate in (
        clean_mac,
        kd_id.lower(),
        (wifi_local_name or "").lower(),
        (wifi_local_name or "").lower().removesuffix(".local"),
    ):
        if candidate and candidate in cloud_ips:
            return cloud_ips[candidate]
    return None


async def async_sync_from_cloud(
    session: aiohttp.ClientSession, username: str, password: str
) -> list[dict[str, Any]]:
    """Authenticate with api.kiot.io once to fetch device keys, rooms, IPs, and IR remotes."""
    loop = asyncio.get_running_loop()
    arp_map = await loop.run_in_executor(None, read_arp_table)
    existing_devs = await loop.run_in_executor(None, load_bundled_devices)
    existing_by_mac = {
        (d.get("mac") or d.get("kd_id") or "").lower().replace(":", ""): d
        for d in existing_devs
    }
    existing_ips = {
        mac: d.get("local_ip")
        for mac, d in existing_by_mac.items()
        if mac and d.get("local_ip") and d.get("local_ip") != "Unknown"
    }

    login_payload = {
        "email": username,
        "password": password,
        "loginType": "password",
        "partner": PARTNER_ID,
    }
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "okhttp/4.9.1",
    }
    timeout = aiohttp.ClientTimeout(total=15.0)

    async with session.post(
        AUTH_URL, json=login_payload, headers=headers, timeout=timeout
    ) as resp:
        resp.raise_for_status()
        auth_data = await resp.json()
        token = auth_data["token"]

    auth_headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "User-Agent": "okhttp/4.9.1",
    }

    async with session.get(
        f"{BASE_URL}/homes/myhomes", headers=auth_headers, timeout=timeout
    ) as resp:
        resp.raise_for_status()
        homes = await resp.json()
        home_id = homes[0]["_id"]

    # Best-effort cloud local IP map (/userdevices/get_ips)
    cloud_ips: dict[str, str] = {}
    try:
        async with session.get(
            f"{BASE_URL}/userdevices/get_ips?home_id={home_id}",
            headers=auth_headers,
            timeout=timeout,
        ) as resp:
            if resp.status == 200:
                cloud_ips = parse_cloud_ips(await resp.json(content_type=None))
    except Exception as err:  # noqa: BLE001
        _LOGGER.debug("Best-effort get_ips failed: %s", err)

    async with session.get(
        f"{BASE_URL}/rooms/myrooms?home={home_id}",
        headers=auth_headers,
        timeout=timeout,
    ) as resp:
        resp.raise_for_status()
        rooms_resp = await resp.json()
        rooms_list = rooms_resp.get("rooms", [])

    room_names: dict[str, str] = {
        r["_id"]: r.get("name", "Home") for r in rooms_list if "_id" in r
    }

    async with session.get(
        f"{BASE_URL}/userdevices/mydevices?home={home_id}",
        headers=auth_headers,
        timeout=timeout,
    ) as resp:
        resp.raise_for_status()
        devs_resp = await resp.json()
        ud_lookup: dict[str, dict[str, Any]] = {}
        for room_entry in devs_resp.get("rooms", []):
            r_id_obj = room_entry.get("room_id")
            entry_r_id = r_id_obj.get("_id") if isinstance(r_id_obj, dict) else r_id_obj
            entry_r_name = (
                r_id_obj.get("name")
                if isinstance(r_id_obj, dict)
                else room_entry.get("room_name")
            )
            for dev_entry in room_entry.get("devices", []):
                if entry_r_id and "room_id" not in dev_entry:
                    dev_entry["room_id"] = entry_r_id
                if entry_r_name and "room_name" not in dev_entry:
                    dev_entry["room_name"] = entry_r_name
                ud_lookup[dev_entry["_id"]] = dev_entry
        for dev_entry in devs_resp.get("other_devices", []):
            if isinstance(dev_entry, dict) and "_id" in dev_entry:
                ud_lookup[dev_entry["_id"]] = dev_entry

    async def _resolve_sync_ip(
        clean_mac: str, kd_id: str, wifi_local_name: str | None
    ) -> str:
        ip_val = (
            arp_map.get(clean_mac)
            or existing_ips.get(clean_mac)
            or _lookup_cloud_ip(clean_mac, kd_id, wifi_local_name, cloud_ips)
        )
        if ip_val:
            return ip_val
        if wifi_local_name:
            try:
                return await loop.run_in_executor(
                    None, socket.gethostbyname, wifi_local_name
                )
            except OSError:
                pass
        return "Unknown"

    inventory: list[dict[str, Any]] = []
    seen_kd_ids: set[str] = set()

    for room in rooms_list:
        r_id = room["_id"]
        r_name = room["name"]
        async with session.get(
            f"{BASE_URL}/userdevices/byroom?room={r_id}",
            headers=auth_headers,
            timeout=timeout,
        ) as resp:
            resp.raise_for_status()
            byroom_data = await resp.json()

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
            local_ip = await _resolve_sync_ip(clean_mac, kd_id, wifi_local_name)
            matching_ud = next(
                (ud for ud in ud_lookup.values() if ud.get("kd_id") == kd_id), {}
            )
            ud_id = matching_ud.get("_id")
            dev_name = (
                matching_ud.get("device_name") or dinfo.get("name") or "Switchboard"
            )
            dev_type = matching_ud.get("device_type") or dinfo.get("device_type") or "SW"

            seen_kd_ids.add(kd_id)
            inventory.append(
                {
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
            )

    # Preserve standalone devices from ud_lookup (e.g. IR_BLASTERs not in room switchAppliances)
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
        local_ip = await _resolve_sync_ip(clean_mac, kd_id, wifi_local_name)
        r_id_raw = ud.get("room_id")
        r_id = r_id_raw.get("_id") if isinstance(r_id_raw, dict) else r_id_raw
        r_name = (
            (r_id_raw.get("name") if isinstance(r_id_raw, dict) else None)
            or room_names.get(str(r_id or ""))
            or ud.get("room_name")
            or prev_dev.get("room")
            or "Home"
        )
        seen_kd_ids.add(kd_id)
        inventory.append(
            {
                "room": r_name,
                "room_id": r_id,
                "name": ud.get("device_name") or prev_dev.get("name") or "Device",
                "device_type": ud.get("device_type")
                or prev_dev.get("device_type")
                or "IR_BLASTER",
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
        )

    # Best-effort sync of paired IR appliances, codesets, and extra_keys
    inv_by_kd = {d["kd_id"]: d for d in inventory}
    try:
        async with session.get(
            f"{BASE_URL}/ir_appliances/myapps?append=paired_ud,room_id,paired_appliance&home={home_id}",
            headers=auth_headers,
            timeout=timeout,
        ) as resp:
            if resp.status == 200:
                ir_resp = await resp.json(content_type=None)
                appliances = (
                    ir_resp.get("appliances", [])
                    if isinstance(ir_resp, dict)
                    else (ir_resp if isinstance(ir_resp, list) else [])
                )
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
                            cs_urls.append(
                                f"{BASE_URL}/ir_appliances/codeset?id={app_id}"
                            )
                        if cs_id:
                            cs_urls.append(
                                f"{BASE_URL}/ir_appliances/codeset?id={cs_id}"
                            )

                    for cs_url in cs_urls:
                        try:
                            async with session.get(
                                cs_url, headers=auth_headers, timeout=timeout
                            ) as cs_resp:
                                if cs_resp.status == 200:
                                    cs_json = await cs_resp.json(content_type=None)
                                    if isinstance(cs_json, list) and cs_json:
                                        codeset_data = cs_json[0]
                                        break
                                    if isinstance(cs_json, dict) and cs_json:
                                        codeset_data = cs_json
                                        break
                        except Exception:  # noqa: BLE001
                            continue

                    extra_keys_data: Any = {}
                    if app_id:
                        try:
                            async with session.get(
                                f"{BASE_URL}/ir_appliances/extra_keys?id={app_id}",
                                headers=auth_headers,
                                timeout=timeout,
                            ) as ek_resp:
                                if ek_resp.status == 200:
                                    extra_keys_data = await ek_resp.json(
                                        content_type=None
                                    )
                        except Exception:  # noqa: BLE001
                            pass

                    r_obj = app.get("room_id")
                    app_room_id = r_obj.get("_id") if isinstance(r_obj, dict) else r_obj

                    inv_by_kd[paired_kd].setdefault("ir_remotes", []).append(
                        {
                            "id": app_id,
                            "name": app.get("name") or app_type,
                            "type": app_type,
                            "brand": app.get("brand"),
                            "room_id": app_room_id,
                            "remote_codeset": cs_id,
                            "codeset": codeset_data,
                            "extra_keys": extra_keys_data,
                        }
                    )
    except Exception as err:  # noqa: BLE001
        _LOGGER.debug("Best-effort IR appliances sync failed: %s", err)

    return inventory
