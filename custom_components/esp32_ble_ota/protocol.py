"""ESP32 BLE OTA wire protocol and Bleak transfer client.

Byte-for-byte compatible with esp32_ble_ota (slynn1324 / Aleck59/smart_osmos).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import logging
import struct
import zlib
from typing import Any

from .const import (
    APP_DESC_MAGIC,
    CONTROL_UUID,
    CTRL_ABORT,
    CTRL_BEGIN,
    CTRL_COMMIT,
    DATA_UUID,
    DEFAULT_ACK_TIMEOUT,
    DEFAULT_CHUNK_SIZE,
    DEFAULT_MAX_RETRIES,
    DEFAULT_WINDOW_SIZE,
    DIS_FIRMWARE_REV_UUID,
    ERROR_DESCRIPTIONS,
    ESP_IMAGE_MAGIC,
    MIN_FIRMWARE_SIZE,
    STATUS_ACK,
    STATUS_DONE,
    STATUS_ERROR,
    STATUS_NACK,
    STATUS_PROGRESS,
    STATUS_UUID,
)

_LOGGER = logging.getLogger(__name__)


class BleOtaError(Exception):
    """Error raised during BLE OTA validation or transfer."""


@dataclass(frozen=True)
class FirmwareInfo:
    """Metadata parsed from an ESP-IDF esp_app_desc_t header."""

    size: int
    crc32: int
    version: str
    project: str
    idf_version: str


@dataclass(frozen=True)
class StatusPacket:
    """Decoded STATUS notification from the device."""

    kind: int
    seq: int = 0
    code: int = 0
    progress: int = 0


def crc32_bytes(data: bytes | memoryview) -> int:
    """Compute standard ISO 3309 / Ethernet CRC-32 (unsigned 32-bit)."""
    return zlib.crc32(data) & 0xFFFFFFFF


def _cstr(data: bytes, offset: int, length: int) -> str:
    chunk = data[offset : offset + length]
    nul = chunk.find(b"\x00")
    if nul != -1:
        chunk = chunk[:nul]
    return chunk.decode("utf-8", errors="replace").strip()


def validate_firmware(data: bytes) -> FirmwareInfo:
    """Validate an ESP-IDF OTA binary image and return its header metadata."""
    if len(data) < MIN_FIRMWARE_SIZE:
        raise BleOtaError(
            f"Firmware file is too small ({len(data)} bytes); expected an ESP-IDF .ota.bin image"
        )
    if data[0] != ESP_IMAGE_MAGIC:
        raise BleOtaError(
            f"Invalid ESP image magic 0x{data[0]:02X} (expected 0xE9). "
            "Make sure you selected firmware.ota.bin, not firmware.factory.bin"
        )
    app_magic = struct.unpack_from("<I", data, 32)[0]
    if app_magic != APP_DESC_MAGIC:
        raise BleOtaError(
            f"Invalid esp_app_desc magic 0x{app_magic:08X} (expected 0x{APP_DESC_MAGIC:08X})"
        )
    return FirmwareInfo(
        size=len(data),
        crc32=crc32_bytes(data),
        version=_cstr(data, 48, 32),
        project=_cstr(data, 80, 32),
        idf_version=_cstr(data, 144, 32),
    )


def describe_error(code: int) -> str:
    """Return a human-readable description for a device error code."""
    return ERROR_DESCRIPTIONS.get(code, f"Unknown error code 0x{code:02X}")


def build_begin_packet(total_size: int, total_crc: int, password: str) -> bytes:
    """Build CONTROL OTA_BEGIN packet."""
    pw = password.encode("utf-8")
    if len(pw) > 64:
        raise BleOtaError("OTA password must be at most 64 UTF-8 bytes")
    return struct.pack("<BIIB", CTRL_BEGIN, total_size, total_crc, len(pw)) + pw


def build_data_packet(seq: int, payload: bytes | memoryview) -> bytes:
    """Build DATA chunk packet: [2B seq][2B len][4B crc32][payload]."""
    return struct.pack("<HHI", seq, len(payload), crc32_bytes(payload)) + bytes(payload)


def parse_status_packet(raw: bytes | bytearray) -> StatusPacket:
    """Parse a STATUS notification payload from the device."""
    if not raw:
        raise BleOtaError("Received empty STATUS notification")
    kind = raw[0]
    if kind == STATUS_ACK and len(raw) >= 3:
        seq = struct.unpack_from("<H", raw, 1)[0]
        return StatusPacket(kind=kind, seq=seq)
    if kind == STATUS_NACK and len(raw) >= 3:
        seq = struct.unpack_from("<H", raw, 1)[0]
        code = raw[3] if len(raw) >= 4 else 0xFF
        return StatusPacket(kind=kind, seq=seq, code=code)
    if kind == STATUS_PROGRESS and len(raw) >= 2:
        return StatusPacket(kind=kind, progress=raw[1])
    if kind == STATUS_DONE:
        return StatusPacket(kind=kind)
    if kind == STATUS_ERROR and len(raw) >= 2:
        return StatusPacket(kind=kind, code=raw[1])
    raise BleOtaError(f"Malformed STATUS packet: {bytes(raw).hex()}")


async def read_firmware_revision(client: Any) -> str | None:
    """Best-effort read of BLE Device Information Firmware Revision String."""
    try:
        raw = await client.read_gatt_char(DIS_FIRMWARE_REV_UUID)
    except Exception:
        return None
    if not raw:
        return None
    return bytes(raw).decode("utf-8", errors="replace").strip("\x00 ").strip() or None


async def flash_over_ble(
    client: Any,
    firmware: bytes,
    password: str,
    *,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    window_size: int = DEFAULT_WINDOW_SIZE,
    ack_timeout: float = DEFAULT_ACK_TIMEOUT,
    max_retries: int = DEFAULT_MAX_RETRIES,
    progress_cb: Callable[[int], None] | None = None,
) -> FirmwareInfo:
    """Execute the full esp32_ble_ota transfer over an already-connected BleakClient."""
    info = validate_firmware(firmware)

    # Respect negotiated BLE MTU (leave 3 bytes ATT overhead + 8 bytes DATA header).
    mtu = getattr(client, "mtu_size", 247) or 247
    max_payload = max(64, min(500, mtu - 11))
    eff_chunk = max(64, min(chunk_size, max_payload))
    eff_window = max(1, min(16, window_size))

    _LOGGER.info(
        "Starting BLE OTA: project=%s version=%s size=%d crc=0x%08X chunk=%d (mtu=%d) window=%d",
        info.project,
        info.version,
        info.size,
        info.crc32,
        eff_chunk,
        mtu,
        eff_window,
    )

    queue: asyncio.Queue[StatusPacket | Exception] = asyncio.Queue()

    def _on_status(_sender: Any, data: bytearray) -> None:
        try:
            queue.put_nowait(parse_status_packet(data))
        except Exception as err:
            queue.put_nowait(err)

    async def _next_status() -> StatusPacket:
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=ack_timeout)
            except TimeoutError as err:
                raise BleOtaError(
                    f"Device did not respond within {ack_timeout:.0f}s"
                ) from err
            if isinstance(item, Exception):
                raise item
            if item.kind == STATUS_PROGRESS:
                _LOGGER.debug("Device reported %d%% written", item.progress)
                continue
            return item

    await client.start_notify(STATUS_UUID, _on_status)
    try:
        # 1. OTA_BEGIN
        begin_pkt = build_begin_packet(info.size, info.crc32, password)
        await client.write_gatt_char(CONTROL_UUID, begin_pkt, response=True)

        resp = await _next_status()
        if resp.kind == STATUS_ERROR:
            raise BleOtaError(f"OTA_BEGIN rejected: {describe_error(resp.code)}")
        if resp.kind != STATUS_ACK:
            raise BleOtaError(f"Unexpected response to OTA_BEGIN: {resp}")

        # 2. Chunked DATA transfer with sliding window + NACK retry
        view = memoryview(firmware)
        total_chunks = (info.size + eff_chunk - 1) // eff_chunk
        sent = 0
        acked = 0
        last_pct = -1
        retries: dict[int, int] = {}

        while acked < total_chunks:
            while sent < total_chunks and (sent - acked) < eff_window:
                start = sent * eff_chunk
                pkt = build_data_packet(sent, view[start : start + eff_chunk])
                await client.write_gatt_char(DATA_UUID, pkt, response=False)
                sent += 1

            resp = await _next_status()
            if resp.kind == STATUS_ACK:
                acked = resp.seq + 1
                pct = min(99, int(acked * 100 // total_chunks))
                if pct != last_pct:
                    last_pct = pct
                    if progress_cb is not None:
                        progress_cb(pct)
            elif resp.kind == STATUS_NACK:
                count = retries.get(resp.seq, 0) + 1
                retries[resp.seq] = count
                if count > max_retries:
                    raise BleOtaError(
                        f"Chunk {resp.seq} rejected {count} times: {describe_error(resp.code)}"
                    )
                _LOGGER.warning(
                    "NACK seq=%d (%s), retry %d/%d",
                    resp.seq,
                    describe_error(resp.code),
                    count,
                    max_retries,
                )
                # Rewind window to the rejected sequence number
                sent = resp.seq
                acked = resp.seq
                # Drain any stale queued responses from in-flight window packets
                while not queue.empty():
                    queue.get_nowait()
                await asyncio.sleep(0.05)
            elif resp.kind == STATUS_ERROR:
                raise BleOtaError(f"Device error during transfer: {describe_error(resp.code)}")
            else:
                raise BleOtaError(f"Unexpected STATUS packet during transfer: {resp}")

        # 3. OTA_COMMIT
        await client.write_gatt_char(CONTROL_UUID, bytes([CTRL_COMMIT]), response=True)
        done = await _next_status()
        if done.kind == STATUS_ERROR:
            raise BleOtaError(f"OTA_COMMIT failed: {describe_error(done.code)}")
        if done.kind != STATUS_DONE:
            raise BleOtaError(f"Expected DONE after OTA_COMMIT, got {done}")

        if progress_cb is not None:
            progress_cb(100)
        _LOGGER.info("BLE OTA complete: %s v%s", info.project, info.version)
        return info

    except asyncio.CancelledError:
        try:
            await client.write_gatt_char(CONTROL_UUID, bytes([CTRL_ABORT]), response=True)
        except Exception:
            pass
        raise
    finally:
        try:
            await client.stop_notify(STATUS_UUID)
        except Exception:
            pass
