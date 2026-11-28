"""Config and options flow for ESP32 BLE OTA."""

from __future__ import annotations

import re
from typing import Any

import voluptuous as vol

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
)
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback

from .const import (
    CONF_ADDRESS,
    CONF_ASSET_PATTERN,
    CONF_CHUNK_SIZE,
    CONF_GITHUB_REPO,
    CONF_NAME,
    CONF_PASSWORD,
    CONF_WAIT_TIMEOUT,
    CONF_WINDOW_SIZE,
    DEFAULT_ASSET_PATTERN,
    DEFAULT_CHUNK_SIZE,
    DEFAULT_PASSWORD,
    DEFAULT_WAIT_TIMEOUT,
    DEFAULT_WINDOW_SIZE,
    DOMAIN,
    SERVICE_UUID,
)

MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")
MANUAL_SENTINEL = "__manual__"

# Preset GitHub repos for known devices (user can freely edit or clear)
KNOWN_REPOS: dict[str, tuple[str, str]] = {
    "SMART OSMOS": ("Aleck59/smart_osmos", "*ota.bin"),
    "DOMOFON BTN": ("Aleck59/domofon-button", "*ota.bin"),
}


def _preset_for_name(name: str) -> tuple[str, str]:
    upper = name.upper()
    for prefix, preset in KNOWN_REPOS.items():
        if upper.startswith(prefix):
            return preset
    return ("", DEFAULT_ASSET_PATTERN)


class BleOtaConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for ESP32 BLE OTA."""

    VERSION = 1

    def __init__(self) -> None:
        self._discovery: BluetoothServiceInfoBleak | None = None
        self._discovered_devices: dict[str, BluetoothServiceInfoBleak] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return BleOtaOptionsFlow(config_entry)

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Handle Bluetooth discovery of an ESP32 BLE OTA device."""
        address = discovery_info.address.upper()
        await self.async_set_unique_id(address)
        self._abort_if_unique_id_configured()
        self._discovery = discovery_info
        self.context["title_placeholders"] = {
            "name": discovery_info.name or address
        }
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm Bluetooth discovery and configure OTA password / GitHub repo."""
        assert self._discovery is not None
        address = self._discovery.address.upper()
        default_name = self._discovery.name or address
        default_repo, default_pattern = _preset_for_name(default_name)

        if user_input is not None:
            return self.async_create_entry(
                title=user_input[CONF_NAME],
                data={
                    CONF_ADDRESS: address,
                    CONF_NAME: user_input[CONF_NAME].strip(),
                    CONF_PASSWORD: user_input.get(CONF_PASSWORD, ""),
                    CONF_GITHUB_REPO: user_input.get(CONF_GITHUB_REPO, "").strip(),
                    CONF_ASSET_PATTERN: user_input.get(
                        CONF_ASSET_PATTERN, DEFAULT_ASSET_PATTERN
                    ).strip(),
                },
            )

        schema = vol.Schema(
            {
                vol.Required(CONF_NAME, default=default_name): str,
                vol.Optional(CONF_PASSWORD, default=DEFAULT_PASSWORD): str,
                vol.Optional(CONF_GITHUB_REPO, default=default_repo): str,
                vol.Optional(CONF_ASSET_PATTERN, default=default_pattern): str,
            }
        )
        return self.async_show_form(
            step_id="bluetooth_confirm",
            data_schema=schema,
            description_placeholders={"name": default_name, "address": address},
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle manual setup: pick a visible BLE device or enter a MAC manually."""
        errors: dict[str, str] = {}

        if user_input is not None:
            selected = user_input[CONF_ADDRESS]
            if selected == MANUAL_SENTINEL:
                return await self.async_step_manual()

            info = self._discovered_devices.get(selected)
            address = selected.upper()
            await self.async_set_unique_id(address, raise_on_progress=False)
            self._abort_if_unique_id_configured()

            name = (info.name if info else None) or address
            self._discovery = info
            if info is not None:
                return await self.async_step_bluetooth_confirm()
            return await self.async_step_manual()

        current_ids = self._async_current_ids()
        self._discovered_devices = {}
        choices: dict[str, str] = {}

        for info in async_discovered_service_info(self.hass, connectable=True):
            addr = info.address.upper()
            if addr in current_ids:
                continue
            has_ota = SERVICE_UUID in [u.lower() for u in info.service_uuids]
            self._discovered_devices[addr] = info
            tag = " [BLE OTA]" if has_ota else ""
            choices[addr] = f"{info.name or addr} ({addr}){tag}"

        choices[MANUAL_SENTINEL] = "Ввести MAC-адрес вручную / Enter MAC manually"

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required(CONF_ADDRESS): vol.In(choices)}),
            errors=errors,
        )

    async def async_step_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manual MAC entry (ideal for sleeping battery devices like domofon-button)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            address = user_input[CONF_ADDRESS].strip().upper().replace("-", ":")
            if not MAC_RE.match(address):
                errors[CONF_ADDRESS] = "invalid_mac"
            else:
                await self.async_set_unique_id(address, raise_on_progress=False)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=user_input[CONF_NAME].strip(),
                    data={
                        CONF_ADDRESS: address,
                        CONF_NAME: user_input[CONF_NAME].strip(),
                        CONF_PASSWORD: user_input.get(CONF_PASSWORD, ""),
                        CONF_GITHUB_REPO: user_input.get(CONF_GITHUB_REPO, "").strip(),
                        CONF_ASSET_PATTERN: user_input.get(
                            CONF_ASSET_PATTERN, DEFAULT_ASSET_PATTERN
                        ).strip(),
                    },
                )

        schema = vol.Schema(
            {
                vol.Required(CONF_ADDRESS): str,
                vol.Required(CONF_NAME, default="DOMOFON BTN"): str,
                vol.Optional(CONF_PASSWORD, default=DEFAULT_PASSWORD): str,
                vol.Optional(CONF_GITHUB_REPO, default=""): str,
                vol.Optional(CONF_ASSET_PATTERN, default=DEFAULT_ASSET_PATTERN): str,
            }
        )
        return self.async_show_form(
            step_id="manual", data_schema=schema, errors=errors
        )


class BleOtaOptionsFlow(OptionsFlow):
    """Options flow for tuning password, GitHub repo, and BLE transfer settings."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        self._entry = config_entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        opts = {**self._entry.data, **self._entry.options}
        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_PASSWORD, default=opts.get(CONF_PASSWORD, DEFAULT_PASSWORD)
                ): str,
                vol.Optional(
                    CONF_GITHUB_REPO, default=opts.get(CONF_GITHUB_REPO, "")
                ): str,
                vol.Optional(
                    CONF_ASSET_PATTERN,
                    default=opts.get(CONF_ASSET_PATTERN, DEFAULT_ASSET_PATTERN),
                ): str,
                vol.Optional(
                    CONF_CHUNK_SIZE,
                    default=opts.get(CONF_CHUNK_SIZE, DEFAULT_CHUNK_SIZE),
                ): vol.All(vol.Coerce(int), vol.Range(min=64, max=500)),
                vol.Optional(
                    CONF_WINDOW_SIZE,
                    default=opts.get(CONF_WINDOW_SIZE, DEFAULT_WINDOW_SIZE),
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=16)),
                vol.Optional(
                    CONF_WAIT_TIMEOUT,
                    default=opts.get(CONF_WAIT_TIMEOUT, DEFAULT_WAIT_TIMEOUT),
                ): vol.All(vol.Coerce(int), vol.Range(min=0, max=600)),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
