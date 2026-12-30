"""Cancel only Mira's active reply or its own touch announcement on a paired Show."""

import logging
import re

from aioesphomeapi import (
    APIConnectionError,
    ButtonInfo,
    MediaPlayerCommand,
    MediaPlayerInfo,
    build_device_unique_id,
)
from homeassistant.components import assist_pipeline, media_player, tts
from homeassistant.const import EVENT_CALL_SERVICE
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import target as target_helpers
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util

from . import screen

_LOGGER = logging.getLogger(__name__)


def quiet(value):
    """TECHO5's Playback selector uses whole local hours, including midnight."""
    if value == "Off":
        return False
    match = re.fullmatch(r"(1[0-2]|[1-9]) (AM|PM) – (1[0-2]|[1-9]) (AM|PM)", value)
    if not match:
        return True
    start, end = (int(match[i]) % 12 + 12 * (match[i + 1] == "PM") for i in (1, 3))
    hour = dt_util.now().hour
    return start <= hour < end if start < end else hour >= start or hour < end


class Narration:
    """Assist owns voice replies. A tap uses the separate announcement lane."""

    def __init__(self, owner):
        self.owner = owner
        self.hass = owner.hass
        self.target = owner.target
        self.request = None
        self.generation = 0
        self.displaced = False
        self.pending = None
        self.playing = False
        self.reply = False
        self.player = None
        self.unwatch = None
        self.deadline = 0
        owner.async_on_remove(self.stop)
        owner.async_on_remove(
            self.hass.bus.async_listen(EVENT_CALL_SERVICE, self._service)
        )

    @callback
    def clear(self):
        self.pending = None
        self.reply = False
        self.player = None
        if self.unwatch:
            self.unwatch()
            self.unwatch = None

    @callback
    def _service(self, event):
        # The firmware addresses the latest announcement. Relinquish the
        # right to cancel as soon as another one targets this Show.
        if not (self.request or self.player or self.owner.turn):
            return
        domain, service = event.data.get("domain"), event.data.get("service")
        data = event.data.get("service_data", {})
        if domain == "media_player" and service == "play_media":
            if not data.get("announce"):
                return
        elif (domain, service) not in (
            ("assist_satellite", "announce"),
            ("assist_satellite", "start_conversation"),
            ("assist_satellite", "ask_question"),
            ("tts", "speak"),
        ):
            return
        if domain == "tts":
            data = {"entity_id": data.get("media_player_entity_id")}
        selected = target_helpers.TargetSelection(data)
        if domain == "assist_satellite":
            targets = {self.target["satellite"]}
        else:
            targets = {
                entry.entity_id
                for entry in er.async_entries_for_config_entry(
                    er.async_get(self.hass), self.target["entry"]
                )
                if entry.device_id == self.target["device"]
                and entry.domain == "media_player"
            }
        if "all" in selected.entity_ids:
            if targets and targets <= target_helpers.async_extract_excluded_entity_ids(
                self.hass, selected
            ):
                return
        elif selected.has_any_target:
            found = target_helpers.async_extract_referenced_entity_ids(
                self.hass, selected
            )
            if targets and targets.isdisjoint(
                found.referenced | found.indirectly_referenced
            ):
                return
        self.generation += 1
        self.displaced = True
        self.clear()

    @callback
    def satellite(self, state):
        # HA starts a fresh context at listening. Later state writes can lose
        # it on slow turns, so remember it only until this request ends.
        if state and state.state in ("responding", "processing"):
            self.pending = None
            return
        listening = state and state.state == "listening"
        self.request = state.context.id if listening else None
        self.reply = False
        if not state or state.state != "idle":
            self.generation += 1
            self.displaced = False
            self.clear()
        elif self.pending:
            # A local Stop queued with idle must be able to discard
            # the pending choice before the Show speaks.
            self.hass.loop.call_soon(self._resume)

    @callback
    def _resume(self):
        if self.pending:
            text, self.pending = self.pending, None
            self.touch(text)

    def voice(self, context):
        state = self.hass.states.get(self.target["satellite"])
        self.reply = bool(
            state
            and state.state == "processing"
            and not self.displaced
            and self.request == context.id
        )
        self.deadline = self.hass.loop.time() + 60

    def _control(self, kind, name):
        """Resolve the enabled main-device control again immediately before use."""
        target = self.target
        if screen.pairing(self.hass, target["satellite"]) != target:
            return None
        runtime = self.hass.config_entries.async_get_entry(target["entry"]).runtime_data
        dev = runtime.device_info
        if (
            not getattr(runtime, "available", False)
            or dev.manufacturer != "TECHO5"
            or "(cronos)" not in dev.model
        ):
            return None
        # Older firmware can interpret an announcement STOP as a music STOP.
        version = re.fullmatch(r"v?1\.6\.(\d+)", dev.project_version)
        if not version or int(version[1]) < 91:
            return None
        controls = [
            i
            for i in runtime.info.get(kind, {}).values()
            if i.device_id == 0 and i.name == name
        ]
        if len(controls) != 1:
            return None
        info = controls[0]
        uid = build_device_unique_id(dev.mac_address, info)
        entries = [
            e
            for e in er.async_entries_for_config_entry(
                er.async_get(self.hass), target["entry"]
            )
            if e.platform == "esphome" and not e.disabled
        ]

        def value(entry):
            state = self.hass.states.get(entry.entity_id)
            return (
                state.state
                if state and not state.attributes.get("restored")
                else "unavailable"
            )

        def find(suffix):
            hits = [e for e in entries if e.unique_id.endswith(suffix)]
            return value(hits[0]) if len(hits) == 1 else "unavailable"

        if find("/0/text_sensor/Phone") not in ("Not set up", "Ready", "Connecting"):
            return None
        for entry in entries:
            if (
                entry.device_id == target["device"]
                and entry.unique_id == uid
                and value(entry) != "unavailable"
            ):
                return (
                    runtime.client,
                    info.key,
                    entry.entity_id,
                    find("/3/select/Quiet hours"),
                )
        return None

    @callback
    def _ended(self, event):
        state = event.data["new_state"]
        if event.data["entity_id"] != self.player:
            return
        # Replacing a story first stops the old one. Its late idle can
        # precede the new playing receipt. Stop must work between them.
        if state and state.state == "playing":
            self.playing = True
        elif self.playing or not state or state.state == "unavailable":
            self.clear()

    def touch(self, text, interrupted_reply=False):
        """Start one interruptible announcement without replacing the music."""
        state = self.hass.states.get(self.target["satellite"])
        if not state or self.displaced or self.owner.closed:
            return
        if state.state == "listening":
            self.pending = text
            return
        if state.state != "idle" and not (
            interrupted_reply and state.state in ("processing", "responding")
        ):
            return
        try:
            control = self._control(MediaPlayerInfo, "Speaker")
            if not control:
                return
            client, key, player, window = control
            if quiet(window):
                return
            pipelines = [
                p
                for p in assist_pipeline.async_get_pipelines(self.hass)
                if p.conversation_engine == self.owner.entity_id
            ]
            if (
                len(pipelines) != 1
                or not (engine := pipelines[0].tts_engine)
                or not tts.async_resolve_engine(self.hass, engine)
            ):
                return
            pipeline = pipelines[0]
            options = {
                "preferred_format": "wav",
                "preferred_sample_rate": 48000,
                "preferred_sample_channels": 1,
                "preferred_sample_bytes": 2,
            }
            if pipeline.tts_voice:
                options["voice"] = pipeline.tts_voice
            stream = tts.async_create_stream(
                self.hass,
                engine=engine,
                language=pipeline.tts_language,
                options=options,
            )
            stream.async_set_message(text)
            url = media_player.async_process_play_media_url(self.hass, stream.url)
            client.media_player_command(
                key, media_url=url, announcement=True, device_id=0
            )
            self.player = player
            self.playing = False
            self.deadline = self.hass.loop.time() + 60
            self.unwatch = async_track_state_change_event(
                self.hass, [player], self._ended
            )
        except (APIConnectionError, HomeAssistantError, KeyError, OSError, ValueError):
            self.clear()
            _LOGGER.warning("Mira Kids touch narration unavailable")

    def stop(self):
        """Do not retry. A later stop could address somebody else's turn."""
        player, reply = self.player, self.reply
        self.clear()
        if self.hass.loop.time() >= self.deadline:
            return
        try:
            if player:
                control = self._control(MediaPlayerInfo, "Speaker")
                if control and control[2] == player:
                    control[0].media_player_command(
                        control[1],
                        command=MediaPlayerCommand.STOP,
                        announcement=True,
                        device_id=0,
                    )
            elif reply:
                state = self.hass.states.get(self.target["satellite"])
                if (
                    state
                    and state.state in ("processing", "responding")
                    and (control := self._control(ButtonInfo, "Cancel request"))
                ):
                    control[0].button_command(control[1], device_id=0)
        except (APIConnectionError, HomeAssistantError, KeyError, OSError, ValueError):
            _LOGGER.warning("Mira Kids could not send the speech stop")
