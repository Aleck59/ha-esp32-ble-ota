"""Unit tests for the ESP32 BLE OTA wire protocol and Bleak client."""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
import struct
import sys
import types
import unittest

# Load const.py and protocol.py directly without importing Home Assistant
COMP_DIR = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "esp32_ble_ota"
)

pkg = types.ModuleType("esp32_ble_ota")
pkg.__path__ = [str(COMP_DIR)]
sys.modules["esp32_ble_ota"] = pkg

for mod_name in ("const", "protocol"):
    spec = importlib.util.spec_from_file_location(
        f"esp32_ble_ota.{mod_name}", COMP_DIR / f"{mod_name}.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[f"esp32_ble_ota.{mod_name}"] = mod
    spec.loader.exec_module(mod)

const = sys.modules["esp32_ble_ota.const"]
proto = sys.modules["esp32_ble_ota.protocol"]


def make_fake_esp_image(
    size: int = 8192,
    version: str = "1.2.3",
    project: str = "domofon-button",
    idf: str = "v5.5.4",
) -> bytes:
    """Construct a valid ESP-IDF esp_app_desc_t firmware binary."""
    buf = bytearray(size)
    buf[0] = const.ESP_IMAGE_MAGIC
    struct.pack_into("<I", buf, 32, const.APP_DESC_MAGIC)
    buf[48 : 48 + len(version)] = version.encode("utf-8")
    buf[80 : 80 + len(project)] = project.encode("utf-8")
    buf[144 : 144 + len(idf)] = idf.encode("utf-8")
    for i in range(256, size):
        buf[i] = (i * 37 + 13) & 0xFF
    return bytes(buf)


class MockBleakOtaDevice:
    """Faithful in-memory simulation of esp32_ble_ota.cpp GATT server."""

    def __init__(
        self,
        password: str = "OeN12345",
        mtu_size: int = 247,
        inject_nack_seq: int | None = None,
    ) -> None:
        self.password = password.encode("utf-8")
        self.mtu_size = mtu_size
        self.inject_nack_seq = inject_nack_seq
        self._nack_injected = False
        self._status_cb = None
        self.received = bytearray()
        self.expected_size = 0
        self.expected_crc = 0
        self.next_seq = 0
        self.committed = False

    def _notify(self, payload: bytes) -> None:
        if self._status_cb is not None:
            self._status_cb(const.STATUS_UUID, bytearray(payload))

    async def start_notify(self, uuid: str, cb) -> None:
        assert uuid == const.STATUS_UUID
        self._status_cb = cb

    async def stop_notify(self, uuid: str) -> None:
        assert uuid == const.STATUS_UUID
        self._status_cb = None

    async def write_gatt_char(
        self, uuid: str, data: bytes, response: bool = False
    ) -> None:
        if uuid == const.CONTROL_UUID:
            cmd = data[0]
            if cmd == const.CTRL_BEGIN:
                total_size, total_crc, pw_len = struct.unpack_from("<IIB", data, 1)
                pw = data[10 : 10 + pw_len]
                if self.password and pw != self.password:
                    self._notify(bytes([const.STATUS_ERROR, const.ERR_BAD_PASSWORD]))
                    return
                self.expected_size = total_size
                self.expected_crc = total_crc
                self.received = bytearray()
                self.next_seq = 0
                self._notify(struct.pack("<BH", const.STATUS_ACK, 0xFFFF))
            elif cmd == const.CTRL_COMMIT:
                if len(self.received) != self.expected_size:
                    self._notify(bytes([const.STATUS_ERROR, const.ERR_SIZE_MISMATCH]))
                    return
                if proto.crc32_bytes(self.received) != self.expected_crc:
                    self._notify(bytes([const.STATUS_ERROR, const.ERR_FINAL_CRC_FAIL]))
                    return
                self.committed = True
                self._notify(bytes([const.STATUS_PROGRESS, 100]))
                self._notify(bytes([const.STATUS_DONE]))
        elif uuid == const.DATA_UUID:
            seq, chunk_len, chunk_crc = struct.unpack_from("<HHI", data, 0)
            payload = data[8:]
            assert len(payload) == chunk_len
            if self.inject_nack_seq == seq and not self._nack_injected:
                self._nack_injected = True
                self._notify(
                    struct.pack("<BHB", const.STATUS_NACK, seq, const.ERR_CRC_MISMATCH)
                )
                return
            if seq != self.next_seq:
                self._notify(
                    struct.pack("<BHB", const.STATUS_NACK, seq, const.ERR_SEQ_ERROR)
                )
                return
            if proto.crc32_bytes(payload) != chunk_crc:
                self._notify(
                    struct.pack("<BHB", const.STATUS_NACK, seq, const.ERR_CRC_MISMATCH)
                )
                return
            self.received.extend(payload)
            self.next_seq += 1
            self._notify(struct.pack("<BH", const.STATUS_ACK, seq))


class TestBleOtaProtocol(unittest.TestCase):
    def test_validate_firmware_ok(self) -> None:
        img = make_fake_esp_image(size=6000, version="2.0.1", project="domofon-h2")
        info = proto.validate_firmware(img)
        self.assertEqual(info.size, 6000)
        self.assertEqual(info.version, "2.0.1")
        self.assertEqual(info.project, "domofon-h2")
        self.assertEqual(info.idf_version, "v5.5.4")

    def test_validate_firmware_rejects_bad_magic(self) -> None:
        bad = bytearray(make_fake_esp_image())
        bad[0] = 0x00
        with self.assertRaises(proto.BleOtaError):
            proto.validate_firmware(bytes(bad))

    def test_flash_end_to_end_with_nack_retry_and_mtu_clamp(self) -> None:
        img = make_fake_esp_image(size=7000)
        dev = MockBleakOtaDevice(password="OeN12345", mtu_size=185, inject_nack_seq=5)
        progress_values: list[int] = []

        info = asyncio.run(
            proto.flash_over_ble(
                dev,
                img,
                "OeN12345",
                chunk_size=400,  # will be auto-clamped by MTU=185 -> 174
                window_size=4,
                progress_cb=progress_values.append,
            )
        )
        self.assertTrue(dev.committed)
        self.assertEqual(bytes(dev.received), img)
        self.assertEqual(info.version, "1.2.3")
        self.assertEqual(progress_values[-1], 100)

    def test_flash_wrong_password_fails(self) -> None:
        img = make_fake_esp_image(size=5000)
        dev = MockBleakOtaDevice(password="Secret123")
        with self.assertRaises(proto.BleOtaError) as ctx:
            asyncio.run(proto.flash_over_ble(dev, img, "WrongPass"))
        self.assertIn("password", str(ctx.exception).lower())

    def test_validate_real_smart_osmos_bin_if_present(self) -> None:
        real_bin = Path(r"C:\Users\Sasha\Downloads\smart-osmos-h2.ota.bin")
        if real_bin.is_file():
            info = proto.validate_firmware(real_bin.read_bytes())
            self.assertGreater(info.size, 100_000)
            self.assertTrue(info.project)


if __name__ == "__main__":
    unittest.main()
