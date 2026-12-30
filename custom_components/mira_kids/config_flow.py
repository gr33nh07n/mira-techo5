"""Pair one already-installed add-on with its ESPHome satellite."""

import probatio
from homeassistant import config_entries
from homeassistant.components import conversation
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import selector

from . import DOMAIN, screen


class MiraFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        errors = {}
        if user_input:
            target = screen.pairing(self.hass, user_input["satellite"])
            fallback = user_input["fallback"]
            if not target:
                errors["base"] = "not_connected"
            elif not conversation.async_get_agent(self.hass, fallback):
                errors["base"] = "no_agent"
            else:
                try:
                    state = await screen.command(
                        self.hass, target, "status", {"check": "v1"}
                    )
                except (OSError, HomeAssistantError, ValueError):
                    state = None
                if state == "kids1 idle":
                    await self.async_set_unique_id(target["entry"])
                    self._abort_if_unique_id_configured()
                    return self.async_create_entry(
                        title="Mira Kids", data={"target": target, "fallback": fallback}
                    )
                errors["base"] = "no_addon"
        return self.async_show_form(
            step_id="user",
            data_schema=probatio.Schema(
                {
                    probatio.Required("satellite"): selector.EntitySelector(
                        selector.EntitySelectorConfig(
                            domain="assist_satellite", integration="esphome"
                        )
                    ),
                    probatio.Required("fallback"): selector.EntitySelector(
                        selector.EntitySelectorConfig(domain="conversation")
                    ),
                }
            ),
            errors=errors,
        )
