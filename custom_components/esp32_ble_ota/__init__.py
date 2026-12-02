"""The ESP32 BLE OTA integration for Home Assistant."""

from __future__ import annotations

import logging

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, device_registry as dr, entity_registry as er

from .const import (
    ATTR_FILE_PATH,
    ATTR_PASSWORD,
    ATTR_URL,
    ATTR_WAIT_TIMEOUT,
    DOMAIN,
    SERVICE_FLASH,
)
from .coordinator import BleOtaCoordinator
from .protocol import BleOtaError

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.UPDATE, Platform.SENSOR]

SERVICE_FLASH_SCHEMA = vol.Schema(
    {
        vol.Optional("device_id"): cv.ensure_list,
        vol.Optional("entity_id"): cv.entity_ids,
        vol.Optional(ATTR_URL): cv.url,
        vol.Optional(ATTR_FILE_PATH): cv.string,
        vol.Optional(ATTR_PASSWORD): cv.string,
        vol.Optional(ATTR_WAIT_TIMEOUT): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=600)
        ),
    }
)


def _resolve_coordinators(
    hass: HomeAssistant, call: ServiceCall
) -> list[BleOtaCoordinator]:
    """Find target BleOtaCoordinator instances from service call targets."""
    domain_data: dict[str, BleOtaCoordinator] = hass.data.get(DOMAIN, {})
    entry_ids: set[str] = set()

    ent_reg = er.async_get(hass)
    for entity_id in call.data.get("entity_id", []):
        ent = ent_reg.async_get(entity_id)
        if ent and ent.config_entry_id in domain_data:
            entry_ids.add(ent.config_entry_id)

    dev_reg = dr.async_get(hass)
    for device_id in call.data.get("device_id", []):
        dev = dev_reg.async_get(device_id)
        if dev:
            for cid in dev.config_entries:
                if cid in domain_data:
                    entry_ids.add(cid)

    if not entry_ids:
        raise HomeAssistantError(
            "Specify at least one ESP32 BLE OTA entity_id or device_id"
        )
    return [domain_data[cid] for cid in entry_ids]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up ESP32 BLE OTA from a config entry."""
    coordinator = BleOtaCoordinator(hass, entry)
    await coordinator.async_load_state()
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    if not hass.services.has_service(DOMAIN, SERVICE_FLASH):
        async def _handle_flash(call: ServiceCall) -> None:
            coordinators = _resolve_coordinators(hass, call)
            url = call.data.get(ATTR_URL)
            file_path = call.data.get(ATTR_FILE_PATH)
            password = call.data.get(ATTR_PASSWORD)
            wait_timeout = call.data.get(ATTR_WAIT_TIMEOUT)

            for coord in coordinators:
                try:
                    if file_path:
                        await coord.async_flash_file(
                            file_path,
                            password_override=password,
                            wait_timeout_override=wait_timeout,
                        )
                    elif url:
                        await coord.async_flash_url(
                            url,
                            password_override=password,
                            wait_timeout_override=wait_timeout,
                        )
                    elif coord.data is not None:
                        await coord.async_flash_url(
                            coord.data.download_url,
                            password_override=password,
                            wait_timeout_override=wait_timeout,
                            target_version=coord.data.version,
                        )
                    else:
                        raise HomeAssistantError(
                            f"No url, file_path, or GitHub release configured for {coord.device_name}"
                        )
                except BleOtaError as err:
                    raise HomeAssistantError(str(err)) from err

        hass.services.async_register(
            DOMAIN, SERVICE_FLASH, _handle_flash, schema=SERVICE_FLASH_SCHEMA
        )

    return True


async def _async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
        if not hass.data.get(DOMAIN):
            hass.services.async_remove(DOMAIN, SERVICE_FLASH)
    return unload_ok
