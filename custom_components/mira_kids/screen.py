"""The only device action Mira uses. Resolve it from the paired satellite."""

import asyncio
import json
import os
import re
from hashlib import sha256

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from . import ADDON, journal, journal_folder


def pairing(hass, satellite):
    entity = er.async_get(hass).async_get(satellite)
    if not (
        entity
        and entity.domain == "assist_satellite"
        and entity.platform == "esphome"
        and entity.config_entry_id
        and entity.device_id
    ):
        return None
    entry = hass.config_entries.async_get_entry(entity.config_entry_id)
    runtime = getattr(entry, "runtime_data", None)
    if not runtime or not runtime.device_info or not runtime.main_device_entry_id:
        return None
    service = runtime.device_info.name.replace("-", "_") + "_addon_command"
    if not hass.services.has_service("esphome", service):
        return None
    return {
        "satellite": satellite,
        "device": entity.device_id,
        "main": runtime.main_device_entry_id,
        "entry": entity.config_entry_id,
        "service": service,
    }


async def _send(hass, target, name, args):
    if pairing(hass, target["satellite"]) != target:
        raise HomeAssistantError("Screen pairing unavailable")
    async with asyncio.timeout(5):
        result = await hass.services.async_call(
            "esphome",
            target["service"],
            {
                "addon": ADDON,
                "command": name,
                "args": json.dumps(args, separators=(",", ":")),
            },
            blocking=True,
            return_response=True,
        )
    if not isinstance(result, dict):
        raise HomeAssistantError("Missing screen reply")
    text = result.get("text")
    if not isinstance(text, str):
        raise HomeAssistantError("Invalid screen reply")
    return text


def _key(folder):
    journal._check(folder.lstat(), True)
    with os.fdopen(
        os.open(folder / "display.pem", os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW),
        "rb",
    ) as f:
        journal._check(os.fstat(f.fileno()))
        try:
            key = load_pem_private_key(f.read(256), None)
        except (TypeError, ValueError, UnsupportedAlgorithm) as err:
            raise HomeAssistantError("Display key unavailable") from err
    if not isinstance(key, Ed25519PrivateKey):
        raise HomeAssistantError("Wrong display key type")
    return key


def sign(key, challenge, name, args):
    # Exact same non-NUL fields as the Go verifier. The JSON string itself
    # travels through ESPHome unchanged. No user input is accepted here.
    fields = [
        "mira-kids-v1",
        challenge,
        name,
        *(args.get(k, "") for k in ("turn", "previous", "page", "say")),
    ]
    if any("\x00" in value for value in fields):
        raise ValueError("Invalid payload")
    return key.sign("\x00".join(fields).encode()).hex()


async def command(hass, target, name, args, *, ready=None):
    key = await hass.async_add_executor_job(_key, journal_folder(hass))
    status = await _send(hass, target, "status", {"check": "v1"})
    reply = re.fullmatch(
        r"kids1 (idle|held|visible) ([0-9a-f]{16}) ([0-9a-f]{32})", status or ""
    )
    if (
        not reply
        or reply[2] != sha256(key.public_key().public_bytes_raw()).hexdigest()[:16]
    ):
        raise HomeAssistantError("Display not paired")
    if name == "status":
        return "kids1 " + reply[1]
    if ready and not ready():
        return None
    return await _send(
        hass, target, name, {**args, "signature": sign(key, reply[3], name, args)}
    )
