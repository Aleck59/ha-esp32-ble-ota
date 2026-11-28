"""Diagnostic sensors for ESP32 BLE OTA devices."""

from __future__ import annotations

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import SIGNAL_STRENGTH_DECIBELS_MILLIWATT, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import BleOtaCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up diagnostic sensors for an ESP32 BLE OTA device."""
    coordinator: BleOtaCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            BleOtaStatusSensor(coordinator),
            BleOtaErrorSensor(coordinator),
            BleOtaRssiSensor(coordinator),
        ]
    )


class _BaseBleOtaSensor(CoordinatorEntity[BleOtaCoordinator], SensorEntity):
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: BleOtaCoordinator, suffix: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_{suffix}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.address)},
            connections={(CONNECTION_BLUETOOTH, coordinator.address)},
            name=coordinator.device_name,
            manufacturer="ESPHome / Aleck59",
            model="ESP32 BLE OTA",
        )


class BleOtaStatusSensor(_BaseBleOtaSensor):
    """Current OTA transfer state."""

    _attr_translation_key = "ota_status"
    _attr_icon = "mdi:bluetooth-transfer"

    def __init__(self, coordinator: BleOtaCoordinator) -> None:
        super().__init__(coordinator, "ota_status")

    @property
    def native_value(self) -> str:
        return self.coordinator.status


class BleOtaErrorSensor(_BaseBleOtaSensor):
    """Last OTA error message, if any."""

    _attr_translation_key = "last_error"
    _attr_icon = "mdi:alert-circle-outline"

    def __init__(self, coordinator: BleOtaCoordinator) -> None:
        super().__init__(coordinator, "last_error")

    @property
    def native_value(self) -> str | None:
        return self.coordinator.last_error


class BleOtaRssiSensor(_BaseBleOtaSensor):
    """Last observed Bluetooth RSSI."""

    _attr_translation_key = "rssi"
    _attr_device_class = SensorDeviceClass.SIGNAL_STRENGTH
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = SIGNAL_STRENGTH_DECIBELS_MILLIWATT

    def __init__(self, coordinator: BleOtaCoordinator) -> None:
        super().__init__(coordinator, "rssi")

    @property
    def native_value(self) -> int | None:
        return self.coordinator.rssi
