"""Config flow for Synxgen Smart Home Local LAN integration."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import async_sync_from_cloud, load_bundled_devices
from .const import (
    CONF_DEVICES,
    CONF_MODE,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MODE_CLOUD_SYNC,
    MODE_LOCAL_FILE,
)

_LOGGER = logging.getLogger(__name__)


class SynxgenConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Synxgen Smart Home (Local LAN)."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the config flow."""
        self._scan_interval: int = DEFAULT_SCAN_INTERVAL

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()

        errors: dict[str, str] = {}
        bundled_devices: list[dict[str, Any]] | None = None

        if user_input is not None:
            mode = user_input.get(CONF_MODE, MODE_LOCAL_FILE)
            self._scan_interval = int(
                user_input.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            )

            if mode == MODE_LOCAL_FILE:
                bundled_devices = await self.hass.async_add_executor_job(
                    load_bundled_devices
                )
                if not bundled_devices:
                    errors["base"] = "no_local_devices"
                else:
                    return self.async_create_entry(
                        title="Synxgen Smart Home (Local LAN)",
                        data={
                            CONF_MODE: MODE_LOCAL_FILE,
                            CONF_SCAN_INTERVAL: self._scan_interval,
                        },
                    )
            else:
                return await self.async_step_cloud()

        if bundled_devices is None:
            bundled_devices = await self.hass.async_add_executor_job(
                load_bundled_devices
            )
        has_bundled = bool(bundled_devices)
        default_mode = MODE_LOCAL_FILE if has_bundled else MODE_CLOUD_SYNC

        local_option = {
            "value": MODE_LOCAL_FILE,
            "label": "Use bundled local LAN keys (100% Offline, Instant)",
        }
        cloud_option = {
            "value": MODE_CLOUD_SYNC,
            "label": "Sync keys from Synxgen Cloud (api.kiot.io)",
        }
        mode_options = (
            [local_option, cloud_option]
            if has_bundled
            else [cloud_option, local_option]
        )

        schema = vol.Schema(
            {
                vol.Required(CONF_MODE, default=default_mode): SelectSelector(
                    SelectSelectorConfig(
                        options=mode_options,
                        mode=SelectSelectorMode.LIST,
                    )
                ),
                vol.Optional(
                    CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=2,
                        max=60,
                        step=1,
                        unit_of_measurement="seconds",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
            }
        )

        return self.async_show_form(
            step_id="user", data_schema=schema, errors=errors
        )

    async def async_step_import(
        self, import_data: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle automatic configuration.yaml import."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()

        devices = await self.hass.async_add_executor_job(load_bundled_devices)
        if not devices:
            return self.async_abort(reason="no_local_devices")

        scan_interval = int(
            (import_data or {}).get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        )
        return self.async_create_entry(
            title="Synxgen Smart Home (Local LAN)",
            data={
                CONF_MODE: MODE_LOCAL_FILE,
                CONF_SCAN_INTERVAL: scan_interval,
            },
        )

    async def async_step_cloud(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle optional one-time cloud sync to pull device keys."""
        errors: dict[str, str] = {}

        if user_input is not None:
            username = user_input[CONF_USERNAME].strip()
            password = user_input[CONF_PASSWORD]
            session = async_get_clientsession(self.hass)
            try:
                devices = await async_sync_from_cloud(session, username, password)
                if not devices:
                    errors["base"] = "no_devices_found"
                else:
                    return self.async_create_entry(
                        title="Synxgen Smart Home (Local LAN)",
                        data={
                            CONF_MODE: MODE_CLOUD_SYNC,
                            CONF_DEVICES: devices,
                            CONF_SCAN_INTERVAL: self._scan_interval,
                        },
                    )
            except Exception as err:  # noqa: BLE001
                _LOGGER.error("Synxgen cloud sync failed: %s", err)
                errors["base"] = "cannot_connect"

        schema = vol.Schema(
            {
                vol.Required(CONF_USERNAME): str,
                vol.Required(CONF_PASSWORD): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)
                ),
            }
        )

        return self.async_show_form(
            step_id="cloud", data_schema=schema, errors=errors
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return SynxgenOptionsFlow()


class SynxgenOptionsFlow(OptionsFlow):
    """Handle options for Synxgen integration."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the Synxgen options."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        current_interval = self.config_entry.options.get(
            CONF_SCAN_INTERVAL,
            self.config_entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
        )

        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_SCAN_INTERVAL, default=current_interval
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=2,
                        max=60,
                        step=1,
                        unit_of_measurement="seconds",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
            }
        )

        return self.async_show_form(step_id="init", data_schema=schema)
