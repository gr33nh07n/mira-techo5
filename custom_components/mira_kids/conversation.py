"""A local activity agent for one Alexa profile on one paired Show."""

import asyncio
import json
import secrets
import sqlite3
from contextlib import suppress
from dataclasses import replace
from datetime import UTC, datetime
from time import monotonic

from homeassistant.components import conversation, media_player
from homeassistant.core import HassJob, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import chat_session, intent
from homeassistant.helpers.event import async_track_state_change_event

from . import ADDON, journal, journal_folder, screen
from .activities import DECLINE_WORDS, STOP_WORDS, advance, start, words
from .cue import TurnCue
from .narration import Narration

# A tap can generate eight device messages. Leave room for Stop and status
# within the firmware limit of twenty requests and two events per second.
PAGE_INTERVAL = 0.65
# The Show allows three screen holds, then replenishes one every ten seconds.
HOLD_INTERVAL = 10.0
WAIT = "Please wait a few seconds, then ask to play again."

UNAVAILABLE = "Mira Kids is taking a break. Please try again later."
FAILURES = (OSError, sqlite3.Error, HomeAssistantError, ValueError)


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([MiraKids(entry)])


def fallback_filter(match):
    """Same exclusions as HA's local-first Assist pipeline for control agents."""
    return match.intent.name in (
        intent.INTENT_GET_STATE,
        media_player.INTENT_MEDIA_SEARCH_AND_PLAY,
    )


