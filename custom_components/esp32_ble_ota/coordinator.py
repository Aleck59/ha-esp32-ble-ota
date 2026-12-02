"""Coordinator managing GitHub release checks and BLE OTA updates."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
import fnmatch
import logging
from pathlib import Path
import re
from typing import Any

from bleak import BleakClient
from bleak_retry_connector import establish_connection

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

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
    GITHUB_POLL_INTERVAL_MINUTES,
    STATE_CONNECTING,
    STATE_DONE,
    STATE_ERROR,
    STATE_FLASHING,
    STATE_IDLE,
    STATE_WAITING,
)
from .protocol import BleOtaError, FirmwareInfo, flash_over_ble, read_firmware_revision

_LOGGER = logging.getLogger(__name__)
STORAGE_VERSION = 1
_ESPHOME_VER_RE = re.compile(r"^20\d{2}\.\d+\.\d+")


def _is_esphome_core_version(version: str | None) -> bool:
    """Return True if version looks like an ESPHome core version (e.g. 2026.11.2)."""
    return bool(version and _ESPHOME_VER_RE.match(version.strip().lstrip("vV")))


@dataclass
class ReleaseInfo:
    """Latest firmware release metadata from GitHub."""

    version: str
    asset_name: str
    download_url: str
    release_url: str
    release_notes: str


class BleOtaCoordinator(DataUpdateCoordinator[ReleaseInfo | None]):
    """Coordinates GitHub firmware release checks and BLE OTA flashing for one device."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{entry.data[CONF_ADDRESS]}",
            update_interval=timedelta(minutes=GITHUB_POLL_INTERVAL_MINUTES),
        )
        self.entry = entry
        self.address: str = entry.data[CONF_ADDRESS].upper()
        self.device_name: str = entry.data.get(CONF_NAME, self.address)

        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}_{self.address.replace(':', '_').lower()}"
        )
        self._flash_lock = asyncio.Lock()

        self.installed_version: str | None = None
        self.status: str = STATE_IDLE
        self.progress: int | None = None
        self.last_error: str | None = None
        self.rssi: int | None = None

    @property
    def password(self) -> str:
        return self.entry.options.get(
            CONF_PASSWORD, self.entry.data.get(CONF_PASSWORD, DEFAULT_PASSWORD)
        )

    @property
    def github_repo(self) -> str:
        return self.entry.options.get(
            CONF_GITHUB_REPO, self.entry.data.get(CONF_GITHUB_REPO, "")
        ).strip()

    @property
    def asset_pattern(self) -> str:
        return self.entry.options.get(
            CONF_ASSET_PATTERN,
            self.entry.data.get(CONF_ASSET_PATTERN, DEFAULT_ASSET_PATTERN),
        ).strip() or DEFAULT_ASSET_PATTERN

    @property
    def chunk_size(self) -> int:
        return int(
            self.entry.options.get(
                CONF_CHUNK_SIZE, self.entry.data.get(CONF_CHUNK_SIZE, DEFAULT_CHUNK_SIZE)
            )
        )

    @property
    def window_size(self) -> int:
        return int(
            self.entry.options.get(
                CONF_WINDOW_SIZE,
                self.entry.data.get(CONF_WINDOW_SIZE, DEFAULT_WINDOW_SIZE),
            )
        )

    @property
    def wait_timeout(self) -> int:
        return int(
            self.entry.options.get(
                CONF_WAIT_TIMEOUT,
                self.entry.data.get(CONF_WAIT_TIMEOUT, DEFAULT_WAIT_TIMEOUT),
            )
        )

    async def async_load_state(self) -> None:
        """Restore last known installed version from HA storage."""
        stored = await self._store.async_load()
        if isinstance(stored, dict):
            ver = stored.get("installed_version")
            if isinstance(ver, str) and ver and not _is_esphome_core_version(ver):
                self.installed_version = ver.lstrip("vV")
            elif ver:
                # Discard ESPHome core version (e.g. 2026.11.2) saved from esp_app_desc
                self.installed_version = None
                await self._async_save_state()
        self._refresh_rssi()

    async def _async_save_state(self) -> None:
        await self._store.async_save({"installed_version": self.installed_version})

    def _refresh_rssi(self) -> None:
        svc_info = bluetooth.async_last_service_info(
            self.hass, self.address, connectable=True
        )
        if svc_info is not None:
            self.rssi = svc_info.rssi

    def _set_status(
        self,
        status: str,
        *,
        progress: int | None = None,
        error: str | None = None,
    ) -> None:
        self.status = status
        self.progress = progress
        if error is not None or status in (STATE_DONE, STATE_FLASHING, STATE_CONNECTING):
            self.last_error = error
        self.async_update_listeners()

    async def _async_try_read_installed_version(self) -> None:
        """Best-effort read of current firmware revision over BLE if device is awake."""
        if self.installed_version or self._flash_lock.locked():
            return
        ble_device = bluetooth.async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )
        if ble_device is None:
            return
        try:
            client = await establish_connection(
                BleakClient, ble_device, self.device_name, max_attempts=1
            )
            try:
                rev = await read_firmware_revision(client)
                if rev:
                    self.installed_version = rev.lstrip("vV")
                    await self._async_save_state()
            finally:
                try:
                    await client.disconnect()
                except Exception:
                    pass
        except Exception as err:
            _LOGGER.debug(
                "Could not probe BLE firmware revision for %s: %s",
                self.device_name,
                err,
            )

    async def _async_update_data(self) -> ReleaseInfo | None:
        """Fetch latest release metadata from GitHub (if configured)."""
        self._refresh_rssi()
        await self._async_try_read_installed_version()
        repo = self.github_repo
        if not repo:
            return None

        url = f"https://api.github.com/repos/{repo}/releases/latest"
        session = async_get_clientsession(self.hass)
        try:
            async with session.get(
                url,
                headers={"Accept": "application/vnd.github+json"},
                timeout=15,
            ) as resp:
                if resp.status == 404:
                    _LOGGER.debug("No releases found for %s", repo)
                    return None
                resp.raise_for_status()
                payload = await resp.json()
        except Exception as err:
            _LOGGER.warning("Failed to check GitHub releases for %s: %s", repo, err)
            return self.data

        assets = payload.get("assets") or []
        matched = None
        for asset in assets:
            name = asset.get("name", "")
            if fnmatch.fnmatch(name.lower(), self.asset_pattern.lower()):
                matched = asset
                break
        if matched is None:
            _LOGGER.debug(
                "Release %s in %s has no asset matching %s",
                payload.get("tag_name"),
                repo,
                self.asset_pattern,
            )
            return None

        tag = str(payload.get("tag_name", "")).lstrip("vV")
        return ReleaseInfo(
            version=tag or matched["name"],
            asset_name=matched["name"],
            download_url=matched["browser_download_url"],
            release_url=payload.get("html_url", f"https://github.com/{repo}/releases"),
            release_notes=payload.get("body") or "",
        )

    async def _async_wait_for_ble_device(self, timeout: int) -> Any:
        """Return BLEDevice immediately if present, or wait for wakeup advertisement."""
        ble_device = bluetooth.async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )
        if ble_device is not None:
            self._refresh_rssi()
            return ble_device

        if timeout <= 0:
            raise BleOtaError(
                f"Device {self.device_name} ({self.address}) is not visible over Bluetooth"
            )

        self._set_status(STATE_WAITING, progress=0)
        _LOGGER.info(
            "Waiting up to %ds for %s (%s) to advertise BLE OTA...",
            timeout,
            self.device_name,
            self.address,
        )

        found_event = asyncio.Event()

        @callback
        def _on_adv(
            service_info: bluetooth.BluetoothServiceInfoBleak,
            _change: bluetooth.BluetoothChange,
        ) -> None:
            if service_info.address.upper() == self.address:
                self.rssi = service_info.rssi
                found_event.set()

        cancel = bluetooth.async_register_callback(
            self.hass,
            _on_adv,
            bluetooth.BluetoothCallbackMatcher(
                address=self.address, connectable=True
            ),
            bluetooth.BluetoothScanningMode.ACTIVE,
        )
        try:
            await asyncio.wait_for(found_event.wait(), timeout=timeout)
        except TimeoutError as err:
            raise BleOtaError(
                f"Timed out after {timeout}s waiting for {self.device_name} ({self.address}). "
                "For battery devices, hold the button for 5s to enter BLE OTA mode."
            ) from err
        finally:
            cancel()

        ble_device = bluetooth.async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )
        if ble_device is None:
            raise BleOtaError(
                f"Device {self.address} advertised but no connectable BLE handle is available"
            )
        return ble_device

    async def async_flash_bytes(
        self,
        firmware: bytes,
        *,
        password_override: str | None = None,
        wait_timeout_override: int | None = None,
        progress_cb: Callable[[int], None] | None = None,
        target_version: str | None = None,
    ) -> FirmwareInfo:
        """Flash raw .ota.bin bytes to the device over Bluetooth."""
        if self._flash_lock.locked():
            raise BleOtaError("An OTA update is already in progress for this device")

        async with self._flash_lock:
            pw = password_override if password_override is not None else self.password
            wait_s = (
                wait_timeout_override
                if wait_timeout_override is not None
                else self.wait_timeout
            )

            try:
                ble_device = await self._async_wait_for_ble_device(wait_s)
                self._set_status(STATE_CONNECTING, progress=0)

                client = await establish_connection(
                    BleakClient,
                    ble_device,
                    self.device_name,
                    max_attempts=3,
                )
                try:
                    if not self.installed_version:
                        rev = await read_firmware_revision(client)
                        if rev:
                            self.installed_version = rev

                    self._set_status(STATE_FLASHING, progress=0)

                    def _on_progress(pct: int) -> None:
                        self._set_status(STATE_FLASHING, progress=pct)
                        if progress_cb is not None:
                            progress_cb(pct)

                    info = await flash_over_ble(
                        client,
                        firmware,
                        pw,
                        chunk_size=self.chunk_size,
                        window_size=self.window_size,
                        progress_cb=_on_progress,
                    )
                finally:
                    try:
                        await client.disconnect()
                    except Exception:
                        pass

                if target_version:
                    self.installed_version = target_version.lstrip("vV")
                    await self._async_save_state()
                elif info.version and not _is_esphome_core_version(info.version):
                    self.installed_version = info.version.lstrip("vV")
                    await self._async_save_state()
                else:
                    # Manual flash without release tag: don't store ESPHome core version
                    # (e.g. 2026.11.2); let next BLE probe read DIS firmware_version.
                    self.installed_version = None
                    await self._async_save_state()
                self._set_status(STATE_DONE, progress=100, error=None)
                return info

            except Exception as err:
                _LOGGER.error("BLE OTA failed for %s: %s", self.device_name, err)
                self._set_status(STATE_ERROR, progress=None, error=str(err))
                raise

    async def async_flash_url(
        self,
        url: str,
        *,
        password_override: str | None = None,
        wait_timeout_override: int | None = None,
        progress_cb: Callable[[int], None] | None = None,
        target_version: str | None = None,
    ) -> FirmwareInfo:
        """Download firmware from an HTTP(S) URL and flash it over BLE."""
        session = async_get_clientsession(self.hass)
        async with session.get(url, timeout=60) as resp:
            resp.raise_for_status()
            firmware = await resp.read()
        return await self.async_flash_bytes(
            firmware,
            password_override=password_override,
            wait_timeout_override=wait_timeout_override,
            progress_cb=progress_cb,
            target_version=target_version,
        )

    async def async_flash_file(
        self,
        file_path: str,
        *,
        password_override: str | None = None,
        wait_timeout_override: int | None = None,
        progress_cb: Callable[[int], None] | None = None,
    ) -> FirmwareInfo:
        """Read firmware from a local file path on the HA host and flash it over BLE."""
        path = Path(file_path)
        if not path.is_file():
            raise BleOtaError(f"Firmware file not found: {file_path}")
        firmware = await self.hass.async_add_executor_job(path.read_bytes)
        return await self.async_flash_bytes(
            firmware,
            password_override=password_override,
            wait_timeout_override=wait_timeout_override,
            progress_cb=progress_cb,
        )
