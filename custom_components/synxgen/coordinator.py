"""DataUpdateCoordinator for Synxgen Local LAN switchboards and IR blasters."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .api import SynxgenLocalClient
from .const import DEFAULT_SCAN_INTERVAL, DOMAIN
from .ir import MaskToggleTracker

_LOGGER = logging.getLogger(__name__)


class SynxgenDataUpdateCoordinator(DataUpdateCoordinator[dict[str, dict[str, Any]]]):
    """Coordinator that polls all Synxgen devices locally over LAN HTTP."""

    def __init__(
        self,
        hass: HomeAssistant,
        client: SynxgenLocalClient,
        devices: list[dict[str, Any]],
        scan_interval: int = DEFAULT_SCAN_INTERVAL,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=scan_interval),
        )
        self.client = client
        self.devices = devices
        self.device_map: dict[str, dict[str, Any]] = {
            d["kd_id"]: d for d in devices if "kd_id" in d
        }
        self.mask_tracker = MaskToggleTracker()

    async def _async_poll_single(
        self, dev: dict[str, Any]
    ) -> tuple[str, dict[str, Any]]:
        """Poll a single switchboard or IR blaster."""
        kd_id = dev.get("kd_id", "")
        if not kd_id or not dev.get("apikey") or not dev.get("apiSecret"):
            return kd_id, {"online": False, "relays": [], "dimmer": 0}

        res = await self.client.async_get_status(dev)
        if res is not None:
            raw_dimmer = res.get("dimmer", 0)
            try:
                dimmer_int = int(raw_dimmer)
            except (ValueError, TypeError):
                dimmer_int = 0
            # Map 99 (full speed in KIOT firmware) to 100%
            if dimmer_int >= 99:
                dimmer_int = 100
            relays = res.get("relays", [])
            if not isinstance(relays, list):
                relays = []
            return kd_id, {
                "online": True,
                "relays": relays,
                "dimmer": dimmer_int,
            }

        # Preserve last known state if available, mark offline
        prev = (self.data or {}).get(kd_id, {})
        return kd_id, {
            "online": False,
            "relays": prev.get("relays", []),
            "dimmer": prev.get("dimmer", 0),
        }

    async def _async_update_data(self) -> dict[str, dict[str, Any]]:
        """Poll all devices concurrently."""
        tasks = [self._async_poll_single(dev) for dev in self.devices]
        results = await asyncio.gather(*tasks)
        return dict(results)

    async def async_set_switch_state(
        self, kd_id: str, switch_no: int, state: bool
    ) -> bool:
        """Send a switch toggle command and immediately update coordinator state."""
        dev = self.device_map.get(kd_id)
        if not dev:
            return False

        res = await self.client.async_set_switch(dev, switch_no, state)
        if res is not None:
            current = dict(self.data or {})
            dev_state = dict(
                current.get(kd_id, {"online": True, "relays": [], "dimmer": 0})
            )
            dev_state["online"] = True
            if "relays" in res and isinstance(res["relays"], list):
                dev_state["relays"] = res["relays"]
            else:
                relays = list(dev_state.get("relays", []))
                while len(relays) < switch_no:
                    relays.append(0)
                relays[switch_no - 1] = 1 if state else 0
                dev_state["relays"] = relays
            if "dimmer" in res:
                try:
                    d_val = int(res["dimmer"])
                    dev_state["dimmer"] = 100 if d_val >= 99 else d_val
                except (ValueError, TypeError):
                    pass
            current[kd_id] = dev_state
            self.async_set_updated_data(current)
            return True
        return False

    async def async_set_fan_percentage(
        self, kd_id: str, switch_no: int, percentage: int
    ) -> bool:
        """Set fan regulator speed percentage (0-100) and update coordinator state."""
        dev = self.device_map.get(kd_id)
        if not dev:
            return False

        if percentage <= 0:
            return await self.async_set_switch_state(kd_id, switch_no, False)

        # Ensure the fan relay is ON if currently OFF
        current_data = (self.data or {}).get(kd_id, {})
        relays = current_data.get("relays", [])
        is_currently_on = (
            bool(relays[switch_no - 1]) if len(relays) >= switch_no else False
        )
        if not is_currently_on:
            await self.client.async_set_switch(dev, switch_no, True)

        res = await self.client.async_set_dimmer(dev, switch_no, percentage)
        if res is not None:
            current = dict(self.data or {})
            dev_state = dict(
                current.get(kd_id, {"online": True, "relays": [], "dimmer": percentage})
            )
            dev_state["online"] = True
            if "relays" in res and isinstance(res["relays"], list):
                dev_state["relays"] = res["relays"]
            else:
                r_list = list(dev_state.get("relays", []))
                while len(r_list) < switch_no:
                    r_list.append(0)
                r_list[switch_no - 1] = 1
                dev_state["relays"] = r_list
            dev_state["dimmer"] = percentage
            current[kd_id] = dev_state
            self.async_set_updated_data(current)
            return True
        return False

    async def async_send_ir_body(self, kd_id: str, body: str) -> bool:
        """Send an encoded local IR body via HTTP POST /custom/ir."""
        dev = self.device_map.get(kd_id)
        if not dev:
            return False

        res = await self.client.async_send_ir(dev, body)
        if res is not None:
            current = dict(self.data or {})
            dev_state = dict(
                current.get(kd_id, {"online": True, "relays": [], "dimmer": 0})
            )
            dev_state["online"] = True
            current[kd_id] = dev_state
            self.async_set_updated_data(current)
            return True
        return False
