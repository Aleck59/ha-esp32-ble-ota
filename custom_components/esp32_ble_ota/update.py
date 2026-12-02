"""Update entity for ESP32 BLE OTA devices."""

from __future__ import annotations

from typing import Any

from homeassistant.components.update import (
    UpdateDeviceClass,
    UpdateEntity,
    UpdateEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, STATE_CONNECTING, STATE_FLASHING, STATE_WAITING
from .coordinator import BleOtaCoordinator
from .protocol import BleOtaError


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up ESP32 BLE OTA update entity."""
    coordinator: BleOtaCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([BleOtaUpdateEntity(coordinator)])


class BleOtaUpdateEntity(CoordinatorEntity[BleOtaCoordinator], UpdateEntity):
    """Native Home Assistant Update entity that flashes firmware over BLE."""

    _attr_has_entity_name = True
    _attr_translation_key = "firmware"
    _attr_device_class = UpdateDeviceClass.FIRMWARE
    _attr_supported_features = (
        UpdateEntityFeature.INSTALL
        | UpdateEntityFeature.PROGRESS
        | UpdateEntityFeature.RELEASE_NOTES
    )

    def __init__(self, coordinator: BleOtaCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_firmware"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.address)},
            connections={(CONNECTION_BLUETOOTH, coordinator.address)},
            name=coordinator.device_name,
            manufacturer="ESPHome / Aleck59",
            model="ESP32 BLE OTA",
        )

    @property
    def installed_version(self) -> str | None:
        if self.coordinator.installed_version:
            return self.coordinator.installed_version.lstrip("vV")
        # If GitHub release is known but device hasn't been probed/flashed yet
        # (e.g., sleeping battery device), return "0.0.0" so Home Assistant
        # shows the Update entity as available instead of "unknown".
        if self.coordinator.data is not None:
            return "0.0.0"
        return None

    @property
    def latest_version(self) -> str | None:
        if self.coordinator.data is not None:
            return self.coordinator.data.version.lstrip("vV")
        return self.coordinator.installed_version

    @property
    def release_url(self) -> str | None:
        if self.coordinator.data is not None:
            return self.coordinator.data.release_url
        return None

    @property
    def in_progress(self) -> bool:
        return self.coordinator.status in (
            STATE_WAITING,
            STATE_CONNECTING,
            STATE_FLASHING,
        )

    @property
    def update_percentage(self) -> int | None:
        if not self.in_progress:
            return None
        return self.coordinator.progress

    async def async_release_notes(self) -> str | None:
        if self.coordinator.data is not None:
            return self.coordinator.data.release_notes or None
        return None

    async def async_install(
        self, version: str | None, backup: bool, **kwargs: Any
    ) -> None:
        """Download the latest GitHub release .ota.bin and flash over Bluetooth."""
        release = self.coordinator.data
        if release is None:
            await self.coordinator.async_request_refresh()
            release = self.coordinator.data
        if release is None:
            raise HomeAssistantError(
                "No GitHub release configured or available. "
                "Use the esp32_ble_ota.flash action with a url or file_path."
            )
        try:
            await self.coordinator.async_flash_url(
                release.download_url,
                target_version=release.version,
            )
        except BleOtaError as err:
            raise HomeAssistantError(str(err)) from err
