"""Integration, coordinator, API, CLI, sync, installer, and MQTT bridge tests."""

from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import io
import json
import os
import re
import struct
import sys
import tarfile
import tempfile
import types
from typing import Any
import unittest
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlparse
import zlib

WORKSPACE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if WORKSPACE not in sys.path:
    sys.path.insert(0, WORKSPACE)

# Verify const.py and ir.py import with ZERO Home Assistant modules installed
from custom_components.synxgen.const import classify_switch, is_ir_blaster  # noqa: E402
from tests.fixtures import build_synthetic_ten_device_inventory  # noqa: E402

# Now install lightweight stubs for Home Assistant & aiohttp to test HA entities/coordinator
from tests.ha_stubs import install_stubs  # noqa: E402

install_stubs()

import importlib  # noqa: E402

import custom_components.synxgen as synxgen_init  # noqa: E402
import custom_components.synxgen.const as synxgen_const  # noqa: E402

importlib.reload(synxgen_const)
importlib.reload(synxgen_init)

from homeassistant.components.climate import HVACMode  # noqa: E402
from homeassistant.config_entries import SOURCE_IMPORT, AbortFlow, ConfigEntry  # noqa: E402
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, UnitOfTemperature  # noqa: E402
from homeassistant.core import HomeAssistant  # noqa: E402
from homeassistant.exceptions import HomeAssistantError  # noqa: E402
from homeassistant.helpers import device_registry as dr  # noqa: E402
from homeassistant.helpers.selector import TextSelector, TextSelectorType  # noqa: E402

from custom_components.synxgen.api import (  # noqa: E402
    SynxgenLocalClient,
    async_sync_from_cloud,
)
from custom_components.synxgen.climate import (  # noqa: E402
    SynxgenIrClimate,
    async_setup_entry as async_setup_climate,
)
from custom_components.synxgen.config_flow import (  # noqa: E402
    SynxgenConfigFlow,
    SynxgenOptionsFlow,
)
from custom_components.synxgen.const import (  # noqa: E402
    CONF_DEVICES,
    CONF_MODE,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MODE_CLOUD_SYNC,
    MODE_LOCAL_FILE,
    PLATFORMS,
)
from custom_components.synxgen.coordinator import (  # noqa: E402
    SynxgenDataUpdateCoordinator,
)
from custom_components.synxgen.fan import (  # noqa: E402
    async_setup_entry as async_setup_fan,
)
from custom_components.synxgen.light import (  # noqa: E402
    async_setup_entry as async_setup_light,
)
from custom_components.synxgen.remote import (  # noqa: E402
    SynxgenApplianceRemote,
    SynxgenBlasterRemote,
    _is_projector_remote,
    async_setup_entry as async_setup_remote,
)
from custom_components.synxgen.switch import (  # noqa: E402
    SynxgenSwitch,
    async_setup_entry as async_setup_switch,
)
import install_haos  # noqa: E402
import synxgen_bridge  # noqa: E402
import synxgen_ctl  # noqa: E402
import synxgen_sync  # noqa: E402


class _FakeHttpResponse:
    def __init__(self, status: int = 200, body: str = "{}") -> None:
        self.status = status
        self._body = body

    async def text(self) -> str:
        return self._body

    async def json(self, content_type: Any = None) -> Any:
        return json.loads(self._body)

    def raise_for_status(self) -> None:
        if self.status >= 400:
            raise RuntimeError(f"HTTP {self.status}")

    async def __aenter__(self) -> _FakeHttpResponse:
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None


class _FakeSession:
    def __init__(
        self,
        get_handler: Any = None,
        post_handler: Any = None,
    ) -> None:
        self.get_calls: list[tuple[str, dict[str, Any]]] = []
        self.post_calls: list[tuple[str, Any, dict[str, Any]]] = []
        self._get_handler = get_handler
        self._post_handler = post_handler

    def get(self, url: str, **kwargs: Any) -> _FakeHttpResponse:
        self.get_calls.append((url, kwargs))
        if self._get_handler:
            return self._get_handler(url, **kwargs)
        return _FakeHttpResponse(200, "{}")

    def post(self, url: str, data: Any = None, json: Any = None, **kwargs: Any) -> _FakeHttpResponse:
        payload = data if data is not None else json
        self.post_calls.append((url, payload, kwargs))
        if self._post_handler:
            return self._post_handler(url, payload, **kwargs)
        return _FakeHttpResponse(200, "OK")