class MiraKids(conversation.ConversationEntity):
    _attr_name = "Mira Kids"
    _attr_supported_features = conversation.ConversationEntityFeature.CONTROL

    def __init__(self, entry):
        self._attr_unique_id = entry.entry_id
        self.target = entry.data["target"]
        self.fallback = entry.data["fallback"]
        self.lock = asyncio.Lock()
        self.turn = ""
        self.last = None
        self.session = ""
        self.caller = None
        self.expiry = None
        self.clock_overlap = None
        self.heard = None
        self.generation = 0
        self.closed = False
        self.next_page = 0.0
        self.hold_budget_at = 0.0
        # The Show may outlive an HA restart. Until its own three-minute
        # timeout, an existing question could still be asking for an answer.
        self.guard_until = monotonic() + 200
        self.general = None

    @property
    def supported_languages(self):
        return ["en"]

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.cue = TurnCue(self)
        self.audio = Narration(self)
        await self.recover_cue()
        self.async_on_remove(self.hass.async_add_shutdown_job(HassJob(self._shutdown)))
        self.async_on_remove(
            self.hass.bus.async_listen("esphome.techo5_addon", self._tap)
        )
        self.async_on_remove(
            async_track_state_change_event(
                self.hass, [self.target["satellite"]], self._listening
            )
        )

    @callback
    def _listening(self, event):
        state = event.data["new_state"]
        self.audio.satellite(state)
        if state and state.state == "listening":
            self.heard = (self.generation, self.turn)
        elif (
            state
            and state.state == "idle"
            and not self.turn
            and (not self.cue.ident or self.cue.pending)
        ):
            self.cue.retry_now()

    async def recover_cue(self):
        async with self.lock:
            if not self.closed and (not self.turn or self.cue.overridden):
                await self.cue.bind()
                await self.cue.restore()

    async def _shutdown(self):
        self.closed = True
        self.cue.cancel_retry()
        async with self.lock:
            if self.turn:
                await self._close()
            else:
                await self.cue.restore()

    async def async_will_remove_from_hass(self):
        await self._shutdown()
        await super().async_will_remove_from_hass()

    async def _tap(self, event):
        data = event.data
        action = data.get("action")
        if data.get("addon") == "cloud-club":
            # The clock can only start one of three local activities. It never
            # supplies a command, a page, an answer or speech to the agent.
            if (
                event.context.user_id
                or data.get("device_id") != self.target["main"]
                or data.get("name") != "play"
                or action not in ("story", "quiz", "game")
                or self.lock.locked()
            ):
                return
            async with self.lock:
                heard = self.heard

                def ready():
                    return (
                        self.heard is heard
                        and not self.closed
                        and not self.turn
                        and not self.last
                        and not self.audio.reply
                        and self.hass.states.is_state(self.target["satellite"], "idle")
                        and screen.pairing(self.hass, self.target["satellite"])
                        == self.target
                        and 0
                        <= (datetime.now(UTC) - event.time_fired).total_seconds()
                        < 3
                    )

                if ready() and await self._idle() and ready():
                    await self._apply(
                        {"story": "story menu", "quiz": "choose a quiz"}.get(
                            action, action
                        ),
                        "clock",
                        ready,
                    )
            return
        if (
            event.context.user_id
            or data.get("device_id") != self.target["main"]
            or data.get("addon") != ADDON
            or data.get("name") != "tap"
            or not isinstance(action, str)
        ):
            return
        async with self.lock:
            if self.closed or not self.last or data.get("turn") != self.turn:
                return
            if action in self.last.actions() or action in ("timeout", "release"):
                # Drop words waiting for the microphone first. A new voice
                # request in this same loop iteration takes priority over
                # any command we might otherwise send to the speaker.
                self.audio.pending = None
                await asyncio.sleep(0)
                await self._apply(action, "tap")

    async def _expire(self, turn):
        async with self.lock:
            if self.turn == turn:
                await self._apply("timeout", "timer")

    def _reset(self):
        # Invalidate speech queued during a release, including recovery
        # after startup, where the orphaned page has no local turn token.
        self.clock_overlap = None
        self.generation += 1
        # Allow both a choice and an immediate local release to replenish.
        if self.turn:
            self.next_page = max(self.next_page, monotonic() + 2 * PAGE_INTERVAL)
        if self.expiry:
            self.expiry.cancel()
            self.expiry = None
        self.turn = self.session = ""
        self.caller = self.last = None

    async def _close(self):
        self.audio.stop()
        # A failed show may have reached the device. Forget the activity
        # only with a recovery guard, then explicitly release any held page.
        self.guard_until = monotonic() + 200
        try:
            with suppress(*FAILURES):
                result = await screen.command(
                    self.hass, self.target, "finish", {"turn": "active"}
                )
                if result == "ok":
                    self.guard_until = 0
        finally:
            await self._release()

    async def _release(self):
        self.audio.stop()
        try:
            await self.cue.bind()
            await self.cue.restore()
        finally:
            self._reset()

    async def _idle(self):
        if monotonic() >= self.guard_until:
            return True
        try:
            status = await screen.command(
                self.hass, self.target, "status", {"check": "v1"}
            )
        except FAILURES:
            return False
        if status == "kids1 idle":
            self.guard_until = 0
            return True
        # Discard the answer to an orphaned page, even if the close works.
        # Do not keep extending the deadline when disconnection persists.
        deadline = self.guard_until
        await self._close()
        self.guard_until = min(deadline, self.guard_until)
        return False

    async def _apply(self, raw, source, ready=None):
        """Commit the proposed reply before display. Never retry a choice."""
        change = advance(self.last, raw, tap=source in ("tap", "timer"))
        if change is None:
            return None
        prior_heard = self.heard
        interrupted_reply = self.audio.reply
        self.audio.stop()
        audio_generation = self.audio.generation
        if not self.session:
            self.session = secrets.token_hex(8)
        self.general = None
        folder = journal_folder(self.hass)
        row = None
        previous = self.turn
        token = secrets.token_hex(16)
        try:
            if change.state and (wait := self.next_page - monotonic()) > 0:
                await asyncio.sleep(wait)
            if not previous and self.hold_budget_at > monotonic() + 2 * HOLD_INTERVAL:
                change = replace(
                    change, state=None, reason="busy", speech=WAIT, listen=False
                )
            row = await self.hass.async_add_executor_job(
                journal.record, folder, self.session, source, raw, change
            )
            if change.state:
                args = {
                    "turn": token,
                    "page": json.dumps(change.page(), separators=(",", ":")),
                }
                if previous:
                    args["previous"] = previous
                else:
                    await self.cue.begin()
                result = "unconfirmed"
                try:
                    if ready:
                        result = await screen.command(
                            self.hass, self.target, "show", args, ready=ready
                        )
                        if result is None:
                            self.session = ""
                            await self.cue.restore()
                            await self.hass.async_add_executor_job(
                                journal.set_result, folder, row, "superseded"
                            )
                            return None
                    else:
                        result = await screen.command(
                            self.hass, self.target, "show", args
                        )
                finally:
                    # A timed-out request can still have taken the screen.
                    now = monotonic()
                    self.next_page = now + PAGE_INTERVAL
                    if not previous and result is not None:
                        self.hold_budget_at = (
                            max(now, self.hold_budget_at) + HOLD_INTERVAL
                        )
                if result != "ok":
                    raise HomeAssistantError("Screen unavailable")
                status = "screen accepted"
            elif not previous:
                status = "launch deferred"
            else:
                if source != "tap":
                    result = await screen.command(
                        self.hass, self.target, "finish", {"turn": previous}
                    )
                    if result != "ok":
                        raise HomeAssistantError("Close unconfirmed")
                status = "closed"
            await self.hass.async_add_executor_job(
                journal.set_result, folder, row, status
            )
            # A concurrent voice request must still observe the previous turn
            # until the screen and durable delivery record are both complete.
            if change.state:
                if self.expiry:
                    self.expiry.cancel()
                # A physical request can begin while the Show acknowledges
                # the first page. Bind it to this page only.
                self.clock_overlap = (
                    self.heard if ready and self.heard is not prior_heard else None
                )
                self.last, self.turn = change, token
                if (
                    source in ("tap", "clock")
                    and self.audio.generation == audio_generation
                ):
                    self.audio.touch(change.speech, interrupted_reply)
                self.expiry = self.hass.loop.call_later(
                    185, lambda: self.hass.async_create_task(self._expire(token))
                )
            else:
                await self._release()
            return change.speech, change.listen
        except (*FAILURES, asyncio.CancelledError) as exc:
            await self._close()
            if row:
                with suppress(*FAILURES):
                    await self.hass.async_add_executor_job(
                        journal.set_result, folder, row, "unconfirmed"
                    )
            if isinstance(exc, asyncio.CancelledError):
                raise
            return UNAVAILABLE, False

    def _reply(self, user, log, speech, listen=False):
        log.async_add_assistant_content_without_tools(
            conversation.AssistantContent(agent_id=self.entity_id, content=speech)
        )
        response = intent.IntentResponse(language=user.language)
        response.async_set_speech(speech)
        return conversation.ConversationResult(response, user.conversation_id, listen)

    async def _async_handle_message(self, user_input, chat_log):
        user = user_input
        uid = user.context.user_id
        expected = (self.generation, self.turn) if uid else self.heard
        if (
            user.satellite_id != self.target["satellite"]
            or user.device_id != self.target["device"]
        ):
            return self._reply(user, chat_log, UNAVAILABLE)
        if uid:
            actor = await self.hass.auth.async_get_user(uid)
            if not actor or not actor.is_active or not actor.is_admin:
                return self._reply(user, chat_log, UNAVAILABLE)
        async with self.lock:
            # A physical turn must correspond to this satellite's most
            # recent listening event. Consume the request at most once.
            if uid is None:
                if (
                    expected is None
                    or self.heard is not expected
                    or self.audio.request != user.context.id
                ):
                    return self._reply(user, chat_log, UNAVAILABLE)
                self.heard = None
            if self.closed or (self.turn and uid != self.caller):
                return self._reply(user, chat_log, UNAVAILABLE)
            # Stop targets the whole activity, even when a tap has just changed
            # the page. A previous activity or a different caller cannot stop it.
            # A decline can accept a story detail prompt. It belongs to one page.
            explicit_stop = words(user.text) in STOP_WORDS - DECLINE_WORDS
            same_activity_stop = (
                expected[0] == self.generation
                and expected[1]
                and self.turn
                and explicit_stop
            )
            overlap = (
                not uid
                and expected is self.clock_overlap
                and expected[0] == self.generation
                and (explicit_stop or start(words(user.text)))
            )
            if (
                expected != (self.generation, self.turn)
                and not same_activity_stop
                and not overlap
            ):
                return self._reply(
                    user, chat_log, "That screen has changed. Please look again."
                )
            if not self.turn and not await self._idle():
                return self._reply(user, chat_log, UNAVAILABLE)
            if self.turn:
                # Local Stop works offline. Its event may never reach us.
                # Check before journalling a possible non-activity request.
                await asyncio.sleep(0)
                try:
                    status = await screen.command(
                        self.hass, self.target, "status", {"check": "v1"}
                    )
                except FAILURES:
                    await self._close()
                    return self._reply(user, chat_log, UNAVAILABLE)
                if status == "kids1 idle":
                    await self._release()
                    return self._reply(
                        user, chat_log, "That activity has ended. Please ask again."
                    )
            result = await self._apply(user.text, "admin check" if uid else "voice")
            if result is not None:
                if self.turn:
                    self.caller = uid
                    if uid is None:
                        self.audio.voice(user.context)
                return self._reply(user, chat_log, *result)
            return await self._ordinary(user, chat_log)

    async def _ordinary(self, user, chat_log):
        # The satellite reuses its conversation ID. Never forward an activity's
        # chat log (including its previous user messages) to a general agent.
        if self.fallback == self.entity_id:
            return self._reply(user, chat_log, UNAVAILABLE)
        outer = (user.conversation_id, user.context.user_id)
        previous, session_id, follow_up = self.general or (None, None, False)
        if previous != outer:
            session_id, follow_up = None, False
        self.general = None
        # Strict intents and the normal agent need the same target history.
        # Keep both in a fresh HA session separate from children's answers.
        with chat_session.async_get_chat_session(
            self.hass, session_id, context=user.context
        ) as session:
            request = replace(
                user, conversation_id=session.conversation_id, agent_id=self.fallback
            )
            with conversation.async_get_chat_log(
                self.hass, session, request
            ) as history:
                response = None
                if session.conversation_id != session_id:
                    follow_up = False
                if not follow_up and self.fallback != conversation.HOME_ASSISTANT_AGENT:
                    response = await conversation.async_handle_intents(
                        self.hass, request, history, intent_filter=fallback_filter
                    )
                if response is not None:
                    speaker = conversation.HOME_ASSISTANT_AGENT
                    history.async_add_assistant_content_without_tools(
                        conversation.AssistantContent(
                            agent_id=speaker,
                            content=response.speech.get("plain", {}).get("speech", ""),
                        )
                    )
                    more = False
                else:
                    speaker = self.fallback
                    last = history.content[-1]
                    answer = await conversation.async_converse(
                        self.hass,
                        user.text,
                        request.conversation_id,
                        user.context,
                        language=user.language,
                        agent_id=speaker,
                        device_id=user.device_id,
                        satellite_id=user.satellite_id,
                        extra_system_prompt=user.extra_system_prompt,
                    )
                    response, more = answer.response, answer.continue_conversation
                    if history.content[-1] is last:
                        history.async_add_assistant_content_without_tools(
                            conversation.AssistantContent(
                                agent_id=speaker,
                                content=response.speech.get("plain", {}).get(
                                    "speech", ""
                                ),
                            )
                        )
            self.general = (outer, session.conversation_id, more)
        chat_log.async_add_assistant_content_without_tools(
            conversation.AssistantContent(
                agent_id=speaker,
                content=response.speech.get("plain", {}).get("speech", ""),
            )
        )
        return conversation.ConversationResult(response, user.conversation_id, more)
