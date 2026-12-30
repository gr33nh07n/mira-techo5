"""One selected satellite, with transcripts readable by the HA owner."""

import sqlite3
from pathlib import Path

DOMAIN = "mira_kids"
ADDON = "mira-kids"


def journal_folder(hass):
    return Path(hass.config.path(".storage", DOMAIN))


async def async_setup(hass, config):
    import probatio
    from homeassistant.core import SupportsResponse
    from homeassistant.exceptions import HomeAssistantError, Unauthorized
    from homeassistant.helpers.service import async_register_admin_service

    from . import journal

    async def review(call):
        uid = call.context.user_id
        user = await hass.auth.async_get_user(uid) if uid else None
        if not user or not user.is_owner or not user.is_active:
            raise Unauthorized(context=call.context)
        try:
            return await hass.async_add_executor_job(
                journal.review,
                journal_folder(hass),
                call.data["before"],
                call.data["limit"],
            )
        except (OSError, sqlite3.Error, ValueError) as err:
            raise HomeAssistantError("Private transcript storage unavailable") from err

    async_register_admin_service(
        hass,
        DOMAIN,
        "review",
        review,
        schema=probatio.Schema(
            {
                probatio.Optional("before", default=0): probatio.All(
                    probatio.Coerce(int), probatio.Range(min=0, max=2**63 - 1)
                ),
                probatio.Optional("limit", default=30): probatio.All(
                    probatio.Coerce(int), probatio.Range(min=1, max=100)
                ),
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
    return True


async def async_setup_entry(hass, entry):
    from homeassistant.const import Platform

    await hass.config_entries.async_forward_entry_setups(entry, [Platform.CONVERSATION])
    return True


async def async_unload_entry(hass, entry):
    from homeassistant.const import Platform

    return await hass.config_entries.async_unload_platforms(
        entry, [Platform.CONVERSATION]
    )