class TestRealInventoryAndPlatforms(unittest.IsolatedAsyncioTestCase):
    """Verify all 10 devices in the synthetic inventory integrate cleanly."""

    def setUp(self) -> None:
        self.devices = build_synthetic_ten_device_inventory()

    def test_all_ten_devices_classified(self) -> None:
        self.assertEqual(len(self.devices), 10)
        ir_devs = [d for d in self.devices if is_ir_blaster(d)]
        sw_devs = [d for d in self.devices if d.get("switches")]
        self.assertEqual(len(ir_devs), 1)
        self.assertEqual(len(sw_devs), 9)
        self.assertEqual(ir_devs[0]["kd_id"], "02aa00000008")
        self.assertEqual(ir_devs[0]["name"], "IR blaster")
        self.assertEqual(ir_devs[0]["local_ip"], "192.0.2.108")
        self.assertEqual(ir_devs[0]["switches"], [])
        ir_remotes = ir_devs[0].get("ir_remotes", [])
        self.assertEqual(len(ir_remotes), 3)
        self.assertEqual(
            [(r["name"], r["type"], r["brand"]) for r in ir_remotes],
            [
                ("Denon Speaker", "AV Receiver", "DENON"),
                ("Ac", "Air Conditioner", "MITSUBISHI"),
                ("Projector", "Projector", "EPSON"),
            ],
        )
        self.assertEqual(
            [str(p) for p in PLATFORMS],
            ["light", "fan", "switch", "remote", "climate"],
        )

        counts = {"light": 0, "fan": 0, "switch": 0}
        for dev in sw_devs:
            for sw in dev["switches"]:
                counts[classify_switch(dev, sw)] += 1
        self.assertEqual(counts, {"light": 10, "fan": 3, "switch": 2})

    async def test_all_ten_devices_polled_and_produce_entities(self) -> None:
        def _get_handler(url: str, **kwargs: Any) -> _FakeHttpResponse:
            if "192.0.2.108" in url:
                # IR_BLASTER responding HTTP 200 with empty JSON {} (no "relays" key)
                return _FakeHttpResponse(200, "{}")
            return _FakeHttpResponse(200, '{"relays":[1,0,1],"dimmer":"80"}')

        session = _FakeSession(get_handler=_get_handler)
        client = SynxgenLocalClient(session)  # type: ignore[arg-type]
        hass = HomeAssistant()

        with patch(
            "custom_components.synxgen.api.read_arp_table",
            return_value={},
        ):
            coordinator = SynxgenDataUpdateCoordinator(hass, client, copy.deepcopy(self.devices))
            await coordinator.async_refresh()

        # Verify ALL 10 devices (including IR_BLASTER with switches=[]) are online
        self.assertEqual(len(coordinator.data), 10)
        for dev in self.devices:
            kd_id = dev["kd_id"]
            self.assertTrue(
                coordinator.data[kd_id]["online"],
                f"Device {kd_id} ({dev['name']}) should be online",
            )
        self.assertEqual(coordinator.data["02aa00000008"]["relays"], [])

        entry = ConfigEntry(entry_id="entry_1")
        hass.data[DOMAIN] = {entry.entry_id: coordinator}

        lights: list[Any] = []
        fans: list[Any] = []
        switches: list[Any] = []
        remotes: list[Any] = []
        climates: list[Any] = []
        await async_setup_light(hass, entry, lights.extend)
        await async_setup_fan(hass, entry, fans.extend)
        await async_setup_switch(hass, entry, switches.extend)
        await async_setup_remote(hass, entry, remotes.extend)
        await async_setup_climate(hass, entry, climates.extend)

        created_entities = lights + fans + switches + remotes + climates
        self.assertEqual(len(lights), 10)
        self.assertEqual(len(fans), 3)
        self.assertEqual(len(switches), 2)
        self.assertEqual(len(remotes), 3)  # 1 blaster remote + 2 appliance remotes
        self.assertEqual(len(climates), 1)  # 1 Mitsubishi AC climate entity
        # 10 lights + 3 fans + 2 switches + 1 blaster remote + 2 appliance remotes + 1 AC climate = 19 entities
        self.assertEqual(len(created_entities), 19)

        # Unused switches are disabled by default; normal switches, lights, and fans are enabled by default
        for sw_ent in switches:
            self.assertIsInstance(sw_ent, SynxgenSwitch)
            self.assertIn("unused", (sw_ent.name or "").lower())
            self.assertFalse(sw_ent.entity_registry_enabled_default)
        for light_ent in lights:
            self.assertTrue(light_ent.entity_registry_enabled_default)
        for fan_ent in fans:
            self.assertTrue(fan_ent.entity_registry_enabled_default)

        normal_switch_ent = SynxgenSwitch(
            coordinator,
            self.devices[0],
            {"id": "sw_normal_1", "name": "Wall Socket", "type": "toggle", "switch_no": 1},
        )
        self.assertTrue(normal_switch_ent.entity_registry_enabled_default)
        unused_switch_ent = SynxgenSwitch(
            coordinator,
            self.devices[0],
            {"id": "sw_unused_1", "name": "UNUSED Relay", "type": "toggle", "switch_no": 2},
        )
        self.assertFalse(unused_switch_ent.entity_registry_enabled_default)

        # Every single one of the 10 devices has >= 1 entity
        covered_kd_ids = {ent._kd_id for ent in created_entities}
        expected_kd_ids = {d["kd_id"] for d in self.devices}
        self.assertEqual(covered_kd_ids, expected_kd_ids)

        blaster_entities = [
            e for e in created_entities if isinstance(e, SynxgenBlasterRemote)
        ]
        self.assertEqual(len(blaster_entities), 1)
        blaster = blaster_entities[0]
        self.assertTrue(blaster.available)
        self.assertEqual(blaster.unique_id, "synxgen_02aa00000008_ir_blaster")
        self.assertEqual(
            blaster.extra_state_attributes["paired_remotes"],
            ["Denon Speaker", "Ac", "Projector"],
        )

        # Send signed local IR command through SynxgenBlasterRemote -> coordinator -> client
        await blaster.async_send_command(["NEC:0x20DF10EF:32"])
        self.assertEqual(len(session.post_calls), 1)
        ir_url, ir_body, ir_kwargs = session.post_calls[0]
        parsed_url = urlparse(ir_url)
        self.assertEqual(parsed_url.netloc, "192.0.2.108")
        self.assertEqual(parsed_url.path, "/custom/ir")
        qs = parse_qs(parsed_url.query)
        apikey = qs["apikey"][0]
        meta1 = qs["meta1"][0]
        meta = qs["meta"][0]
        self.assertEqual(apikey, "test_apikey_0008")
        expected_meta = hmac.new(
            b"test_secret_0008",
            f"{meta1},{apikey}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        self.assertEqual(meta, expected_meta)
        self.assertEqual(
            ir_body,
            'type=protocol&irdata={"codes":["0x20DF10EF"],"proto":2,"length":32,"repeat":1}',
        )
        self.assertEqual(
            ir_kwargs["headers"]["Content-Type"],
            "application/x-www-form-urlencoded",
        )

        # Verify Denon Speaker and Projector appliance remotes (16 KB state_attributes cap & real decoded_keys)
        app_remotes = {
            e._remote["name"]: e
            for e in remotes
            if isinstance(e, SynxgenApplianceRemote)
        }
        self.assertEqual(set(app_remotes.keys()), {"Denon Speaker", "Projector"})

        denon_ent = app_remotes["Denon Speaker"]
        denon_attrs = denon_ent.extra_state_attributes
        self.assertEqual(denon_attrs["total_buttons"], 573)
        self.assertEqual(len(denon_attrs["available_buttons"]), 100)
        self.assertLess(len(json.dumps(denon_attrs).encode("utf-8")), 16384)
        for common_btn in (
            "POWER ON",
            "POWER OFF",
            "VOLUME UP",
            "VOLUME DOWN",
            "MUTE",
            "UP",
            "DOWN",
            "LEFT",
            "RIGHT",
            "ENTER",
        ):
            self.assertIn(common_btn, denon_attrs["available_buttons"])

        await denon_ent.async_turn_on()
        denon_post_body = session.post_calls[-1][1]
        self.assertTrue(
            denon_post_body.startswith(
                "type=ircustom&rawlen=64&rawStr=01:0064:000:064:39:262,788,"
            ),
            denon_post_body,
        )

        proj_ent = app_remotes["Projector"]
        proj_attrs = proj_ent.extra_state_attributes
        self.assertEqual(proj_attrs["total_buttons"], 24)
        self.assertEqual(len(proj_attrs["available_buttons"]), 24)
        await proj_ent.async_turn_on()
        proj_post_body = session.post_calls[-1][1]
        self.assertTrue(
            proj_post_body.startswith(
                "type=ircustom&rawlen=68&rawStr=02:0068:000:068:39:9019,4496,"
            ),
            proj_post_body,
        )

        # Verify Mitsubishi AC climate entity (proto 135 & "HIGH" -> "HI" fan speed alias)
        ac_ent: SynxgenIrClimate = climates[0]
        self.assertNotIn("_attr_temperature_unit", SynxgenIrClimate.__dict__)
        self.assertNotIn("target_temperature", SynxgenIrClimate.__dict__)
        self.assertEqual(ac_ent._attr_native_temperature_unit, UnitOfTemperature.CELSIUS)
        self.assertEqual(ac_ent.native_temperature_unit, UnitOfTemperature.CELSIUS)
        self.assertEqual(ac_ent.temperature_unit, UnitOfTemperature.CELSIUS)
        self.assertEqual(ac_ent.native_target_temperature, 24.0)
        self.assertEqual(ac_ent.target_temperature, 24.0)
        self.assertEqual(ac_ent.target_temperature_step, 1.0)
        self.assertEqual(ac_ent.min_temp, 17.0)
        self.assertEqual(ac_ent.max_temp, 30.0)
        self.assertEqual(ac_ent.fan_modes, ["LOW", "MID", "HI"])

        # Verify DeviceInfo omits deprecated via_device and device_registry has via_device_id
        self.assertNotIn("via_device", denon_ent.device_info)
        self.assertNotIn("via_device", proj_ent.device_info)
        self.assertNotIn("via_device", ac_ent.device_info)
        dev_reg = dr.async_get(hass)
        parent_dev = dev_reg.async_get_device(identifiers={(DOMAIN, "02aa00000008")})
        self.assertIsNotNone(parent_dev)
        assert parent_dev is not None
        self.assertIsNone(parent_dev.via_device_id)
        for child_ent in (denon_ent, proj_ent, ac_ent):
            child_dev = dev_reg.async_get_device(
                identifiers=child_ent.device_info["identifiers"]
            )
            self.assertIsNotNone(child_dev)
            assert child_dev is not None
            self.assertEqual(child_dev.via_device_id, parent_dev.id)

        await ac_ent.async_set_hvac_mode(HVACMode.COOL)
        await ac_ent.async_set_fan_mode("HIGH")
        self.assertEqual(ac_ent.fan_mode, "HI")
        await ac_ent.async_set_fan_mode("MED")
        self.assertEqual(ac_ent.fan_mode, "MID")
        await ac_ent.async_set_fan_mode("HI")
        self.assertEqual(
            session.post_calls[-1][1],
            'type=protocol&irdata={"proto":135,"t":24,"f":"HI","p":"ON","m":"COOL","pAc":1,"codes":["x"]}',
        )

    async def test_projector_remote_turn_off_double_send_vs_denon_single_send(self) -> None:
        self.assertTrue(_is_projector_remote({"type": "Projector", "name": "Epson"}))
        self.assertTrue(_is_projector_remote({"type": "Display", "name": "Hall Projector"}))
        self.assertTrue(_is_projector_remote({"type": "PROJECTOR", "name": None}))
        self.assertFalse(_is_projector_remote({"type": "AV Receiver", "name": "Denon Speaker"}))
        self.assertFalse(_is_projector_remote({"type": "TV", "name": "Hall TV"}))
        self.assertFalse(_is_projector_remote({}))

        post_statuses: list[int] = []

        def _post_handler(url: str, payload: Any, **kwargs: Any) -> _FakeHttpResponse:
            status = post_statuses.pop(0) if post_statuses else 200
            return _FakeHttpResponse(status, "OK" if status == 200 else "ERR")

        session = _FakeSession(post_handler=_post_handler)
        client = SynxgenLocalClient(session)  # type: ignore[arg-type]
        hass = HomeAssistant()

        with patch("custom_components.synxgen.api.read_arp_table", return_value={}):
            coordinator = SynxgenDataUpdateCoordinator(
                hass, client, copy.deepcopy(self.devices)
            )
            await coordinator.async_refresh()

        entry = ConfigEntry(entry_id="entry_proj_off")
        hass.data[DOMAIN] = {entry.entry_id: coordinator}
        remotes: list[Any] = []
        await async_setup_remote(hass, entry, remotes.extend)

        app_remotes = {
            e._remote["name"]: e
            for e in remotes
            if isinstance(e, SynxgenApplianceRemote)
        }
        proj_ent = app_remotes["Projector"]
        denon_ent = app_remotes["Denon Speaker"]

        # Projector turn_off transmits POWER OFF twice with 1.2s sleep between calls
        await proj_ent.async_turn_on()
        self.assertTrue(proj_ent.is_on)
        session.post_calls.clear()

        with patch(
            "custom_components.synxgen.remote.asyncio.sleep",
            new_callable=AsyncMock,
        ) as mock_sleep:
            await proj_ent.async_turn_off()

        self.assertFalse(proj_ent.is_on)
        self.assertEqual(len(session.post_calls), 2)
        for ir_url, ir_body, _ in session.post_calls:
            self.assertEqual(urlparse(ir_url).path, "/custom/ir")
            self.assertTrue(ir_body.startswith("type=ircustom&"), ir_body)
        self.assertEqual(session.post_calls[0][1], session.post_calls[1][1])
        mock_sleep.assert_awaited_once_with(1.2)

        # Custom delay_secs override is honored for projector turn_off
        session.post_calls.clear()
        with patch(
            "custom_components.synxgen.remote.asyncio.sleep",
            new_callable=AsyncMock,
        ) as mock_sleep_custom:
            await proj_ent.async_turn_off(delay_secs=0.75)
        self.assertEqual(len(session.post_calls), 2)
        mock_sleep_custom.assert_awaited_once_with(0.75)

        # Denon turn_off remains single-send with no sleep
        await denon_ent.async_turn_on()
        self.assertTrue(denon_ent.is_on)
        session.post_calls.clear()

        with patch(
            "custom_components.synxgen.remote.asyncio.sleep",
            new_callable=AsyncMock,
        ) as mock_sleep_denon:
            await denon_ent.async_turn_off()

        self.assertFalse(denon_ent.is_on)
        self.assertEqual(len(session.post_calls), 1)
        self.assertEqual(urlparse(session.post_calls[0][0]).path, "/custom/ir")
        self.assertTrue(session.post_calls[0][1].startswith("type=ircustom&"))
        mock_sleep_denon.assert_not_awaited()

        # Failure on first transmission raises immediately without sleeping or second send
        await proj_ent.async_turn_on()
        self.assertTrue(proj_ent.is_on)
        session.post_calls.clear()
        post_statuses[:] = [500]
        with patch(
            "custom_components.synxgen.remote.asyncio.sleep",
            new_callable=AsyncMock,
        ) as mock_sleep_fail1:
            with self.assertRaises(HomeAssistantError):
                await proj_ent.async_turn_off()
        self.assertTrue(proj_ent.is_on)
        self.assertEqual(len(session.post_calls), 1)
        mock_sleep_fail1.assert_not_awaited()

        # Failure on second transmission raises after sleep and keeps is_on True
        session.post_calls.clear()
        post_statuses[:] = [200, 500]
        with patch(
            "custom_components.synxgen.remote.asyncio.sleep",
            new_callable=AsyncMock,
        ) as mock_sleep_fail2:
            with self.assertRaises(HomeAssistantError):
                await proj_ent.async_turn_off()
        self.assertTrue(proj_ent.is_on)
        self.assertEqual(len(session.post_calls), 2)
        mock_sleep_fail2.assert_awaited_once_with(1.2)

        # Repeated remote.send_command (num_repeats=2, delay_secs=1.2) for projector POWER OFF
        session.post_calls.clear()
        post_statuses.clear()
        with patch(
            "custom_components.synxgen.remote.asyncio.sleep",
            new_callable=AsyncMock,
        ) as mock_sleep_cmd:
            await proj_ent.async_send_command(
                ["POWER OFF"], num_repeats=2, delay_secs=1.2
            )
        self.assertFalse(proj_ent.is_on)
        self.assertEqual(len(session.post_calls), 2)
        for ir_url, ir_body, _ in session.post_calls:
            self.assertEqual(urlparse(ir_url).path, "/custom/ir")
            self.assertTrue(ir_body.startswith("type=ircustom&"), ir_body)
        mock_sleep_cmd.assert_awaited_once_with(1.2)


class TestSelfHealingAndPairedEntities(unittest.IsolatedAsyncioTestCase):
    """Test self-healing IP eviction, appliance remotes, climate entities, cloud sync, and entry lifecycle."""

    async def test_self_healing_ip_eviction_and_plain_text_status(self) -> None:
        arp_state = {"02aa00000008": "192.0.2.201"}

        def _get_handler(url: str, **kwargs: Any) -> _FakeHttpResponse:
            if "192.0.2.201" in url:
                raise OSError("Host unreachable")
            return _FakeHttpResponse(200, "OK")

        session = _FakeSession(get_handler=_get_handler)
        client = SynxgenLocalClient(session)  # type: ignore[arg-type]
        dev = {
            "name": "IR blaster",
            "device_type": "IR_BLASTER",
            "kd_id": "02aa00000008",
            "mac": "02aa00000008",
            "local_ip": "Unknown",
            "wifi_local_name": "ir_blaster_02aa00000008.local",
            "apikey": "test_apikey_0001",
            "apiSecret": "test_secret_0001",
            "switches": [],
        }

        with patch(
            "custom_components.synxgen.api.read_arp_table",
            side_effect=lambda: dict(arp_state),
        ), patch("socket.gethostbyname", side_effect=OSError("no mdns")):
            res1 = await client.async_get_status(dev)
            self.assertIsNone(res1)
            self.assertNotIn("02aa00000008", client._resolved_ips)

            # DHCP reassigns IP in ARP table
            arp_state["02aa00000008"] = "192.0.2.202"
            res2 = await client.async_get_status(dev)
            self.assertEqual(res2, {"raw": "OK"})
            self.assertEqual(client._resolved_ips["02aa00000008"], "192.0.2.202")

    async def test_paired_appliance_remote_and_climate_entities(self) -> None:
        session = _FakeSession()
        client = SynxgenLocalClient(session)  # type: ignore[arg-type]
        hass = HomeAssistant()
        dev = {
            "room": "Hall",
            "name": "IR blaster",
            "device_type": "IR_BLASTER",
            "kd_id": "02aa00000008",
            "mac": "02aa00000008",
            "local_ip": "192.0.2.250",
            "apikey": "test_apikey_0001",
            "apiSecret": "test_secret_0001",
            "switches": [],
            "ir_remotes": [
                {
                    "id": "tv_app_1",
                    "name": "Hall TV",
                    "type": "TV",
                    "brand": "LG",
                    "codeset": {
                        "type": 1,
                        "protocol": "NEC",
                        "len": 32,
                        "rpt_cnt": 1,
                        "keys": [
                            {
                                "POWER ON": "0x20DF23DC",
                                "POWER OFF": "0x20DFA35C",
                                "MUTE": "0x20DF906F",
                            }
                        ],
                    },
                    "extra_keys": {"INPUT": "0x20DFD02F"},
                },
                {
                    "id": "ac_app_1",
                    "name": "Hall AC",
                    "type": "Air Conditioner",
                    "brand": "Daikin",
                    "codeset": {
                        "type": 3,
                        "is_ac": True,
                        "protocol": "COOLIX",
                        "constraints": {
                            "min_temp": 18,
                            "max_temp": 28,
                            "modes": ["COOL", "DRY", "FAN", "HEAT", "AUTO"],
                            "fan_speeds": ["AUTO", "LOW", "MID", "HIGH"],
                        },
                    },
                },
            ],
        }

        coordinator = SynxgenDataUpdateCoordinator(hass, client, [dev])
        await coordinator.async_refresh()
        entry = ConfigEntry(entry_id="entry_2")
        hass.data[DOMAIN] = {entry.entry_id: coordinator}

        remotes: list[Any] = []
        climates: list[Any] = []
        # Setup climate BEFORE remote to prove parent blaster creation & via_device_id work in any order
        await async_setup_climate(hass, entry, climates.extend)
        await async_setup_remote(hass, entry, remotes.extend)

        self.assertEqual(len(remotes), 2)  # SynxgenBlasterRemote + SynxgenApplianceRemote
        self.assertEqual(len(climates), 1)  # SynxgenIrClimate

        app_remote = next(r for r in remotes if isinstance(r, SynxgenApplianceRemote))
        self.assertNotIn("via_device", app_remote.device_info)
        await app_remote.async_turn_on()
        self.assertTrue(app_remote.is_on)
        await app_remote.async_send_command(["INPUT"])
        await app_remote.async_turn_off()
        self.assertFalse(app_remote.is_on)
        self.assertEqual(len(session.post_calls), 3)
        self.assertIn("0x20DF23DC", session.post_calls[0][1])
        self.assertIn("0x20DFD02F", session.post_calls[1][1])
        self.assertIn("0x20DFA35C", session.post_calls[2][1])

        ac_ent: SynxgenIrClimate = climates[0]
        self.assertNotIn("via_device", ac_ent.device_info)
        self.assertEqual(ac_ent._attr_native_temperature_unit, UnitOfTemperature.CELSIUS)
        self.assertEqual(ac_ent.temperature_unit, UnitOfTemperature.CELSIUS)
        self.assertEqual(ac_ent.min_temp, 18.0)
        self.assertEqual(ac_ent.max_temp, 28.0)
        self.assertIn(HVACMode.COOL, ac_ent.hvac_modes)
        self.assertIn(HVACMode.FAN_ONLY, ac_ent.hvac_modes)

        dev_reg = dr.async_get(hass)
        parent_entry = dev_reg.async_get_device(identifiers={(DOMAIN, "02aa00000008")})
        tv_entry = dev_reg.async_get_device(
            identifiers={(DOMAIN, "02aa00000008_ir_tv_app_1")}
        )
        ac_entry = dev_reg.async_get_device(
            identifiers={(DOMAIN, "02aa00000008_ir_ac_app_1")}
        )
        self.assertIsNotNone(parent_entry)
        self.assertIsNotNone(tv_entry)
        self.assertIsNotNone(ac_entry)
        assert parent_entry is not None and tv_entry is not None and ac_entry is not None
        self.assertEqual(tv_entry.via_device_id, parent_entry.id)
        self.assertEqual(ac_entry.via_device_id, parent_entry.id)
        self.assertEqual(tv_entry.suggested_area, "Hall")
        self.assertEqual(ac_entry.suggested_area, "Hall")

        await ac_ent.async_set_hvac_mode(HVACMode.COOL)
        await ac_ent.async_set_temperature(temperature=22)
        self.assertEqual(ac_ent.native_target_temperature, 22.0)
        self.assertEqual(ac_ent.target_temperature, 22.0)
        await ac_ent.async_set_fan_mode("HI")  # alias "HI" -> "HIGH"
        self.assertEqual(ac_ent.fan_mode, "HIGH")
        await ac_ent.async_turn_off()
        self.assertEqual(ac_ent.hvac_mode, HVACMode.OFF)
        self.assertEqual(
            session.post_calls[-2][1],
            'type=protocol&irdata={"proto":101,"t":22,"f":"HIGH","p":"ON","m":"COOL","pAc":1,"codes":["x"]}',
        )
        self.assertEqual(
            session.post_calls[-1][1],
            'type=protocol&irdata={"proto":101,"t":22,"f":"HIGH","p":"OFF","m":"COOL","pAc":1,"codes":["x"]}',
        )

    async def test_cloud_sync_fetches_ips_standalone_blaster_and_ir_remotes(self) -> None:
        def _get_handler(url: str, **kwargs: Any) -> _FakeHttpResponse:
            if "/homes/myhomes" in url:
                return _FakeHttpResponse(200, json.dumps([{"_id": "home1"}]))
            if "/userdevices/get_ips" in url:
                return _FakeHttpResponse(
                    200,
                    json.dumps({"ir_blaster_02aa00000008.local": "192.0.2.244"}),
                )
            if "/rooms/myrooms" in url:
                return _FakeHttpResponse(
                    200, json.dumps({"rooms": [{"_id": "room1", "name": "Hall"}]})
                )
            if "/userdevices/mydevices" in url:
                return _FakeHttpResponse(
                    200,
                    json.dumps(
                        {
                            "rooms": [
                                {
                                    "room_id": {"_id": "room1", "name": "Hall"},
                                    "devices": [
                                        {
                                            "_id": "ud_ir_1",
                                            "kd_id": "02aa00000008",
                                            "device_name": "IR blaster",
                                            "device_type": "IR_BLASTER",
                                            "wifi_local_name": "ir_blaster_02aa00000008.local",
                                            "apikey": "test_apikey_0001",
                                            "apiSecret": "test_secret_0001",
                                        }
                                    ],
                                }
                            ]
                        }
                    ),
                )
            if "/userdevices/byroom" in url:
                # Simulate standalone IR blaster omitted from byroom devicesInfo
                return _FakeHttpResponse(
                    200, json.dumps({"devicesInfo": {}, "switchAppliances": []})
                )
            if "/ir_appliances/myapps" in url:
                return _FakeHttpResponse(
                    200,
                    json.dumps(
                        {
                            "appliances": [
                                {
                                    "_id": "remote_u_h_appac1",
                                    "name": "Hall AC",
                                    "type": "Air Conditioner",
                                    "brand": "Voltas",
                                    "remote_codeset": "cs_ac_1",
                                    "paired_ud": {"_id": "ud_ir_1", "kd_id": "02aa00000008"},
                                    "room_id": {"_id": "room1"},
                                }
                            ]
                        }
                    ),
                )
            if "/codesets/ac?id=cs_ac_1" in url:
                return _FakeHttpResponse(
                    200,
                    json.dumps([{"type": 3, "is_ac": True, "protocol": "COOLIX"}]),
                )
            if "/ir_appliances/extra_keys?id=appac1" in url:
                return _FakeHttpResponse(200, json.dumps({"TURBO": "0x11"}))
            return _FakeHttpResponse(404, "{}")

        def _post_handler(url: str, payload: Any, **kwargs: Any) -> _FakeHttpResponse:
            return _FakeHttpResponse(200, json.dumps({"token": "tok_test"}))

        session = _FakeSession(get_handler=_get_handler, post_handler=_post_handler)
        with patch("custom_components.synxgen.api.read_arp_table", return_value={}), patch(
            "custom_components.synxgen.api.load_bundled_devices", return_value=[]
        ):
            inv = await async_sync_from_cloud(session, "9876543210", "synthetic_cred")  # type: ignore[arg-type]

        self.assertEqual(len(inv), 1)
        self.assertEqual(inv[0]["kd_id"], "02aa00000008")
        self.assertEqual(inv[0]["local_ip"], "192.0.2.244")
        self.assertEqual(len(inv[0]["ir_remotes"]), 1)
        self.assertEqual(inv[0]["ir_remotes"][0]["name"], "Hall AC")
        self.assertEqual(inv[0]["ir_remotes"][0]["codeset"]["protocol"], "COOLIX")

    async def test_setup_entry_local_file_prefers_fresh_bundled_devices(self) -> None:
        stale_devices = [
            {
                "room": "Hall",
                "name": "IR blaster",
                "device_type": "IR_BLASTER",
                "kd_id": "02aa00000008",
                "mac": "02aa00000008",
                "local_ip": "192.0.2.108",
                "apikey": "test_apikey_0001",
                "apiSecret": "test_secret_0001",
                "switches": [],
                "ir_remotes": [],
            }
        ]
        fresh_devices = [
            {
                "room": "Hall",
                "name": "IR blaster",
                "device_type": "IR_BLASTER",
                "kd_id": "02aa00000008",
                "mac": "02aa00000008",
                "local_ip": "192.0.2.108",
                "apikey": "test_apikey_0001",
                "apiSecret": "test_secret_0001",
                "switches": [],
                "ir_remotes": [
                    {
                        "id": "proj_1",
                        "name": "Projector",
                        "type": "Projector",
                        "brand": "EPSON",
                        "codeset": {"type": 1, "protocol": "NEC", "len": 32, "keys": [{}]},
                    }
                ],
            },
            {
                "room": "Bedroom",
                "name": "Bedroom Switch",
                "device_type": "SWITCH",
                "kd_id": "aabbccddeeff",
                "mac": "aabbccddeeff",
                "local_ip": "192.0.2.199",
                "apikey": "test_apikey_0002",
                "apiSecret": "test_secret_0002",
                "switches": [{"no": 1, "name": "Main Light", "type": "toggle"}],
            },
        ]

        session = _FakeSession()
        hass = HomeAssistant()
        entry_local = ConfigEntry(
            entry_id="entry_local_mode",
            data={"setup_mode": "local_file", "devices": copy.deepcopy(stale_devices)},
        )

        with patch.object(
            synxgen_init, "load_bundled_devices", return_value=copy.deepcopy(fresh_devices)
        ) as mock_bundled, patch.object(
            synxgen_init, "async_get_clientsession", return_value=session
        ), patch(
            "custom_components.synxgen.api.read_arp_table", return_value={}
        ):
            ok = await synxgen_init.async_setup_entry(hass, entry_local)

        self.assertTrue(ok)
        mock_bundled.assert_called_once()
        coordinator = hass.data[DOMAIN]["entry_local_mode"]
        self.assertEqual(len(coordinator.devices), 2)
        self.assertEqual(coordinator.devices, fresh_devices)
        self.assertEqual(len(coordinator.devices[0]["ir_remotes"]), 1)

        # Fallback to entry.data["devices"] when bundled devices list is empty
        entry_fallback = ConfigEntry(
            entry_id="entry_local_fallback",
            data={"setup_mode": "local_file", "devices": copy.deepcopy(stale_devices)},
        )
        with patch.object(
            synxgen_init, "load_bundled_devices", return_value=[]
        ), patch.object(
            synxgen_init, "async_get_clientsession", return_value=session
        ), patch(
            "custom_components.synxgen.api.read_arp_table", return_value={}
        ):
            ok_fb = await synxgen_init.async_setup_entry(hass, entry_fallback)

        self.assertTrue(ok_fb)
        self.assertEqual(hass.data[DOMAIN]["entry_local_fallback"].devices, stale_devices)

        # Cloud sync mode continues preferring entry.data["devices"]
        entry_cloud = ConfigEntry(
            entry_id="entry_cloud_mode",
            data={"setup_mode": "cloud_sync", "devices": copy.deepcopy(stale_devices)},
        )
        with patch.object(
            synxgen_init, "load_bundled_devices", return_value=copy.deepcopy(fresh_devices)
        ) as mock_bundled_cloud, patch.object(
            synxgen_init, "async_get_clientsession", return_value=session
        ), patch(
            "custom_components.synxgen.api.read_arp_table", return_value={}
        ):
            ok_cloud = await synxgen_init.async_setup_entry(hass, entry_cloud)

        self.assertTrue(ok_cloud)
        mock_bundled_cloud.assert_not_called()
        self.assertEqual(hass.data[DOMAIN]["entry_cloud_mode"].devices, stale_devices)

    async def test_async_unload_entry_and_reload_entry(self) -> None:
        session = _FakeSession()
        hass = HomeAssistant()
        entry = ConfigEntry(
            entry_id="entry_unload_test",
            data={CONF_MODE: MODE_LOCAL_FILE, CONF_SCAN_INTERVAL: DEFAULT_SCAN_INTERVAL},
        )

        with patch.object(
            synxgen_init,
            "load_bundled_devices",
            side_effect=build_synthetic_ten_device_inventory,
        ), patch.object(
            synxgen_init, "async_get_clientsession", return_value=session
        ), patch(
            "custom_components.synxgen.api.read_arp_table", return_value={}
        ):
            setup_ok = await synxgen_init.async_setup_entry(hass, entry)

        self.assertTrue(setup_ok)
        self.assertIn(entry.entry_id, hass.data[DOMAIN])
        self.assertEqual(len(hass.config_entries.forwarded_platforms), 1)
        self.assertEqual(hass.config_entries.forwarded_platforms[0][1], PLATFORMS)

        # Failed platform unload preserves coordinator data
        with patch.object(
            hass.config_entries,
            "async_unload_platforms",
            new_callable=AsyncMock,
            return_value=False,
        ) as mock_unload_fail:
            unloaded_fail = await synxgen_init.async_unload_entry(hass, entry)
        self.assertFalse(unloaded_fail)
        mock_unload_fail.assert_awaited_once_with(entry, PLATFORMS)
        self.assertIn(entry.entry_id, hass.data[DOMAIN])

        # Successful platform unload removes entry coordinator cleanly
        with patch.object(
            hass.config_entries,
            "async_unload_platforms",
            new_callable=AsyncMock,
            return_value=True,
        ) as mock_unload_ok:
            unloaded_ok = await synxgen_init.async_unload_entry(hass, entry)
        self.assertTrue(unloaded_ok)
        mock_unload_ok.assert_awaited_once_with(entry, PLATFORMS)
        self.assertNotIn(entry.entry_id, hass.data[DOMAIN])

        # async_reload_entry forwards to hass.config_entries.async_reload
        with patch.object(
            hass.config_entries, "async_reload", new_callable=AsyncMock
        ) as mock_reload:
            await synxgen_init.async_reload_entry(hass, entry)
        mock_reload.assert_awaited_once_with(entry.entry_id)


class TestCliAndMqttBridge(unittest.TestCase):
    """Test synxgen_ctl.py, synxgen_sync.py, synxgen_bridge.py, and install_haos.py."""

    def test_ctl_list_status_and_ir_transmit(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            inv_file = os.path.join(tmpdir, "synthetic_devices.json")
            with open(inv_file, "w", encoding="utf-8") as fp:
                json.dump(build_synthetic_ten_device_inventory(), fp)

            with patch.object(synxgen_ctl, "DEVICES_FILE", inv_file):
                buf = io.StringIO()
                with patch.object(sys, "argv", ["synxgen_ctl.py", "list"]), patch(
                    "sys.stdout", buf
                ):
                    synxgen_ctl.main()
                output = buf.getvalue()
                self.assertIn("IR blaster", output)
                self.assertIn("<IR Blaster>", output)

                captured_reqs: list[Any] = []

                class _MockUrlResp:
                    status = 200

                    def read(self) -> bytes:
                        return b"OK"

                    def __enter__(self) -> _MockUrlResp:
                        return self

                    def __exit__(self, *args: Any) -> None:
                        return None

                def _fake_urlopen(req: Any, timeout: float = 3) -> _MockUrlResp:
                    captured_reqs.append(req)
                    return _MockUrlResp()

                with patch(
                    "synxgen_ctl.read_arp_table",
                    return_value={"02aa00000008": "192.0.2.250"},
                ), patch("urllib.request.urlopen", side_effect=_fake_urlopen):
                    buf_ir = io.StringIO()
                    with patch.object(
                        sys,
                        "argv",
                        ["synxgen_ctl.py", "ir", "IR blaster", "NEC:0x20DF10EF:32"],
                    ), patch("sys.stdout", buf_ir):
                        synxgen_ctl.main()

                    self.assertEqual(len(captured_reqs), 1)
                    self.assertIn(
                        "http://192.0.2.108/custom/ir?", captured_reqs[0].full_url
                    )
                    self.assertEqual(
                        captured_reqs[0].data.decode("utf-8"),
                        'type=protocol&irdata={"codes":["0x20DF10EF"],"proto":2,"length":32,"repeat":1}',
                    )

    def test_synxgen_sync_helpers_with_temp_files(self) -> None:
        # 1. make_meta produces a 9-digit rolling timestamp and valid HMAC-SHA256 signature
        meta, meta1 = synxgen_sync.make_meta("test_apikey_sync", "test_secret_sync")
        self.assertEqual(len(meta1), 9)
        self.assertTrue(meta1.isdigit(), meta1)
        expected_sig = hmac.new(
            b"test_secret_sync",
            f"{meta1},test_apikey_sync".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        self.assertEqual(meta, expected_sig)

        # 2. load_existing_devices / load_existing_ips operate on temp files only (never real devices.json)
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_out = os.path.join(tmpdir, "out_devices.json")
            tmp_comp = os.path.join(tmpdir, "comp_devices.json")
            with open(tmp_out, "w", encoding="utf-8") as fp:
                json.dump(
                    [
                        {
                            "mac": "AA:BB:CC:DD:EE:01",
                            "kd_id": "aabbccddee01",
                            "name": "Primary Hall",
                            "local_ip": "192.0.2.11",
                        },
                        {
                            "mac": "AA:BB:CC:DD:EE:02",
                            "kd_id": "aabbccddee02",
                            "name": "Unknown IP Device",
                            "local_ip": "Unknown",
                        },
                    ],
                    fp,
                )
            with open(tmp_comp, "w", encoding="utf-8") as fp:
                json.dump(
                    [
                        {
                            "mac": "aabbccddee01",
                            "kd_id": "aabbccddee01",
                            "name": "Stale Duplicate",
                            "local_ip": "192.0.2.99",
                        },
                        {
                            "kd_id": "AA:BB:CC:DD:EE:03",
                            "name": "Component Only",
                            "local_ip": "192.0.2.33",
                        },
                    ],
                    fp,
                )

            with patch.object(synxgen_sync, "OUTPUT_FILE", tmp_out), patch.object(
                synxgen_sync, "COMPONENT_DEVICES_FILE", tmp_comp
            ):
                existing_devs = synxgen_sync.load_existing_devices()
                existing_ips = synxgen_sync.load_existing_ips()

            self.assertEqual(
                set(existing_devs.keys()),
                {"aabbccddee01", "aabbccddee02", "aabbccddee03"},
            )
            self.assertEqual(existing_devs["aabbccddee01"]["name"], "Primary Hall")
            self.assertEqual(
                existing_ips,
                {
                    "aabbccddee01": "192.0.2.11",
                    "aabbccddee03": "192.0.2.33",
                },
            )

        # 3. resolve_local_ip precedence: ARP -> existing -> cloud_ips -> mDNS -> Unknown
        self.assertEqual(
            synxgen_sync.resolve_local_ip(
                "aabbccddee01",
                "sw_aabbccddee01.local",
                arp_map={"aabbccddee01": "192.0.2.1"},
                existing_ips={"aabbccddee01": "192.0.2.2"},
                cloud_ips={"aabbccddee01": "192.0.2.3"},
                kd_id="aabbccddee01",
            ),
            "192.0.2.1",
        )
        self.assertEqual(
            synxgen_sync.resolve_local_ip(
                "aabbccddee01",
                "sw_aabbccddee01.local",
                arp_map={},
                existing_ips={"aabbccddee01": "192.0.2.2"},
                cloud_ips={"aabbccddee01": "192.0.2.3"},
                kd_id="aabbccddee01",
            ),
            "192.0.2.2",
        )
        self.assertEqual(
            synxgen_sync.resolve_local_ip(
                "aabbccddee01",
                "ir_blaster_aabbccddee01.local",
                arp_map={},
                existing_ips={},
                cloud_ips={"ir_blaster_aabbccddee01": "192.0.2.3"},
                kd_id="aabbccddee01",
            ),
            "192.0.2.3",
        )
        with patch("socket.gethostbyname", return_value="192.0.2.4") as mock_mdns:
            self.assertEqual(
                synxgen_sync.resolve_local_ip(
                    "aabbccddee01",
                    "sw_aabbccddee01.local",
                    arp_map={},
                    existing_ips={},
                    cloud_ips={},
                    kd_id="aabbccddee01",
                ),
                "192.0.2.4",
            )
            mock_mdns.assert_called_once_with("sw_aabbccddee01.local")
        with patch("socket.gethostbyname", side_effect=OSError("no mdns")):
            self.assertEqual(
                synxgen_sync.resolve_local_ip(
                    "aabbccddee01",
                    "sw_aabbccddee01.local",
                    arp_map={},
                    existing_ips={},
                    cloud_ips={},
                    kd_id="aabbccddee01",
                ),
                "Unknown",
            )

    def test_mqtt_bridge_discovery_fan_steps_and_ir_command(self) -> None:
        published: list[tuple[str, str, bool]] = []

        class _FakeMqttClient:
            def publish(self, topic: str, payload: str, retain: bool = False) -> None:
                published.append((topic, payload, retain))

            def subscribe(self, topic: str) -> None:
                pass

        with tempfile.TemporaryDirectory() as tmpdir:
            inv_file = os.path.join(tmpdir, "synthetic_devices.json")
            with open(inv_file, "w", encoding="utf-8") as fp:
                json.dump(build_synthetic_ten_device_inventory(), fp)
            bridge = synxgen_bridge.SynxgenBridge(inv_file, "localhost", 1883)
            self.assertTrue(bridge.load_devices())
        bridge.client = _FakeMqttClient()

        with patch(
            "synxgen_bridge.read_arp_table",
            return_value={"02aa00000008": "192.0.2.250"},
        ):
            bridge.publish_discovery()

            topics = {t: p for t, p, _ in published}
            # IR_BLASTER discovery topic registered
            self.assertIn("homeassistant/text/synxgen_02aa00000008_ir/config", topics)
            ir_cfg = json.loads(
                topics["homeassistant/text/synxgen_02aa00000008_ir/config"]
            )
            self.assertEqual(ir_cfg["command_topic"], "synxgen/02aa00000008/ir/set")

            # 5-step fan percentage discovery registered
            fan_cfg = json.loads(
                topics["homeassistant/fan/synxgen_02aa00000001_3/config"]
            )
            self.assertEqual(
                fan_cfg["percentage_command_topic"],
                "synxgen/02aa00000001/3/percentage/set",
            )
            self.assertEqual(fan_cfg["speed_range_max"], 5)

            http_reqs: list[Any] = []

            class _MockResp:
                status = 200

                def read(self) -> bytes:
                    return b'{"status":"ok"}'

                def __enter__(self) -> _MockResp:
                    return self

                def __exit__(self, *args: Any) -> None:
                    return None

            with patch(
                "urllib.request.urlopen",
                side_effect=lambda req, timeout=3: (http_reqs.append(req), _MockResp())[1],
            ):
                # Trigger MQTT IR message with lowercase JSON keys preserved
                msg_ir = types.SimpleNamespace(
                    topic="synxgen/02aa00000008/ir/set",
                    payload=b'{"proto":"NEC","code":"0x20DF10EF","length":32}',
                )
                bridge.on_message(bridge.client, None, msg_ir)
                self.assertEqual(len(http_reqs), 1)
                self.assertIn("/custom/ir?", http_reqs[0].full_url)
                self.assertEqual(
                    http_reqs[0].data.decode("utf-8"),
                    'type=protocol&irdata={"codes":["0x20DF10EF"],"proto":2,"length":32,"repeat":1}',
                )

                # Trigger MQTT 5-step fan speed step 3 (=60%)
                msg_fan = types.SimpleNamespace(
                    topic="synxgen/02aa00000001/3/percentage/set",
                    payload=b"3",
                )
                bridge.on_message(bridge.client, None, msg_fan)
                self.assertIn(
                    b"key=3&value=60&is_dimmer=true",
                    [r.data for r in http_reqs if r.data],
                )

    def test_install_haos_build_tar_excludes_bytecode(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            comp_dir = os.path.join(tmpdir, "synxgen")
            pycache_dir = os.path.join(comp_dir, "__pycache__")
            os.makedirs(pycache_dir)
            with open(os.path.join(comp_dir, "__init__.py"), "w", encoding="utf-8") as fp:
                fp.write("# init\n")
            with open(
                os.path.join(pycache_dir, "__init__.cpython-312.pyc"), "wb"
            ) as fp:
                fp.write(b"\x00\x01")
            with open(os.path.join(comp_dir, "stale.pyc"), "wb") as fp:
                fp.write(b"\x00\x01")
            with open(os.path.join(comp_dir, "stale.pyo"), "wb") as fp:
                fp.write(b"\x00\x01")

            with patch.object(install_haos, "COMP_DIR", comp_dir):
                raw_direct = install_haos.build_tar_gz()
                b64 = install_haos.build_tar_b64()

        raw_tar = base64.b64decode(b64)
        self.assertEqual(raw_tar, raw_direct)
        with tarfile.open(fileobj=io.BytesIO(raw_tar), mode="r:gz") as tar:
            names = tar.getnames()

        self.assertIn("synxgen/__init__.py", names)
        for name in names:
            self.assertNotIn("__pycache__", name)
            self.assertFalse(name.endswith((".pyc", ".pyo")), name)

    def test_install_haos_ensure_configuration_yaml_synxgen(self) -> None:
        fn = install_haos.ensure_configuration_yaml_synxgen

        # Empty / whitespace inputs
        self.assertEqual(fn(""), "synxgen:\n")
        self.assertEqual(fn("   \n  "), "synxgen:\n")
        self.assertEqual(fn("  \r\n"), "synxgen:\r\n")

        # Standard LF inputs
        self.assertEqual(fn("default_config:\n"), "default_config:\n\nsynxgen:\n")
        self.assertEqual(fn("default_config:\n\n"), "default_config:\n\nsynxgen:\n")
        self.assertEqual(fn("default_config:"), "default_config:\n\nsynxgen:\n")

        # CRLF preservation
        self.assertEqual(fn("default_config:\r\n"), "default_config:\r\n\r\nsynxgen:\r\n")
        self.assertEqual(fn("default_config:\r\n\r\n"), "default_config:\r\n\r\nsynxgen:\r\n")

        # Leaves existing frontend: / other blocks completely untouched
        with_frontend = (
            "default_config:\n\n"
            "frontend:\n"
            "  extra_module_url:\n"
            "    - /local/custom.js\n"
        )
        updated_fe = fn(with_frontend)
        self.assertEqual(updated_fe, with_frontend + "\nsynxgen:\n")
        self.assertNotIn("themes:", updated_fe)
        self.assertEqual(fn(updated_fe), updated_fe)

        # Already present (unquoted, single-quoted, double-quoted, with inline comment / value)
        for already in (
            "default_config:\n\nsynxgen:\n",
            "default_config:\n'synxgen':\n",
            'default_config:\n"synxgen": {}\n',
            "synxgen:  # local LAN integration\n",
            "default_config:\r\nsynxgen:\r\n",
        ):
            self.assertEqual(fn(already), already)

        # Commented or indented synxgen: is NOT treated as top-level
        commented = "# synxgen:\ndefault_config:\n"
        self.assertEqual(fn(commented), commented + "\nsynxgen:\n")
        indented = "nested:\n  synxgen: true\n"
        self.assertEqual(fn(indented), indented + "\nsynxgen:\n")

        # CLI argument parser exposes ONLY --verify-only (plus standard -h/--help)
        parser = install_haos.build_arg_parser()
        self.assertEqual(
            set(parser._option_string_actions.keys()),
            {"-h", "--help", "--verify-only"},
        )
        self.assertFalse(parser.parse_args([]).verify_only)
        self.assertTrue(parser.parse_args(["--verify-only"]).verify_only)
        buf_err = io.StringIO()
        with patch("sys.stderr", buf_err), self.assertRaises(SystemExit):
            parser.parse_args(["--unknown-flag"])

        # _ensure_haos_configuration_yaml_synxgen skips write/backup when synxgen: already exists
        with patch.object(
            install_haos,
            "_read_marked_text_from_console",
            return_value="default_config:\n\nsynxgen:\n",
        ), patch.object(
            install_haos,
            "send_and_read",
            side_effect=AssertionError("Should not write when synxgen: already exists"),
        ), patch.object(
            install_haos,
            "_upload_bytes_to_tmp",
            side_effect=AssertionError("Should not upload when synxgen: already exists"),
        ):
            buf_noop = io.StringIO()
            with patch("sys.stdout", buf_noop):
                install_haos._ensure_haos_configuration_yaml_synxgen(101)
            self.assertIn("already defines `synxgen:`", buf_noop.getvalue())

        # _ensure_haos_configuration_yaml_synxgen restores backup on CFG_INSTALLED_SIZE mismatch
        sent_cmds: list[str] = []

        def _fake_send_fail(fd: int, cmd: str, wait: float = 1.0) -> str:
            sent_cmds.append(cmd)
            if "CFG_BAK_" in cmd:
                return "CFG_BAK_OK\n"
            if "CFG_INSTALLED_SIZE=" in cmd:
                return "CFG_INSTALLED_SIZE=1\n"
            return "# "

        with patch.object(
            install_haos,
            "_read_marked_text_from_console",
            return_value="default_config:\n",
        ), patch.object(install_haos, "_upload_bytes_to_tmp"), patch.object(
            install_haos, "send_and_read", side_effect=_fake_send_fail
        ), patch.object(install_haos, "read_available", return_value=""):
            buf_fail = io.StringIO()
            with patch("sys.stdout", buf_fail), self.assertRaises(RuntimeError):
                install_haos._ensure_haos_configuration_yaml_synxgen(101)
        self.assertTrue(
            any(
                "cp -p /mnt/data/supervisor/homeassistant/configuration.yaml.bak" in c
                for c in sent_cmds
            ),
            sent_cmds,
        )

    def test_install_haos_deploy_via_console_virsh_pty_flow(self) -> None:
        import subprocess

        fake_b64 = ("ABCD" * 600) + "XY=="  # 2404 bytes -> 13 * 180 + 64
        with tempfile.TemporaryDirectory() as tmpdir:
            comp_dir = os.path.join(tmpdir, "comp_synxgen")
            os.makedirs(comp_dir)
            synthetic_devices = build_synthetic_ten_device_inventory()
            with open(os.path.join(comp_dir, "devices.json"), "w", encoding="utf-8") as fp:
                json.dump(synthetic_devices, fp)
            expected_ips = [d["local_ip"] for d in synthetic_devices]

            tmp_stage_dir = os.path.join(tmpdir, "tmp_stage")
            os.makedirs(tmp_stage_dir)
            cfg_host_path = os.path.join(tmpdir, "configuration.yaml")
            cfg_bak_host_path = os.path.join(tmpdir, "configuration.yaml.bak")
            orig_cfg_text = "default_config:\n"
            with open(cfg_host_path, "w", encoding="utf-8") as fp:
                fp.write(orig_cfg_text)

            written_bytes: list[bytes] = []
            sleep_calls: list[float] = []
            closed_fds: list[int] = []
            read_queue: list[bytes | None] = [
                b"Connected to domain 'HAOS'\r\nEscape character is ^] (Ctrl + ])\r\n",
            ]

            real_popen = subprocess.Popen
            real_os_write = os.write
            real_os_read = os.read
            real_os_close = os.close

            class _FakePopen:
                def __init__(self, cmd: list[str], **kwargs: Any) -> None:
                    self.cmd = cmd
                    self.kwargs = kwargs
                    self.returncode: int | None = None
                    self.terminated = False

                def poll(self) -> int | None:
                    return self.returncode

                def wait(self, timeout: float | None = None) -> int:
                    self.returncode = 0
                    return 0

                def terminate(self) -> None:
                    self.terminated = True
                    self.returncode = 0

                def kill(self) -> None:
                    self.returncode = -9

            created_procs: list[_FakePopen] = []

            def _fake_popen(cmd: Any, *args: Any, **kwargs: Any) -> Any:
                if cmd == install_haos.VIRSH_CONSOLE_CMD:
                    proc = _FakePopen(cmd, **kwargs)
                    created_procs.append(proc)
                    return proc
                return real_popen(cmd, *args, **kwargs)

            def _rewrite_paths(shell_cmd: str) -> str:
                for tmp_name in ("configuration.yaml.new", "configuration.yaml.b64"):
                    shell_cmd = shell_cmd.replace(
                        f"/tmp/{tmp_name}",
                        os.path.join(tmp_stage_dir, tmp_name),
                    )
                return shell_cmd.replace("/mnt/data/supervisor/homeassistant", tmpdir)

            uploaded_b64: list[str] = []
            boot_check_attempts = 0
            line_buf = bytearray()

            def _fake_write(fd: int, data: bytes) -> int:
                nonlocal boot_check_attempts
                if fd != 101:
                    return real_os_write(fd, data)
                self.assertLessEqual(len(data), 64)
                written_bytes.append(data)
                if data == b"\x1d":
                    return len(data)
                line_buf.extend(data)
                while b"\n" in line_buf:
                    raw_line, _, rest = line_buf.partition(b"\n")
                    line_buf.clear()
                    line_buf.extend(rest)
                    # Real TTY echoes the sent command line back before command output
                    read_queue.append(raw_line.rstrip(b"\r") + b"\r\n")
                    stripped = raw_line.decode("utf-8", errors="replace").strip()
                    self.assertLess(
                        len(stripped),
                        500,
                        f"Command >= 500 chars Busybox ash limit: {stripped!r}",
                    )
                    self.assertLess(
                        len(stripped.encode("utf-8")),
                        500,
                        f"Command >= 500 UTF-8 bytes Busybox ash limit: {stripped!r}",
                    )
                    if stripped in ("", "\x03"):
                        read_queue.append(b"haos login: ")
                    elif stripped == "root":
                        read_queue.append(b"Welcome to Home Assistant OS\r\nha > ")
                    elif stripped == "login":
                        read_queue.append(b"# ")
                    elif stripped == "id":
                        read_queue.append(b"uid=0(root) gid=0(root)\r\n# ")
                    elif (
                        stripped.startswith('printf "%s" "')
                        and ">> /tmp/synxgen.b64" in stripped
                    ):
                        chunk_val = stripped.split('"')[3]
                        uploaded_b64.append(chunk_val)
                        read_queue.append(b"# ")
                    elif 'printf "B64_SIZE=' in stripped:
                        total_len = sum(len(c) for c in uploaded_b64)
                        read_queue.append(None)
                        read_queue.append(f"B64_SIZE={total_len}\r\n# ".encode("utf-8"))
                    elif any(
                        tok in stripped
                        for tok in (
                            "CFG_YAML_",
                            "CFG_BAK_",
                            "CFG_B64_",
                            "CFG_INSTALLED_SIZE=",
                            "/tmp/configuration.yaml.b64",
                        )
                    ):
                        proc_res = subprocess.run(
                            ["/bin/sh", "-c", _rewrite_paths(stripped)],
                            capture_output=True,
                            check=True,
                        )
                        read_queue.append(None)
                        read_queue.append(
                            proc_res.stdout.replace(b"\n", b"\r\n") + b"# "
                        )
                    elif 'printf "HA_RESTART_%s\\n" "CMD_OK"' in stripped:
                        read_queue.append(None)
                        read_queue.append(
                            b"Command completed successfully.\r\nHA_RESTART_CMD_OK\r\n# "
                        )
                    elif 'printf "HA_BOOT_%s\\n" "READY"' in stripped:
                        boot_check_attempts += 1
                        if boot_check_attempts == 1:
                            read_queue.append(b"# ")
                        else:
                            read_queue.append(
                                b"2026-11-21 INFO Setup of domain synxgen took 0.4s\r\nHA_BOOT_READY\r\n# "
                            )
                    elif "ha core info | grep -E" in stripped:
                        read_queue.append(
                            b"version: 2026.11.2\r\nstate: running\r\nboot: true\r\n# "
                        )
                    elif "core.config_entries" in stripped:
                        read_queue.append(
                            b'[{"title":"Synxgen Smart Home (Local LAN)","domain":"synxgen","source":"import"}]\r\n# '
                        )
                    elif "core.area_registry" in stripped:
                        read_queue.append(b'["Hall","Bedroom"]\r\n# ')
                    elif "core.device_registry" in stripped:
                        read_queue.append(
                            b'{"synxgen_device_count":10,"names":["IR blaster (Hall)"],"with_area_id":10,"with_via_device_id":3,"devices":[{"name":"IR blaster (Hall)","area_id":"hall","via_device_id":null}]}\r\n# '
                        )
                    elif "core.entity_registry" in stripped:
                        read_queue.append(
                            b'{"synxgen_entity_count":19,"entity_ids":["remote.ir_blaster"]}\r\n# '
                        )
                    elif "/api/switch" in stripped and stripped.startswith("curl -s -o /dev/null"):
                        ip_match = re.search(r"http://([^/]+)/api/switch", stripped)
                        assert ip_match is not None
                        read_queue.append(f"{ip_match.group(1)}=200\r\n# ".encode("utf-8"))
                    elif 'grep -iE "synxgen|Setup of domain synxgen"' in stripped:
                        read_queue.append(
                            b"2026-11-21 INFO Setup of domain synxgen took 0.4s\r\n# "
                        )
                    elif 'grep -iE "WARNING.*synxgen|ERROR.*synxgen|Traceback"' in stripped:
                        read_queue.append(b"# ")
                    elif 'printf "VERIFY_%s\\n" "DONE"' in stripped:
                        read_queue.append(None)
                        read_queue.append(b"VERIFY_DONE\r\n# ")
                    else:
                        read_queue.append(b"EXTRACT_OK\r\n# ")
                return len(data)

            def _fake_read(fd: int, n: int) -> bytes:
                if fd != 101:
                    return real_os_read(fd, n)
                if read_queue:
                    item = read_queue.pop(0)
                    if item is None:
                        raise BlockingIOError
                    return item
                raise BlockingIOError

            def _fake_close(fd: int) -> None:
                if fd in (101, 102):
                    closed_fds.append(fd)
                    return None
                return real_os_close(fd)

            buf_out = io.StringIO()
            with patch.object(install_haos, "COMP_DIR", comp_dir), patch.object(
                install_haos, "build_tar_gz", return_value=base64.b64decode(fake_b64)
            ), patch.object(install_haos, "build_tar_b64", return_value=fake_b64), patch(
                "http.server.HTTPServer",
                side_effect=OSError("Cannot assign requested address"),
            ), patch(
                "pty.openpty", return_value=(101, 102)
            ), patch(
                "fcntl.fcntl", return_value=0
            ), patch(
                "subprocess.Popen", side_effect=_fake_popen
            ), patch(
                "os.write", side_effect=_fake_write
            ), patch(
                "os.read", side_effect=_fake_read
            ), patch(
                "os.close", side_effect=_fake_close
            ), patch(
                "time.sleep", side_effect=sleep_calls.append
            ), patch(
                "sys.stdout", buf_out
            ):
                install_haos.deploy_via_console()

            self.assertEqual(len(created_procs), 1)
            self.assertEqual(
                created_procs[0].cmd,
                ["virsh", "--connect", "qemu:///system", "console", "HAOS", "--force"],
            )
            self.assertEqual("".join(uploaded_b64), fake_b64)
            self.assertEqual([len(c) for c in uploaded_b64], [180] * 13 + [64])
            self.assertEqual(boot_check_attempts, 2)
            self.assertIn(0.01, sleep_calls)
            self.assertIn(0.12, sleep_calls)
            self.assertGreaterEqual(sleep_calls.count(2.0), 3)

            # configuration.yaml gets ONLY synxgen:, no themes directory or frontend: block
            self.assertFalse(os.path.exists(os.path.join(tmpdir, "themes")))
            with open(cfg_bak_host_path, encoding="utf-8") as fp:
                self.assertEqual(fp.read(), orig_cfg_text)
            with open(cfg_host_path, encoding="utf-8") as fp:
                self.assertEqual(fp.read(), "default_config:\n\nsynxgen:\n")

            all_cmds = b"".join(written_bytes).decode("utf-8", errors="replace")
            self.assertIn(
                "rm -rf /mnt/data/supervisor/homeassistant/custom_components/synxgen",
                all_cmds,
            )
            self.assertNotIn("themes", all_cmds)
            self.assertNotIn("lovelace", all_cmds)
            self.assertNotIn("192.168.", all_cmds)
            self.assertIn('printf "CFG_YAML_%s\\n" "BEGIN"', all_cmds)
            self.assertIn('printf "CFG_YAML_%s\\n" "END"', all_cmds)
            self.assertIn("configuration.yaml.bak", all_cmds)
            self.assertIn('ha core restart && printf "HA_RESTART_%s\\n" "CMD_OK"', all_cmds)
            self.assertIn('printf "HA_BOOT_%s\\n" "READY"', all_cmds)
            self.assertIn('printf "VERIFY_%s\\n" "DONE"', all_cmds)
            self.assertNotIn("HA_RESTART_CMD_OK", all_cmds)
            self.assertNotIn("HA_BOOT_READY", all_cmds)
            self.assertNotIn("VERIFY_DONE", all_cmds)
            self.assertIn('ha core info | grep -E "version:|state:|boot:" || true', all_cmds)
            self.assertIn("/mnt/data/supervisor/homeassistant/.storage/core.config_entries", all_cmds)
            self.assertIn("/mnt/data/supervisor/homeassistant/.storage/core.area_registry", all_cmds)
            self.assertIn("/mnt/data/supervisor/homeassistant/.storage/core.device_registry", all_cmds)
            self.assertIn("/mnt/data/supervisor/homeassistant/.storage/core.entity_registry", all_cmds)
            for ip in expected_ips:
                self.assertIn(
                    f'curl -s -o /dev/null -w "{ip}=%{{http_code}}\\n" --connect-timeout 2 http://{ip}/api/switch || true',
                    all_cmds,
                )
            self.assertIn(
                'ha core logs -n 120 | grep -iE "synxgen|Setup of domain synxgen" || true',
                all_cmds,
            )
            self.assertIn(
                'ha core logs -n 120 | grep -iE "WARNING.*synxgen|ERROR.*synxgen|Traceback" || true',
                all_cmds,
            )
            stdout_text = buf_out.getvalue()
            self.assertIn("VERIFY_DONE", stdout_text)
            self.assertIn("synxgen_entity_count", stdout_text)
            for ip in expected_ips:
                self.assertIn(f"{ip}=200", stdout_text)
            self.assertEqual(written_bytes[-1], b"\x1d")
            self.assertIn(102, closed_fds)
            self.assertIn(101, closed_fds)

    def test_install_haos_deploy_via_console_http_fast_path(self) -> None:
        self.assertEqual(install_haos.HOST_HTTP_IP, "192.168.122.1")
        with tempfile.TemporaryDirectory() as tmpdir:
            comp_dir = os.path.join(tmpdir, "synxgen")
            os.makedirs(comp_dir)
            with open(os.path.join(comp_dir, "__init__.py"), "w", encoding="utf-8") as fp:
                fp.write("# synxgen\n")
            with open(os.path.join(comp_dir, "manifest.json"), "w", encoding="utf-8") as fp:
                fp.write('{"domain":"synxgen"}\n')
            with open(os.path.join(comp_dir, "devices.json"), "w", encoding="utf-8") as fp:
                json.dump(
                    [{"kd_id": "aabbccddee01", "local_ip": "192.0.2.50"}],
                    fp,
                )
            with patch.object(install_haos, "COMP_DIR", comp_dir):
                expected_tar = install_haos.build_tar_gz()
                self._run_http_fast_path_assertions(expected_tar)

    def _run_http_fast_path_assertions(self, expected_tar: bytes) -> None:
        import subprocess
        import urllib.request

        with tempfile.TemporaryDirectory() as ha_dir:
            tmp_stage_dir = os.path.join(ha_dir, "tmp_stage")
            os.makedirs(tmp_stage_dir)
            cfg_host_path = os.path.join(ha_dir, "configuration.yaml")
            cfg_bak_host_path = os.path.join(ha_dir, "configuration.yaml.bak")
            orig_cfg_text = (
                "default_config:\n\n"
                "frontend:\n"
                "  extra_module_url:\n"
                "    - /local/custom.js\n"
            )
            with open(cfg_host_path, "w", encoding="utf-8") as fp:
                fp.write(orig_cfg_text)

            written_bytes: list[bytes] = []
            downloaded_tar: list[bytes] = []
            boot_polls = 0
            read_queue: list[bytes | None] = [
                b"Connected to domain 'HAOS'\r\nEscape character is ^] (Ctrl + ])\r\n",
            ]
            real_popen = subprocess.Popen
            real_os_write = os.write
            real_os_read = os.read
            real_os_close = os.close

            class _FakePopen:
                def __init__(self, cmd: list[str], **kwargs: Any) -> None:
                    self.returncode: int | None = None

                def poll(self) -> int | None:
                    return self.returncode

                def wait(self, timeout: float | None = None) -> int:
                    self.returncode = 0
                    return 0

                def terminate(self) -> None:
                    self.returncode = 0

                def kill(self) -> None:
                    self.returncode = -9

            def _dispatch_popen(cmd: Any, *args: Any, **kwargs: Any) -> Any:
                if cmd == install_haos.VIRSH_CONSOLE_CMD:
                    return _FakePopen(cmd, **kwargs)
                return real_popen(cmd, *args, **kwargs)

            def _rewrite_paths(shell_cmd: str) -> str:
                for tmp_name in ("configuration.yaml.new", "configuration.yaml.b64"):
                    shell_cmd = shell_cmd.replace(
                        f"/tmp/{tmp_name}",
                        os.path.join(tmp_stage_dir, tmp_name),
                    )
                return shell_cmd.replace("/mnt/data/supervisor/homeassistant", ha_dir)

            line_buf = bytearray()

            def _fake_write(fd: int, data: bytes) -> int:
                nonlocal boot_polls
                if fd != 101:
                    return real_os_write(fd, data)
                self.assertLessEqual(len(data), 64)
                written_bytes.append(data)
                if data == b"\x1d":
                    return len(data)
                line_buf.extend(data)
                while b"\n" in line_buf:
                    raw_line, _, rest = line_buf.partition(b"\n")
                    line_buf.clear()
                    line_buf.extend(rest)
                    read_queue.append(raw_line.rstrip(b"\r") + b"\r\n")
                    stripped = raw_line.decode("utf-8", errors="replace").strip()
                    self.assertLess(
                        len(stripped),
                        500,
                        f"Command >= 500 chars Busybox ash limit: {stripped!r}",
                    )
                    self.assertLess(
                        len(stripped.encode("utf-8")),
                        500,
                        f"Command >= 500 UTF-8 bytes Busybox ash limit: {stripped!r}",
                    )
                    if stripped in ("", "\x03"):
                        read_queue.append(b"# ")
                    elif stripped == "id":
                        read_queue.append(b"uid=0(root) gid=0(root)\r\n# ")
                    elif stripped.startswith(
                        "curl -fsSL --connect-timeout 3 http://127.0.0.1:"
                    ):
                        parts = stripped.split()
                        url = parts[4]
                        out_target = _rewrite_paths(parts[6])
                        with urllib.request.urlopen(url, timeout=3) as resp:
                            body = resp.read()
                        if url.endswith("/synxgen.tar.gz"):
                            downloaded_tar.append(body)
                            read_queue.append(None)
                            read_queue.append(
                                f"CURL_SIZE={len(body)}\r\n# ".encode("utf-8")
                            )
                        else:
                            with open(out_target, "wb") as fp:
                                fp.write(body)
                            read_queue.append(None)
                            read_queue.append(
                                f"CFG_CURL_SIZE={len(body)}\r\n# ".encode("utf-8")
                            )
                    elif any(
                        tok in stripped
                        for tok in ("CFG_YAML_", "CFG_BAK_", "CFG_INSTALLED_SIZE=")
                    ):
                        proc_res = subprocess.run(
                            ["/bin/sh", "-c", _rewrite_paths(stripped)],
                            capture_output=True,
                            check=True,
                        )
                        read_queue.append(None)
                        read_queue.append(
                            proc_res.stdout.replace(b"\n", b"\r\n") + b"# "
                        )
                    elif 'printf "HA_RESTART_%s\\n" "CMD_OK"' in stripped:
                        read_queue.append(None)
                        read_queue.append(b"HA_RESTART_CMD_OK\r\n# ")
                    elif 'printf "HA_BOOT_%s\\n" "READY"' in stripped:
                        boot_polls += 1
                        if boot_polls == 1:
                            read_queue.append(b"# ")
                        else:
                            read_queue.append(b"HA_BOOT_READY\r\n# ")
                    elif 'printf "VERIFY_%s\\n" "DONE"' in stripped:
                        read_queue.append(None)
                        read_queue.append(b"VERIFY_DONE\r\n# ")
                    else:
                        read_queue.append(b"OK\r\n# ")
                return len(data)

            def _fake_read(fd: int, n: int) -> bytes:
                if fd != 101:
                    return real_os_read(fd, n)
                if read_queue:
                    item = read_queue.pop(0)
                    if item is None:
                        raise BlockingIOError
                    return item
                raise BlockingIOError

            def _fake_close(fd: int) -> None:
                if fd in (101, 102):
                    return None
                return real_os_close(fd)

            buf_out = io.StringIO()
            with patch.object(install_haos, "HOST_HTTP_IP", "127.0.0.1"), patch(
                "pty.openpty", return_value=(101, 102)
            ), patch("fcntl.fcntl", return_value=0), patch(
                "subprocess.Popen", side_effect=_dispatch_popen
            ), patch(
                "os.write", side_effect=_fake_write
            ), patch(
                "os.read", side_effect=_fake_read
            ), patch(
                "os.close", side_effect=_fake_close
            ), patch(
                "time.sleep", return_value=None
            ), patch(
                "sys.stdout", buf_out
            ):
                install_haos.deploy_via_console()

            self.assertEqual(len(downloaded_tar), 1)
            self.assertEqual(downloaded_tar[0], expected_tar)
            self.assertEqual(boot_polls, 2)
            self.assertFalse(os.path.exists(os.path.join(ha_dir, "themes")))
            with open(cfg_bak_host_path, encoding="utf-8") as fp:
                self.assertEqual(fp.read(), orig_cfg_text)
            with open(cfg_host_path, encoding="utf-8") as fp:
                # Existing frontend: block is untouched; only synxgen: is appended
                self.assertEqual(
                    fp.read(),
                    "default_config:\n\n"
                    "frontend:\n"
                    "  extra_module_url:\n"
                    "    - /local/custom.js\n\n"
                    "synxgen:\n",
                )
            all_cmds = b"".join(written_bytes).decode("utf-8", errors="replace")
            self.assertIn(
                "tar -xzf /tmp/synxgen.tar.gz -C /mnt/data/supervisor/homeassistant/custom_components "
                "&& rm -f /tmp/synxgen.tar.gz",
                all_cmds,
            )
            self.assertNotIn(">> /tmp/synxgen.b64", all_cmds)
            self.assertNotIn(">> /tmp/configuration.yaml.b64", all_cmds)
            self.assertNotIn("themes", all_cmds)
            self.assertIn("VERIFY_DONE", buf_out.getvalue())

    def test_install_haos_deploy_via_console_verify_only(self) -> None:
        import shutil
        import subprocess

        with tempfile.TemporaryDirectory() as tmpdir:
            comp_dir = os.path.join(tmpdir, "comp_synxgen")
            os.makedirs(comp_dir)
            with open(os.path.join(comp_dir, "devices.json"), "w", encoding="utf-8") as fp:
                json.dump(
                    [
                        {"kd_id": "aabbccddee01", "local_ip": "192.0.2.10"},
                        {"kd_id": "aabbccddee02", "local_ip": "192.0.2.20"},
                        {"kd_id": "aabbccddee03", "local_ip": "192.0.2.10"},
                        {"kd_id": "aabbccddee04", "local_ip": "Unknown"},
                    ],
                    fp,
                )

            storage_dir = os.path.join(tmpdir, ".storage")
            os.makedirs(storage_dir)
            with open(
                os.path.join(storage_dir, "core.config_entries"), "w", encoding="utf-8"
            ) as fp:
                json.dump(
                    {
                        "version": 1,
                        "data": {
                            "entries": [
                                {
                                    "entry_id": "entry_synxgen_1",
                                    "domain": "synxgen",
                                    "title": "Synxgen Smart Home (Local LAN)",
                                    "source": "import",
                                    "data": {
                                        "setup_mode": "local_file",
                                        "devices": [
                                            {
                                                "kd_id": "02aa00000008",
                                                "apikey": "test_apikey_0999",
                                                "apiSecret": "test_secret_0999",
                                            }
                                        ],
                                    },
                                }
                            ]
                        },
                    },
                    fp,
                    indent=2,
                )
            with open(
                os.path.join(storage_dir, "core.area_registry"), "w", encoding="utf-8"
            ) as fp:
                json.dump(
                    {
                        "version": 1,
                        "data": {"areas": [{"id": "hall", "name": "Hall"}, {"id": "bed", "name": "Bedroom"}]},
                    },
                    fp,
                    indent=2,
                )
            with open(
                os.path.join(storage_dir, "core.device_registry"), "w", encoding="utf-8"
            ) as fp:
                json.dump(
                    {
                        "version": 1,
                        "data": {
                            "devices": [
                                {
                                    "id": "dev_parent_1",
                                    "identifiers": [["synxgen", "02aa00000008"]],
                                    "name": "IR blaster (Hall)",
                                    "name_by_user": None,
                                    "area_id": "hall",
                                    "via_device_id": None,
                                },
                                {
                                    "id": "dev_child_1",
                                    "identifiers": [["synxgen", "02aa00000008_ir_ac_1"]],
                                    "name": "Hall AC (Hall)",
                                    "name_by_user": None,
                                    "area_id": "hall",
                                    "via_device_id": "dev_parent_1",
                                },
                                {
                                    "id": "dev_sw_1",
                                    "identifiers": [["synxgen", "02aa00000001"]],
                                    "name": "Switchboard (Bedroom)",
                                    "name_by_user": None,
                                    "area_id": "bed",
                                    "via_device_id": None,
                                },
                            ]
                        },
                    },
                    fp,
                    indent=2,
                )
            with open(
                os.path.join(storage_dir, "core.entity_registry"), "w", encoding="utf-8"
            ) as fp:
                json.dump(
                    {
                        "version": 1,
                        "data": {
                            "entities": [
                                {"platform": "synxgen", "entity_id": "remote.ir_blaster_hall"},
                                {"platform": "synxgen", "entity_id": "climate.hall_ac"},
                                {"platform": "synxgen", "entity_id": "light.bedroom_main"},
                                {"platform": "sun", "entity_id": "sun.sun"},
                            ]
                        },
                    },
                    fp,
                    indent=2,
                )

            # Create a fallback PATH directory without jq to test POSIX grep fallback too
            no_jq_bin = os.path.join(tmpdir, "no_jq_bin")
            os.makedirs(no_jq_bin)
            for tool in ("sh", "grep", "printf", "ls"):
                tool_path = shutil.which(tool)
                if tool_path:
                    os.symlink(tool_path, os.path.join(no_jq_bin, tool))

            modes_to_test: list[dict[str, str]] = [{"PATH": no_jq_bin}]
            if shutil.which("jq"):
                modes_to_test.insert(0, {"PATH": os.environ.get("PATH", "/usr/bin:/bin")})

            with patch.object(install_haos, "COMP_DIR", comp_dir):
                for env_override in modes_to_test:
                    # Execute the real generated .storage shell commands via /bin/sh before patching os.*
                    storage_outputs: dict[str, bytes] = {}
                    for verify_cmd, _ in install_haos.build_verify_commands():
                        self.assertNotIn("\n", verify_cmd)
                        self.assertLess(len(verify_cmd), 500)
                        if ".storage/" in verify_cmd:
                            rewritten = verify_cmd.replace(
                                "/mnt/data/supervisor/homeassistant", tmpdir
                            )
                            proc_res = subprocess.run(
                                ["/bin/sh", "-c", rewritten],
                                env=env_override,
                                capture_output=True,
                                text=True,
                                check=True,
                            )
                            storage_outputs[verify_cmd] = (
                                proc_res.stdout.replace("\n", "\r\n").encode("utf-8")
                            )

                    written_bytes: list[bytes] = []
                    read_queue: list[bytes | None] = [
                        b"Connected to domain 'HAOS'\r\nEscape character is ^] (Ctrl + ])\r\n",
                    ]
                    line_buf = bytearray()

                    class _FakePopen:
                        def __init__(self, cmd: list[str], **kwargs: Any) -> None:
                            self.returncode: int | None = None

                        def poll(self) -> int | None:
                            return self.returncode

                        def wait(self, timeout: float | None = None) -> int:
                            self.returncode = 0
                            return 0

                        def terminate(self) -> None:
                            self.returncode = 0

                        def kill(self) -> None:
                            self.returncode = -9

                    def _fake_write(fd: int, data: bytes) -> int:
                        written_bytes.append(data)
                        if data == b"\x1d":
                            return len(data)
                        line_buf.extend(data)
                        while b"\n" in line_buf:
                            raw_line, _, rest = line_buf.partition(b"\n")
                            line_buf.clear()
                            line_buf.extend(rest)
                            read_queue.append(raw_line.rstrip(b"\r") + b"\r\n")
                            stripped = raw_line.decode("utf-8", errors="replace").strip()
                            if stripped in ("", "\x03"):
                                read_queue.append(b"# ")
                            elif stripped == "id":
                                read_queue.append(b"uid=0(root) gid=0(root)\r\n# ")
                            elif stripped.startswith("ha core info"):
                                read_queue.append(b"version: 2026.11.2\r\nstate: running\r\nboot: true\r\n# ")
                            elif stripped.startswith("ha core logs"):
                                read_queue.append(b"2026-11-21 INFO Setup of domain synxgen took 0.3s\r\n# ")
                            elif "http://192.0.2.10/api/switch" in stripped:
                                read_queue.append(b"192.0.2.10=200\r\n# ")
                            elif "http://192.0.2.20/api/switch" in stripped:
                                read_queue.append(b"192.0.2.20=200\r\n# ")
                            elif stripped in storage_outputs:
                                read_queue.append(storage_outputs[stripped] + b"# ")
                            elif 'printf "VERIFY_%s\\n" "DONE"' in stripped:
                                read_queue.append(None)
                                read_queue.append(b"VERIFY_DONE\r\n# ")
                            else:
                                read_queue.append(b"# ")
                        return len(data)

                    def _fake_read(fd: int, n: int) -> bytes:
                        if read_queue:
                            item = read_queue.pop(0)
                            if item is None:
                                raise BlockingIOError
                            return item
                        raise BlockingIOError

                    buf_out = io.StringIO()
                    with patch.object(
                        install_haos,
                        "build_tar_gz",
                        side_effect=AssertionError("build_tar_gz should not run in verify_only mode"),
                    ), patch("pty.openpty", return_value=(101, 102)), patch(
                        "fcntl.fcntl", return_value=0
                    ), patch(
                        "subprocess.Popen", side_effect=_FakePopen
                    ), patch(
                        "os.write", side_effect=_fake_write
                    ), patch(
                        "os.read", side_effect=_fake_read
                    ), patch(
                        "os.close", return_value=None
                    ), patch(
                        "time.sleep", return_value=None
                    ), patch(
                        "sys.stdout", buf_out
                    ):
                        install_haos.main(["--verify-only"])

                    all_cmds = b"".join(written_bytes).decode("utf-8", errors="replace")
                    self.assertNotIn("rm -rf", all_cmds)
                    self.assertNotIn("tar -xzf", all_cmds)
                    self.assertNotIn("ha core restart", all_cmds)
                    self.assertNotIn("configuration.yaml", all_cmds)
                    self.assertNotIn("lovelace", all_cmds)
                    self.assertNotIn("192.168.", all_cmds)
                    self.assertNotIn("Unknown", all_cmds)

                    out_str = buf_out.getvalue()
                    self.assertNotIn("test_apikey_0999", out_str)
                    self.assertNotIn("test_secret_0999", out_str)
                    self.assertIn("Synxgen Smart Home (Local LAN)", out_str)
                    self.assertIn("import", out_str)
                    self.assertIn("Hall", out_str)
                    self.assertIn("Bedroom", out_str)
                    self.assertRegex(out_str, r'"?synxgen_device_count"?[:=]3')
                    self.assertIn("IR blaster (Hall)", out_str)
                    self.assertIn("Hall AC (Hall)", out_str)
                    self.assertIn("Switchboard (Bedroom)", out_str)
                    self.assertIn("dev_parent_1", out_str)
                    self.assertIn("192.0.2.10=200", out_str)
                    self.assertIn("192.0.2.20=200", out_str)
                    self.assertRegex(out_str, r'"?synxgen_entity_count"?[:=]3')
                    self.assertIn("remote.ir_blaster_hall", out_str)
                    self.assertIn("climate.hall_ac", out_str)
                    self.assertIn("light.bedroom_main", out_str)
                    self.assertIn("VERIFY_DONE", out_str)
                    self.assertIn("[+] Verification complete!", out_str)

    def test_install_haos_connect_root_shell_ctrl_c_resets_ash_continuation_prompt(self) -> None:
        written_bytes: list[bytes] = []
        read_queue: list[bytes | None] = [
            b"Connected to domain 'HAOS'\r\nEscape character is ^] (Ctrl + ])\r\n",
        ]
        in_quote_continuation = True
        line_buf = bytearray()

        class _FakePopen:
            def __init__(self, cmd: list[str], **kwargs: Any) -> None:
                self.returncode: int | None = None

            def poll(self) -> int | None:
                return self.returncode

            def wait(self, timeout: float | None = None) -> int:
                self.returncode = 0
                return 0

            def terminate(self) -> None:
                self.returncode = 0

            def kill(self) -> None:
                self.returncode = -9

        def _fake_write(fd: int, data: bytes) -> int:
            nonlocal in_quote_continuation
            self.assertEqual(fd, 101)
            self.assertLessEqual(len(data), 64)
            written_bytes.append(data)
            if data == b"\x1d":
                return len(data)
            line_buf.extend(data)
            while b"\n" in line_buf:
                raw_line, _, rest = line_buf.partition(b"\n")
                line_buf.clear()
                line_buf.extend(rest)
                if b"\x03" in raw_line:
                    # Busybox ash aborts `>` quote continuation on Ctrl-C and returns to `#`
                    in_quote_continuation = False
                    read_queue.append(b"^C\r\n# ")
                    continue
                if in_quote_continuation:
                    read_queue.append(raw_line.rstrip(b"\r") + b"\r\n> ")
                    continue
                read_queue.append(raw_line.rstrip(b"\r") + b"\r\n")
                stripped = raw_line.decode("utf-8", errors="replace").strip()
                if stripped == "id":
                    read_queue.append(b"uid=0(root) gid=0(root)\r\n# ")
                else:
                    read_queue.append(b"# ")
            return len(data)

        def _fake_read(fd: int, n: int) -> bytes:
            if read_queue:
                item = read_queue.pop(0)
                if item is None:
                    raise BlockingIOError
                return item
            raise BlockingIOError

        with patch("pty.openpty", return_value=(101, 102)), patch(
            "fcntl.fcntl", return_value=0
        ), patch("subprocess.Popen", side_effect=_FakePopen), patch(
            "os.write", side_effect=_fake_write
        ), patch("os.read", side_effect=_fake_read), patch(
            "os.close", return_value=None
        ), patch("time.sleep", return_value=None):
            master_fd, proc = install_haos.connect_haos_root_shell()
            install_haos.close_haos_console(master_fd, proc)

        self.assertFalse(in_quote_continuation)
        self.assertEqual(written_bytes[0], b"\x03\r\n")
        self.assertEqual(written_bytes[-1], b"\x1d")

    def test_install_haos_command_lengths_under_busybox_ash_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            devices_path = os.path.join(tmpdir, "devices.json")
            synthetic_devices = build_synthetic_ten_device_inventory()
            with open(devices_path, "w", encoding="utf-8") as fp:
                json.dump(synthetic_devices, fp)

            cmds = install_haos.build_verify_commands(devices_path=devices_path)
            self.assertTrue(cmds, "build_verify_commands returned no commands")

            # Busybox HAOS jq is built without Oniguruma regex support; forbid regex builtins.
            oniguruma_re = re.compile(r"\b(?:test|match|capture|scan|splits|sub|gsub)\s*\(")

            for idx, (cmd, _wait) in enumerate(cmds):
                self.assertNotIn("\n", cmd, f"build_verify_commands[{idx}] contains newline")
                self.assertLess(
                    len(cmd),
                    500,
                    f"build_verify_commands[{idx}] is {len(cmd)} chars (>= 500 safety limit): {cmd!r}",
                )
                self.assertLess(
                    len(cmd.encode("utf-8")),
                    500,
                    f"build_verify_commands[{idx}] is {len(cmd.encode('utf-8'))} bytes (>= 500)",
                )
                self.assertNotIn("lovelace", cmd.lower())
                self.assertNotIn("192.168.", cmd)
                if "jq" in cmd:
                    self.assertIsNone(
                        oniguruma_re.search(cmd),
                        f"build_verify_commands[{idx}] uses Oniguruma jq regex builtin: {cmd!r}",
                    )

            joined = "\n".join(cmd for cmd, _ in cmds)
            for dev in synthetic_devices:
                ip = dev["local_ip"]
                self.assertIn(
                    f'curl -s -o /dev/null -w "{ip}=%{{http_code}}\\n" --connect-timeout 2 http://{ip}/api/switch || true',
                    joined,
                )
            self.assertEqual(cmds[-1][0], 'printf "VERIFY_%s\\n" "DONE"')


class TestAutoImportAndConfigFlow(unittest.IsolatedAsyncioTestCase):
    """Test YAML SOURCE_IMPORT auto-configuration and lightweight local_file config entries."""

    async def test_async_setup_triggers_source_import_and_sets_up_all_devices(self) -> None:
        hass = HomeAssistant()

        with patch(
            "custom_components.synxgen.config_flow.load_bundled_devices",
            side_effect=build_synthetic_ten_device_inventory,
        ), patch.object(
            synxgen_init,
            "load_bundled_devices",
            side_effect=build_synthetic_ten_device_inventory,
        ):
            # Without `synxgen:` in configuration.yaml, no import flow is triggered
            ok_empty = await synxgen_init.async_setup(hass, {})
            await hass.async_block_till_done()
            self.assertTrue(ok_empty)
            self.assertEqual(len(hass.config_entries.flow.init_calls), 0)
            self.assertEqual(len(hass.config_entries.async_entries(DOMAIN)), 0)

            # With `synxgen:` (parsed as None in YAML), SOURCE_IMPORT creates MODE_LOCAL_FILE entry
            ok_import = await synxgen_init.async_setup(hass, {DOMAIN: None})
            await hass.async_block_till_done()
            self.assertTrue(ok_import)
            self.assertEqual(len(hass.config_entries.flow.init_calls), 1)
            domain_arg, ctx_arg, data_arg = hass.config_entries.flow.init_calls[0]
            self.assertEqual(domain_arg, DOMAIN)
            self.assertEqual(ctx_arg, {"source": SOURCE_IMPORT})
            self.assertEqual(data_arg, {})

            entries = hass.config_entries.async_entries(DOMAIN)
            self.assertEqual(len(entries), 1)
            entry = entries[0]
            self.assertEqual(entry.title, "Synxgen Smart Home (Local LAN)")
            self.assertEqual(entry.unique_id, DOMAIN)
            self.assertEqual(
                entry.data,
                {
                    CONF_MODE: MODE_LOCAL_FILE,
                    CONF_SCAN_INTERVAL: DEFAULT_SCAN_INTERVAL,
                },
            )
            self.assertNotIn(CONF_DEVICES, entry.data)

            # Subsequent restarts when entry already exists do NOT re-trigger flow init
            ok_repeat = await synxgen_init.async_setup(hass, {DOMAIN: None})
            await hass.async_block_till_done()
            self.assertTrue(ok_repeat)
            self.assertEqual(len(hass.config_entries.flow.init_calls), 1)

            # Setting up the imported entry loads bundled devices.json
            session = _FakeSession()
            with patch.object(
                synxgen_init, "async_get_clientsession", return_value=session
            ), patch(
                "custom_components.synxgen.api.read_arp_table", return_value={}
            ):
                setup_ok = await synxgen_init.async_setup_entry(hass, entry)

            self.assertTrue(setup_ok)
            coordinator = hass.data[DOMAIN][entry.entry_id]
            self.assertEqual(len(coordinator.devices), 10)

    async def test_async_step_import_scan_interval_and_aborts(self) -> None:
        hass = HomeAssistant()

        # Import with custom scan_interval
        flow = SynxgenConfigFlow()
        flow.hass = hass
        flow.context = {"source": SOURCE_IMPORT}
        with patch(
            "custom_components.synxgen.config_flow.load_bundled_devices",
            side_effect=build_synthetic_ten_device_inventory,
        ):
            res = await flow.async_step_import({CONF_SCAN_INTERVAL: 12})
        self.assertEqual(res["type"], "create_entry")
        self.assertEqual(res["title"], "Synxgen Smart Home (Local LAN)")
        self.assertEqual(
            res["data"],
            {CONF_MODE: MODE_LOCAL_FILE, CONF_SCAN_INTERVAL: 12},
        )
        self.assertNotIn(CONF_DEVICES, res["data"])

        # Abort when bundled devices.json is empty
        flow_empty = SynxgenConfigFlow()
        flow_empty.hass = hass
        with patch(
            "custom_components.synxgen.config_flow.load_bundled_devices",
            return_value=[],
        ):
            res_empty = await flow_empty.async_step_import({})
        self.assertEqual(res_empty, {"type": "abort", "reason": "no_local_devices"})

        # Abort if unique_id is already configured
        hass.config_entries._entries.append(
            ConfigEntry(entry_id="existing", unique_id=DOMAIN, domain=DOMAIN)
        )
        res_dup = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_IMPORT}, data={}
        )
        self.assertEqual(res_dup, {"type": "abort", "reason": "already_configured"})

        flow_direct = SynxgenConfigFlow()
        flow_direct.hass = hass
        with self.assertRaises(AbortFlow) as ctx:
            await flow_direct.async_step_import({})
        self.assertEqual(ctx.exception.reason, "already_configured")

    async def test_async_step_user_local_file_omits_devices_blob(self) -> None:
        hass = HomeAssistant()
        flow = SynxgenConfigFlow()
        flow.hass = hass
        flow.context = {"source": "user"}

        with patch(
            "custom_components.synxgen.config_flow.load_bundled_devices",
            side_effect=build_synthetic_ten_device_inventory,
        ):
            res = await flow.async_step_user(
                {CONF_MODE: MODE_LOCAL_FILE, CONF_SCAN_INTERVAL: 8}
            )
        self.assertEqual(res["type"], "create_entry")
        self.assertEqual(res["title"], "Synxgen Smart Home (Local LAN)")
        self.assertEqual(
            res["data"],
            {CONF_MODE: MODE_LOCAL_FILE, CONF_SCAN_INTERVAL: 8},
        )
        self.assertNotIn(CONF_DEVICES, res["data"])

    @staticmethod
    def _schema_field(schema_obj: Any, key_name: str) -> tuple[Any, Any]:
        for marker, validator in schema_obj.schema.items():
            if getattr(marker, "schema", marker) == key_name:
                default = getattr(marker, "default", None)
                if callable(default):
                    default = default()
                return default, validator
        raise AssertionError(f"Schema key {key_name!r} not found")

    async def test_async_step_user_default_mode_depends_on_bundled_devices(self) -> None:
        hass = HomeAssistant()

        # 1. Fresh Marketplace install (devices.json missing -> defaults to MODE_CLOUD_SYNC first)
        flow_missing = SynxgenConfigFlow()
        flow_missing.hass = hass
        flow_missing.context = {"source": "user"}
        with patch(
            "custom_components.synxgen.config_flow.load_bundled_devices",
            return_value=[],
        ):
            res_missing = await flow_missing.async_step_user(None)

        self.assertEqual(res_missing["type"], "form")
        self.assertEqual(res_missing["step_id"], "user")
        self.assertEqual(res_missing["errors"], {})
        default_missing, sel_missing = self._schema_field(
            res_missing["data_schema"], CONF_MODE
        )
        self.assertEqual(default_missing, MODE_CLOUD_SYNC)
        self.assertEqual(
            [opt["value"] for opt in sel_missing.config["options"]],
            [MODE_CLOUD_SYNC, MODE_LOCAL_FILE],
        )

        # Submitting MODE_CLOUD_SYNC transitions cleanly to the cloud step
        res_cloud_form = await flow_missing.async_step_user(
            {CONF_MODE: MODE_CLOUD_SYNC, CONF_SCAN_INTERVAL: 15}
        )
        self.assertEqual(res_cloud_form["type"], "form")
        self.assertEqual(res_cloud_form["step_id"], "cloud")
        self.assertEqual(flow_missing._scan_interval, 15)

        # 2. Bundled devices.json present -> defaults to MODE_LOCAL_FILE first
        flow_present = SynxgenConfigFlow()
        flow_present.hass = hass
        flow_present.context = {"source": "user"}
        with patch(
            "custom_components.synxgen.config_flow.load_bundled_devices",
            side_effect=build_synthetic_ten_device_inventory,
        ):
            res_present = await flow_present.async_step_user(None)

        self.assertEqual(res_present["type"], "form")
        self.assertEqual(res_present["step_id"], "user")
        self.assertEqual(res_present["errors"], {})
        default_present, sel_present = self._schema_field(
            res_present["data_schema"], CONF_MODE
        )
        self.assertEqual(default_present, MODE_LOCAL_FILE)
        self.assertEqual(
            [opt["value"] for opt in sel_present.config["options"]],
            [MODE_LOCAL_FILE, MODE_CLOUD_SYNC],
        )

    async def test_async_step_cloud_uses_password_text_selector(self) -> None:
        hass = HomeAssistant()
        flow = SynxgenConfigFlow()
        flow.hass = hass
        flow.context = {"source": "user"}

        res = await flow.async_step_cloud(None)

        self.assertEqual(res["type"], "form")
        self.assertEqual(res["step_id"], "cloud")
        self.assertEqual(res["errors"], {})

        _, username_validator = self._schema_field(res["data_schema"], CONF_USERNAME)
        self.assertIs(username_validator, str)

        _, password_validator = self._schema_field(res["data_schema"], CONF_PASSWORD)
        self.assertIsNot(password_validator, str)
        self.assertIsInstance(password_validator, TextSelector)
        self.assertEqual(
            password_validator.config.get("type"), TextSelectorType.PASSWORD
        )

    async def test_options_flow_uses_self_config_entry_without_init_arg(self) -> None:
        hass = HomeAssistant()
        entry_from_data = ConfigEntry(
            entry_id="entry_opt_1",
            domain=DOMAIN,
            data={CONF_MODE: MODE_CLOUD_SYNC, CONF_SCAN_INTERVAL: 12},
            options={},
        )
        hass.config_entries._entries.append(entry_from_data)

        # HA 2024.12+/2025.12+ OptionsFlow must not define a config_entry-taking __init__
        self.assertNotIn("__init__", SynxgenOptionsFlow.__dict__)
        with self.assertRaises(TypeError):
            SynxgenOptionsFlow(entry_from_data)  # type: ignore[call-arg]

        flow = SynxgenConfigFlow.async_get_options_flow(entry_from_data)
        self.assertIsInstance(flow, SynxgenOptionsFlow)

        # Bound via HA runtime OptionsFlowManager (hass + handler -> self.config_entry)
        res_init = await hass.config_entries.options.async_init(entry_from_data.entry_id)
        self.assertEqual(res_init["type"], "form")
        self.assertEqual(res_init["step_id"], "init")
        default_interval, _ = self._schema_field(
            res_init["data_schema"], CONF_SCAN_INTERVAL
        )
        self.assertEqual(default_interval, 12)

        # Options override entry.data when present
        entry_with_opts = ConfigEntry(
            entry_id="entry_opt_2",
            domain=DOMAIN,
            data={CONF_MODE: MODE_LOCAL_FILE, CONF_SCAN_INTERVAL: 12},
            options={CONF_SCAN_INTERVAL: 25},
        )
        flow_direct = SynxgenConfigFlow.async_get_options_flow(entry_with_opts)
        flow_direct.hass = hass
        flow_direct.config_entry = entry_with_opts
        res_opts = await flow_direct.async_step_init(None)
        self.assertEqual(res_opts["type"], "form")
        self.assertEqual(res_opts["step_id"], "init")
        default_override, _ = self._schema_field(
            res_opts["data_schema"], CONF_SCAN_INTERVAL
        )
        self.assertEqual(default_override, 25)

        # Submitting updated scan_interval creates options entry
        res_saved = await flow_direct.async_step_init({CONF_SCAN_INTERVAL: 30})
        self.assertEqual(
            res_saved,
            {"type": "create_entry", "title": "", "data": {CONF_SCAN_INTERVAL: 30}},
        )


class TestMarketplaceReadiness(unittest.TestCase):
    """Validate Home Assistant Marketplace, HACS, hassfest, and brand asset requirements."""

    def test_manifest_json_order_and_required_metadata(self) -> None:
        manifest_path = os.path.join(
            WORKSPACE, "custom_components", "synxgen", "manifest.json"
        )
        with open(manifest_path, encoding="utf-8") as fp:
            manifest = json.load(fp)

        keys = list(manifest.keys())
        self.assertEqual(keys[:2], ["domain", "name"])
        self.assertEqual(keys[2:], sorted(keys[2:]))
        self.assertEqual(
            keys,
            [
                "domain",
                "name",
                "categories",
                "codeowners",
                "config_flow",
                "documentation",
                "integration_type",
                "iot_class",
                "issue_tracker",
                "requirements",
                "version",
            ],
        )
        self.assertNotIn("dependencies", manifest)
        self.assertEqual(manifest["domain"], "synxgen")
        self.assertEqual(manifest["name"], "Synxgen Smart Home (Local LAN)")
        self.assertEqual(
            manifest["categories"], ["plugs_switches", "lighting", "climate"]
        )
        self.assertEqual(manifest["codeowners"], ["@dhyanesh"])
        self.assertTrue(manifest["config_flow"])
        self.assertEqual(
            manifest["documentation"], "https://github.com/dhyanesh/synxgen"
        )
        self.assertEqual(manifest["integration_type"], "hub")
        self.assertEqual(manifest["iot_class"], "local_polling")
        self.assertEqual(
            manifest["issue_tracker"], "https://github.com/dhyanesh/synxgen/issues"
        )
        self.assertEqual(manifest["requirements"], [])
        self.assertRegex(manifest["version"], r"^\d+\.\d+\.\d+$")

    def test_hacs_json_valid_and_without_deprecated_render_readme(self) -> None:
        hacs_path = os.path.join(WORKSPACE, "hacs.json")
        with open(hacs_path, encoding="utf-8") as fp:
            hacs_cfg = json.load(fp)

        self.assertNotIn("render_readme", hacs_cfg)
        self.assertEqual(hacs_cfg["name"], "Synxgen Smart Home (Local LAN)")
        self.assertEqual(hacs_cfg["homeassistant"], "2024.12.0")

    def test_brand_icons_valid_rgba_png_and_dimensions(self) -> None:
        brand_dir = os.path.join(WORKSPACE, "custom_components", "synxgen", "brand")
        expected = {
            "icon.png": (256, 256),
            "icon@2x.png": (512, 512),
        }
        for filename, (exp_w, exp_h) in expected.items():
            path = os.path.join(brand_dir, filename)
            self.assertTrue(os.path.isfile(path), f"Missing brand asset: {path}")
            with open(path, "rb") as fp:
                data = fp.read()

            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n", f"Invalid PNG header: {filename}")
            pos = 8
            ihdr_parsed = False
            iend_seen = False
            idat_chunks: list[bytes] = []
            width = height = bit_depth = color_type = 0
            while pos < len(data):
                length = struct.unpack(">I", data[pos : pos + 4])[0]
                ctype = data[pos + 4 : pos + 8]
                cdata = data[pos + 8 : pos + 8 + length]
                crc = struct.unpack(">I", data[pos + 8 + length : pos + 12 + length])[0]
                self.assertEqual(
                    zlib.crc32(ctype + cdata) & 0xFFFFFFFF,
                    crc,
                    f"CRC mismatch in {filename} chunk {ctype!r}",
                )
                if ctype == b"IHDR":
                    width, height, bit_depth, color_type, comp, flt, interlace = (
                        struct.unpack(">IIBBBBB", cdata)
                    )
                    self.assertEqual((comp, flt, interlace), (0, 0, 0))
                    ihdr_parsed = True
                elif ctype == b"IDAT":
                    idat_chunks.append(cdata)
                elif ctype == b"IEND":
                    iend_seen = True
                pos += 12 + length

            self.assertTrue(ihdr_parsed, f"Missing IHDR in {filename}")
            self.assertTrue(iend_seen, f"Missing IEND in {filename}")
            self.assertEqual(pos, len(data), f"Trailing garbage after IEND in {filename}")
            self.assertEqual((width, height), (exp_w, exp_h), filename)
            self.assertEqual(bit_depth, 8, filename)
            self.assertEqual(color_type, 6, f"{filename} must be RGBA (color_type=6)")

            raw = zlib.decompress(b"".join(idat_chunks))
            stride = width * 4 + 1
            self.assertEqual(len(raw), height * stride)

            # Reconstruct RGBA pixels (supports PNG filters 0=None and 1=Sub)
            pixels = bytearray(width * height * 4)
            for y in range(height):
                ftype = raw[y * stride]
                row = bytearray(raw[y * stride + 1 : (y + 1) * stride])
                if ftype == 1:
                    for i in range(4, width * 4):
                        row[i] = (row[i] + row[i - 4]) & 0xFF
                elif ftype != 0:
                    self.fail(f"Unexpected PNG filter {ftype} in {filename}")
                pixels[y * width * 4 : (y + 1) * width * 4] = row

            def _alpha(px: int, py: int) -> int:
                return pixels[(py * width + px) * 4 + 3]

            # Non-transparent pixels reach all 4 outer edges (zero empty padding/border)
            self.assertGreater(_alpha(width // 2, 0), 0, f"{filename} top edge empty")
            self.assertGreater(_alpha(width // 2, height - 1), 0, f"{filename} bottom edge empty")
            self.assertGreater(_alpha(0, height // 2), 0, f"{filename} left edge empty")
            self.assertGreater(_alpha(width - 1, height // 2), 0, f"{filename} right edge empty")

            # Rounded corners are cleanly transparent
            self.assertEqual(_alpha(0, 0), 0, f"{filename} top-left corner should be transparent")
            self.assertEqual(_alpha(width - 1, 0), 0, f"{filename} top-right corner should be transparent")
            self.assertEqual(_alpha(0, height - 1), 0, f"{filename} bottom-left corner should be transparent")
            self.assertEqual(_alpha(width - 1, height - 1), 0, f"{filename} bottom-right corner should be transparent")

    def test_license_and_readme_marketplace_markers(self) -> None:
        with open(os.path.join(WORKSPACE, "LICENSE"), encoding="utf-8") as fp:
            license_text = fp.read()
        self.assertIn("MIT License", license_text)
        self.assertIn("Copyright (c) 2026 Dhyanesh Damania", license_text)

        with open(os.path.join(WORKSPACE, "README.md"), encoding="utf-8") as fp:
            readme = fp.read()
        self.assertIn(
            "https://my.home-assistant.io/redirect/marketplace_repository/"
            "?owner=dhyanesh&repository=synxgen&category=integration",
            readme,
        )
        starts = readme.count("<!-- ha-marketplace:exclude-start -->")
        ends = readme.count("<!-- ha-marketplace:exclude-end -->")
        self.assertGreaterEqual(starts, 1)
        self.assertEqual(starts, ends)


class TestFreshCloneWithoutGitignoredFiles(unittest.IsolatedAsyncioTestCase):
    """Verify components, CLI, bridge, installer, and fixtures work when gitignored files are absent."""

    async def test_simulated_missing_gitignored_device_files(self) -> None:
        import builtins
        from custom_components.synxgen.api import load_bundled_devices

        gitignored_paths = {
            os.path.abspath(os.path.join(WORKSPACE, "synxgen_devices.json")),
            os.path.abspath(
                os.path.join(WORKSPACE, "custom_components", "synxgen", "devices.json")
            ),
        }
        real_exists = os.path.exists
        real_listdir = os.listdir
        real_open = builtins.open

        def _fake_exists(path: Any) -> bool:
            if isinstance(path, (str, bytes, os.PathLike)):
                p_str = os.path.abspath(os.fsdecode(path))
                if p_str in gitignored_paths:
                    return False
            return real_exists(path)

        def _fake_listdir(path: Any = ".") -> list[Any]:
            entries = real_listdir(path)
            if isinstance(path, (str, bytes, os.PathLike)):
                dir_abs = os.path.abspath(os.fsdecode(path))
                return [
                    e
                    for e in entries
                    if os.path.join(dir_abs, os.fsdecode(e)) not in gitignored_paths
                ]
            return entries

        def _guarded_open(file: Any, *args: Any, **kwargs: Any) -> Any:
            if isinstance(file, (str, bytes, os.PathLike)):
                p_str = os.path.abspath(os.fsdecode(file))
                if p_str in gitignored_paths:
                    raise FileNotFoundError(f"Simulated missing gitignored file: {p_str}")
            return real_open(file, *args, **kwargs)

        with patch("os.path.exists", side_effect=_fake_exists), patch(
            "os.listdir", side_effect=_fake_listdir
        ), patch("builtins.open", side_effect=_guarded_open):
            # 1. Bundled devices loader, HAOS IP loader, verify commands & tar builder work without devices.json
            self.assertEqual(load_bundled_devices(), [])
            self.assertEqual(install_haos.load_device_ips(), [])
            verify_cmds = install_haos.build_verify_commands()
            self.assertEqual(verify_cmds[-1][0], 'printf "VERIFY_%s\\n" "DONE"')
            self.assertFalse(any("/api/switch" in cmd for cmd, _ in verify_cmds))
            tar_bytes = install_haos.build_tar_gz()
            with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:gz") as tar:
                tar_names = tar.getnames()
            self.assertIn("synxgen/__init__.py", tar_names)
            self.assertNotIn("synxgen/devices.json", tar_names)

            # 2. MQTT bridge load_devices() returns False cleanly
            bridge = synxgen_bridge.SynxgenBridge(
                os.path.join(WORKSPACE, "synxgen_devices.json"), "localhost", 1883
            )
            self.assertFalse(bridge.load_devices())

            # 3. CLI load_devices() exits cleanly with SystemExit(1)
            buf_err = io.StringIO()
            with patch("sys.stdout", buf_err), self.assertRaises(SystemExit) as cm:
                synxgen_ctl.load_devices()
            self.assertEqual(cm.exception.code, 1)

            # 4. ConfigFlow handles missing devices.json cleanly
            hass = HomeAssistant()
            flow_imp = SynxgenConfigFlow()
            flow_imp.hass = hass
            self.assertEqual(
                await flow_imp.async_step_import({}),
                {"type": "abort", "reason": "no_local_devices"},
            )

            flow_usr = SynxgenConfigFlow()
            flow_usr.hass = hass
            res_usr = await flow_usr.async_step_user({CONF_MODE: MODE_LOCAL_FILE})
            self.assertEqual(res_usr["type"], "form")
            self.assertEqual(res_usr["errors"], {"base": "no_local_devices"})

            # 5. Full 10-device synthetic fixture still polls & creates all 19 entities with gitignored files blocked
            fixture_devs = build_synthetic_ten_device_inventory()
            session = _FakeSession(
                get_handler=lambda url, **kw: (
                    _FakeHttpResponse(200, "{}")
                    if "192.0.2.108" in url
                    else _FakeHttpResponse(200, '{"relays":[1,0,1],"dimmer":"80"}')
                )
            )
            client = SynxgenLocalClient(session)  # type: ignore[arg-type]
            with patch("custom_components.synxgen.api.read_arp_table", return_value={}):
                coordinator = SynxgenDataUpdateCoordinator(hass, client, fixture_devs)
                await coordinator.async_refresh()

            self.assertEqual(len(coordinator.data), 10)
            entry = ConfigEntry(entry_id="entry_clean_clone")
            hass.data[DOMAIN] = {entry.entry_id: coordinator}
            entities: list[Any] = []
            for setup_fn in (
                async_setup_light,
                async_setup_fan,
                async_setup_switch,
                async_setup_remote,
                async_setup_climate,
            ):
                await setup_fn(hass, entry, entities.extend)
            self.assertEqual(len(entities), 19)


if __name__ == "__main__":
    unittest.main()
