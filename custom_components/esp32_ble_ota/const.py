"""Constants for the ESP32 BLE OTA integration."""

from __future__ import annotations

DOMAIN = "esp32_ble_ota"

# GATT UUIDs matching esp32_ble_ota (slynn1324 / Aleck59/smart_osmos)
SERVICE_UUID = "424f5441-0001-1000-8000-00805f9b34fb"
CONTROL_UUID = "424f5441-0002-1000-8000-00805f9b34fb"
DATA_UUID = "424f5442-0003-1000-8000-00805f9b34fb"
STATUS_UUID = "424f5443-0004-1000-8000-00805f9b34fb"

# Standard BLE Device Information Service -> Firmware Revision String
DIS_FIRMWARE_REV_UUID = "00002a26-0000-1000-8000-00805f9b34fb"

# Wire protocol opcodes
CTRL_BEGIN = 0x01
CTRL_ABORT = 0x02
CTRL_COMMIT = 0x03

STATUS_ACK = 0x01
STATUS_NACK = 0x02
STATUS_PROGRESS = 0x03
STATUS_DONE = 0x04
STATUS_ERROR = 0x05

# Firmware error codes (from esp32_ble_ota.h)
ERR_CRC_MISMATCH = 0x01
ERR_SEQ_ERROR = 0x02
ERR_WRITE_FAILED = 0x03
ERR_FINAL_CRC_FAIL = 0x04
ERR_SIZE_MISMATCH = 0x05
ERR_BEGIN_FAILED = 0x06
ERR_TIMEOUT = 0x07
ERR_BAD_PASSWORD = 0x08
ERR_INTERNAL = 0x0F

ERROR_DESCRIPTIONS: dict[int, str] = {
    ERR_CRC_MISMATCH: "Chunk CRC-32 mismatch",
    ERR_SEQ_ERROR: "Unexpected chunk sequence number",
    ERR_WRITE_FAILED: "Flash write failed on device",
    ERR_FINAL_CRC_FAIL: "Final whole-image CRC-32 mismatch",
    ERR_SIZE_MISMATCH: "Written size does not match declared total size",
    ERR_BEGIN_FAILED: "OTA backend begin() failed (check partitions)",
    ERR_TIMEOUT: "Device timed out waiting for data",
    ERR_BAD_PASSWORD: "Wrong OTA password",
    ERR_INTERNAL: "Internal OTA error on device",
}

# ESP-IDF image header constants
ESP_IMAGE_MAGIC = 0xE9
APP_DESC_MAGIC = 0xABCD5432
MIN_FIRMWARE_SIZE = 4096

# Config entry keys
CONF_ADDRESS = "address"
CONF_NAME = "name"
CONF_PASSWORD = "password"
CONF_GITHUB_REPO = "github_repo"
CONF_ASSET_PATTERN = "asset_pattern"
CONF_CHUNK_SIZE = "chunk_size"
CONF_WINDOW_SIZE = "window_size"
CONF_WAIT_TIMEOUT = "wait_timeout"

# Defaults
DEFAULT_PASSWORD = "OeN12345"
DEFAULT_ASSET_PATTERN = "*.ota.bin"
DEFAULT_CHUNK_SIZE = 240
DEFAULT_WINDOW_SIZE = 4
DEFAULT_WAIT_TIMEOUT = 90
DEFAULT_ACK_TIMEOUT = 10.0
DEFAULT_MAX_RETRIES = 3

# Service names & fields
SERVICE_FLASH = "flash"
ATTR_URL = "url"
ATTR_FILE_PATH = "file_path"
ATTR_PASSWORD = "password"
ATTR_WAIT_TIMEOUT = "wait_timeout"

# Coordinator states
STATE_IDLE = "idle"
STATE_WAITING = "waiting_for_device"
STATE_CONNECTING = "connecting"
STATE_FLASHING = "flashing"
STATE_DONE = "done"
STATE_ERROR = "error"

GITHUB_POLL_INTERVAL_MINUTES = 30
