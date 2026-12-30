"""Use the edge light only while the paired Show displays an activity."""

import asyncio
import logging
import sqlite3

from homeassistant.const import EVENT_SERVICE_REGISTERED
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event

from . import journal, journal_folder, screen

CUE = "Cue light"
ORB = "Orb"
RETRY = 5
ACK_GRACE = 15
_LOGGER = logging.getLogger(__name__)


class TurnCue:
    """The conversation lock serialises all changes, including recovery."""

    def __init__(self, owner):
        self.owner = owner
        self.hass = owner.hass
        self.target = owner.target
        self.ident = None
        self.pending = None
        self.overridden = False
        self.uncertain_until = 0.0
        self.retry = None
        self.retry_delay = RETRY
        owner.async_on_remove(
            self.hass.bus.async_listen(EVENT_SERVICE_REGISTERED, self._registered)
        )

    @callback
    def _registered(self, event):
        if (not self.ident or self.pending) and (
            (event.data["domain"], event.data["service"])
            in (("esphome", self.target["service"]), ("select", "select_option"))
        ):
            self.retry_now()

    @callback
    def cancel_retry(self):
        if self.retry:
            self.retry.cancel()
            self.retry = None

    @callback
    def retry_now(self):
        self.cancel_retry()
        if not self.owner.closed:
            self.hass.async_create_task(self.owner.recover_cue())

    def _retry_later(self):
        if not self.retry and not self.owner.closed:
            self.retry = self.hass.loop.call_later(self.retry_delay, self.retry_now)
            self.retry_delay = min(300, 2 * self.retry_delay)

    def _selector(self):
        matches = [
            entry
            for entry in er.async_entries_for_config_entry(
                er.async_get(self.hass), self.target["entry"]
            )
            if entry.platform == "esphome"
            and entry.domain == "select"
            and not entry.disabled
            and entry.device_id == self.target["device"]
            and entry.unique_id.endswith("/0/select/Turn screen")
        ]
        return matches[0] if len(matches) == 1 else None

    async def _claim(self, pending=None):
        self.pending = await self.hass.async_add_executor_job(
            journal.display_claim, journal_folder(self.hass), self.ident, pending
        )

    async def bind(self):
        if self.ident:
            return
        selector = self._selector()
        if not selector:
            self._retry_later()
            return
        self.cancel_retry()
        self.retry_delay = RETRY
        self.ident = selector.id
        try:
            await self._claim()
        except (OSError, sqlite3.Error):
            self.ident = None
            self._retry_later()
            _LOGGER.warning("Mira Kids could not read the saved turn screen")
            return
        if self.pending:
            self.uncertain_until = self.hass.loop.time() + ACK_GRACE
        self.owner.async_on_remove(
            async_track_state_change_event(
                self.hass, [selector.entity_id], self._changed
            )
        )

    @callback
    def _changed(self, event):
        if not self.pending:
            return
        old, new = event.data["old_state"], event.data["new_state"]
        if (
            not new
            or new.attributes.get("restored")
            or new.state not in new.attributes.get("options", ())
        ):
            return
        if new.state == CUE:
            self.uncertain_until = 0.0
        elif (
            not self.uncertain_until
            or new.state != self.pending
            or (old and not old.attributes.get("restored") and old.state == CUE)
        ):
            # Respect an intervening manual change, including a different
            # style first seen when the Show comes back online.
            self.overridden = True
        if self.overridden or not self.owner.turn:
            self.retry_now()

    def _state(self):
        entry = self._selector()
        if (
            not entry
            or entry.id != self.ident
            or screen.pairing(self.hass, self.target["satellite"]) != self.target
        ):
            return None
        state = self.hass.states.get(entry.entity_id)
        if (
            state
            and not state.attributes.get("restored")
            and state.state in state.attributes.get("options", ())
        ):
            return state
        return None

    async def _select(self, current, option):
        if option not in current.attributes["options"]:
            return False
        async with asyncio.timeout(2):
            await self.hass.services.async_call(
                "select",
                "select_option",
                {"entity_id": current.entity_id, "option": option},
                blocking=True,
            )
            while True:
                state = self._state()
                if not state or state.state != current.state:
                    return bool(state and state.state == option)
                await asyncio.sleep(0.05)

    async def begin(self):
        await self.bind()
        if not self.ident or self.pending:
            return
        state = self._state()
        if (
            not state
            or state.state not in (ORB, "Rainbow")
            or CUE not in state.attributes["options"]
        ):
            return
        self.overridden = False
        self.retry_delay = RETRY
        await self._claim(state.state)
        if self._state() is not state:
            await self._claim(False)
            return
        self.uncertain_until = self.hass.loop.time() + ACK_GRACE
        if not await self._select(state, CUE):
            raise HomeAssistantError("Display cue unavailable")
        self.uncertain_until = 0.0

    async def restore(self):
        if not self.pending:
            return
        try:
            state = self._state()
            if not self.overridden:
                if not state:
                    return
                # A timeout can precede the actual state change. Wait for
                # the late Cue before relinquishing the original selection.
                if (
                    state.state == self.pending
                    and self.hass.loop.time() < self.uncertain_until
                ):
                    return
                if state.state == CUE:
                    self.uncertain_until = 0.0
                    if not await self._select(state, self.pending):
                        return
            await self._claim(False)
        except (OSError, sqlite3.Error, HomeAssistantError, ValueError):
            _LOGGER.warning("Mira Kids could not confirm the saved turn screen")
        finally:
            if self.pending:
                self._retry_later()
            else:
                self.cancel_retry()
