"""Home Assistant Core with its real event bus, chat log and service registry.

The paired device, authentication fixtures and normal agent are fictional.
"""

import asyncio
import json
import secrets
import tempfile
import unittest
from hashlib import sha256
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from homeassistant.components import conversation
from homeassistant.core import Context, HomeAssistant, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.helpers import chat_session, intent

from custom_components import mira_kids
from custom_components.mira_kids import journal, screen
from custom_components.mira_kids.conversation import UNAVAILABLE, MiraKids

SAT = "assist_satellite.fiction"
DEVICE = "screen_test"
SERVICE = "fiction_addon_command"


class Agent(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.h = HomeAssistant(folder.name)
        self.addCleanup(self.h.import_executor.shutdown)
        self.store = mira_kids.journal_folder(self.h)
        self.store.parent.mkdir(exist_ok=True)
        self.store.mkdir(mode=0o700)
        private = Ed25519PrivateKey.generate()
        public = private.public_key()
        keyfile = self.store / "display.pem"
        keyfile.write_bytes(
            private.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        keyfile.chmod(0o600)
        self.fingerprint = sha256(public.public_bytes_raw()).hexdigest()[:16]
        self.display = "idle"
        self.h.auth = NS(
            async_get_user=AsyncMock(
                side_effect=lambda key: NS(
                    is_active=True,
                    is_owner=key == "owner",
                    is_admin=key in ("owner", "admin"),
                    system_generated=False,
                )
            )
        )
        self.h.config_entries = NS(
            async_get_entry=lambda key: NS(
                runtime_data=NS(
                    main_device_entry_id=DEVICE, device_info=NS(name="fiction")
                )
            )
        )
        registry = NS(
            async_get=lambda key: NS(
                domain="assist_satellite",
                platform="esphome",
                config_entry_id="fiction",
                device_id=DEVICE,
            )
        )
        self.enterContext(patch.object(screen.er, "async_get", return_value=registry))
        self.style = NS(
            domain="select",
            platform="esphome",
            disabled=False,
            id="fake-style",
            entity_id="select.fixture_style",
            device_id=DEVICE,
            unique_id="fixture/0/select/Turn screen",
        )
        self.enterContext(
            patch.object(
                screen.er, "async_entries_for_config_entry", return_value=[self.style]
            )
        )
        self.enterContext(
            patch("custom_components.mira_kids.conversation.PAGE_INTERVAL", 0)
        )
        self.enterContext(
            patch("custom_components.mira_kids.conversation.HOLD_INTERVAL", 0)
        )
        self.styles = []
        self.set_style("Orb")

        async def change_style(call):
            self.assertEqual(call.data["entity_id"], self.style.entity_id)
            self.styles.append(call.data["option"])
            self.set_style(call.data["option"])

        self.h.services.async_register("select", "select_option", change_style)
        self.calls = []
        self.fail_show = False

        async def command(call):
            self.assertEqual(call.data["addon"], "mira-kids")
            data = json.loads(call.data["args"])
            action = call.data["command"]
            if action == "status":
                self.challenge = secrets.token_hex(16)
                return {
                    "text": f"kids1 {self.display} {self.fingerprint} {self.challenge}"
                }
            fields = [
                "mira-kids-v1",
                self.challenge,
                action,
                *(data.get(k, "") for k in ("turn", "previous", "page", "say")),
            ]
            public.verify(bytes.fromhex(data["signature"]), "\0".join(fields).encode())
            if action == "show" and (
                (self.display == "idle") != ("previous" not in data)
            ):
                raise HomeAssistantError("stale")
            self.display = "visible" if action == "show" else "idle"
            self.calls.append((action, data))
            if self.fail_show and call.data["command"] == "show":
                raise HomeAssistantError("unavailable")
            return {"text": "ok"}

        self.h.services.async_register(
            "esphome", SERVICE, command, supports_response=SupportsResponse.ONLY
        )
        target = screen.pairing(self.h, SAT)
        self.assertEqual(target["service"], SERVICE)
        self.entry = NS(
            entry_id="test_game",
            data={"target": target, "fallback": "conversation.ordinary"},
        )
        self.agent = MiraKids(self.entry)
        self.agent.hass = self.h
        self.agent.entity_id = "conversation.mira_kids"
        self.called = self.enterContext(
            patch.object(conversation, "async_handle_intents", return_value=None)
        )
        self.general = self.enterContext(
            patch.object(conversation, "async_converse", side_effect=self.ordinary)
        )
        await mira_kids.async_setup(self.h, {})
        await self.agent.async_added_to_hass()

    async def asyncTearDown(self):
        await self.agent.async_will_remove_from_hass()
        await self.h.async_block_till_done()

    async def ordinary(self, hass, text, conversation_id, context, **kwargs):
        response = intent.IntentResponse(language="en")
        response.async_set_speech("From home")
        return conversation.ConversationResult(response, "outer_fixture")

    async def speak(
        self, text, sat=SAT, device=DEVICE, user=None, thread=None, context=None
    ):
        physical = not user and context is None and sat == SAT and device == DEVICE
        context = context or Context(user_id=user)
        if physical:
            self.h.states.async_set(SAT, "listening", context=context)
            self.h.states.async_set(SAT, "processing", context=context)
            await asyncio.sleep(0)
        req = conversation.ConversationInput(
            text,
            context,
            thread,
            device,
            sat,
            "en",
            self.agent.entity_id,
        )
        result = await self.agent.async_process(req)
        if physical and self.agent.audio.request == context.id:
            self.h.states.async_set(SAT, "idle")
            await asyncio.sleep(0)
        return result

    def event(self, act, **values):
        data = {
            "device_id": DEVICE,
            "addon": "mira-kids",
            "name": "tap",
            "turn": self.agent.turn,
            "action": act,
        }
        data.update(values)
        self.h.bus.async_fire("esphome.techo5_addon", data)

    async def tap(self, act, **values):
        self.event(act, **values)
        await self.h.async_block_till_done()

    def set_style(self, value):
        self.h.states.async_set(
            self.style.entity_id,
            value,
            {"options": ["Orb", "Cue light", "Wave", "Rainbow"]},
        )

    def set_speaker(self):
        from unittest.mock import Mock

        from aioesphomeapi import ButtonInfo, MediaPlayerInfo, build_device_unique_id

        self.device = NS(
            name="fiction",
            manufacturer="TECHO5",
            model="Echo Show 5 2nd gen (cronos)",
            mac_address="fixture",
            project_version="v1.6.91",
        )
        self.client = Mock()
        self.player = MediaPlayerInfo(key=31, name="Speaker", object_id="speaker")
        self.cancel = ButtonInfo(
            key=32, name="Cancel request", object_id="cancel_request"
        )
        self.runtime = NS(
            main_device_entry_id=DEVICE,
            device_info=self.device,
            available=True,
            client=self.client,
            info={
                MediaPlayerInfo: {(0, 31): self.player},
                ButtonInfo: {(0, 32): self.cancel},
            },
        )
        self.h.config_entries.async_get_entry = lambda key: NS(
            runtime_data=self.runtime
        )
        self.speaker_id = "media_player.fixture"
        self.phone_id = "sensor.fixture_phone"
        self.quiet_id = "select.fixture_quiet"

        def entity(domain, entity_id, unique_id, device=DEVICE):
            return NS(
                domain=domain,
                platform="esphome",
                disabled=False,
                id=entity_id,
                entity_id=entity_id,
                device_id=device,
                unique_id=unique_id,
                config_entry_id="fiction",
            )

        self.entries = [
            self.style,
            entity(
                "media_player",
                self.speaker_id,
                build_device_unique_id("fixture", self.player),
            ),
            entity(
                "button",
                "button.fixture_cancel",
                build_device_unique_id("fixture", self.cancel),
            ),
            entity("sensor", self.phone_id, "fixture/0/text_sensor/Phone"),
            entity("select", self.quiet_id, "fixture/3/select/Quiet hours", "playback"),
        ]
        self.enterContext(
            patch.object(
                screen.er, "async_entries_for_config_entry", return_value=self.entries
            )
        )
        for ident, state in [
            (SAT, "idle"),
            (self.phone_id, "Not set up"),
            (self.quiet_id, "Off"),
            (self.speaker_id, "idle"),
            ("button.fixture_cancel", "unknown"),
        ]:
            self.h.states.async_set(ident, state)
        # Use HA's group and device target resolver with a fictional registry.
        from homeassistant.helpers import target as target_helpers

        paired = [
            NS(entity_id=k, hidden_by=None, entity_category=None)
            for k in (self.speaker_id, SAT)
        ]
        screen.er.async_get(self.h).entities = NS(
            get_entries_for_device_id=lambda key: paired if key == DEVICE else []
        )
        self.enterContext(
            patch.object(
                target_helpers.dr,
                "async_get",
                return_value=NS(async_get=lambda _: None),
            )
        )
        self.enterContext(
            patch.object(target_helpers.ar, "async_get", return_value=NS())
        )
        self.pipe = NS(
            conversation_engine=self.agent.entity_id,
            tts_engine="tts.fixture",
            tts_language="en",
            tts_voice="fixture",
        )
        self.pipelines = self.enterContext(
            patch(
                "homeassistant.components.assist_pipeline.async_get_pipelines",
                return_value=[self.pipe],
            )
        )
        self.enterContext(
            patch(
                "homeassistant.components.tts.async_resolve_engine",
                return_value="tts.fixture",
            )
        )
        self.stream = Mock(url="/api/tts_proxy/fiction")
        self.make_stream = self.enterContext(
            patch(
                "homeassistant.components.tts.async_create_stream",
                return_value=self.stream,
            )
        )
        self.enterContext(
            patch(
                "homeassistant.components.media_player.async_process_play_media_url",
                return_value="https://example.invalid/api/tts_proxy/fiction",
            )
        )

    async def voice_story(self):
        self.set_speaker()
        self.request = Context()
        self.h.states.async_set(SAT, "listening", context=self.request)
        await self.h.async_block_till_done()
        self.h.states.async_set(SAT, "processing", context=self.request)
        await self.speak("tell me a story about dragons", context=self.request)
        self.h.states.async_set(SAT, "responding", context=self.request)
        await self.h.async_block_till_done()

    async def touch_story(self):
        self.set_speaker()
        await self.speak("tell me a story")
        await self.tap("pick0")
        self.h.states.async_set(self.speaker_id, "playing")
        await self.h.async_block_till_done()

    async def test_stop_during_touch_story(self):
        from aioesphomeapi import MediaPlayerCommand

        await self.touch_story()
        self.assertNotIn("say", self.calls[-1][1])
        self.stream.async_set_message.assert_called_once_with(self.agent.last.speech)
        self.client.media_player_command.assert_called_once_with(
            31,
            media_url="https://example.invalid/api/tts_proxy/fiction",
            announcement=True,
            device_id=0,
        )
        self.display = "idle"
        await self.tap("stop")
        self.client.media_player_command.assert_called_with(
            31, command=MediaPlayerCommand.STOP, announcement=True, device_id=0
        )
        self.assertEqual(self.client.media_player_command.call_count, 2)
        self.client.button_command.assert_not_called()
        self.assertEqual(self.styles, ["Cue light", "Orb"])

    async def test_stop_during_voice_story(self):
        await self.voice_story()
        self.display = "idle"
        await self.tap("stop")
        self.client.button_command.assert_called_once_with(32, device_id=0)
        self.client.media_player_command.assert_not_called()
        self.assertEqual(self.styles, ["Cue light", "Orb"])

    async def external_play(self, *, announce=True, other=False, tts=False):
        speaker = "media_player.another" if other else self.speaker_id
        domain, service, data = (
            ("tts", "speak", {"media_player_entity_id": speaker})
            if tts
            else (
                "media_player",
                "play_media",
                {"entity_id": speaker, "announce": announce},
            )
        )
        self.h.services.async_register(domain, service, AsyncMock())
        await self.h.services.async_call(domain, service, data, blocking=True)
        await self.h.async_block_till_done()

    async def test_announcement_replaces_voice(self):
        await self.voice_story()
        await self.external_play()
        await self.tap("stop")
        self.client.button_command.assert_not_called()

    async def test_tts_replaces_voice(self):
        await self.voice_story()
        await self.external_play(tts=True)
        await self.tap("stop")
        self.client.button_command.assert_not_called()

    async def test_announcement_while_show_pending(self):
        self.set_speaker()
        req = Context()
        self.h.states.async_set(SAT, "listening", context=req)
        await self.h.async_block_till_done()
        self.h.states.async_set(SAT, "processing", context=req)
        original = screen.command

        async def interrupt(hass, target, name, args):
            if name == "show":
                self.h.bus.async_fire(
                    "call_service",
                    {
                        "domain": "media_player",
                        "service": "play_media",
                        "service_data": {
                            "entity_id": self.speaker_id,
                            "announce": True,
                        },
                    },
                )
                await asyncio.sleep(0)
            return await original(hass, target, name, args)

        with patch.object(screen, "command", side_effect=interrupt):
            await self.speak("tell a story about a cat", context=req)
        self.h.states.async_set(SAT, "responding", context=req)
        await self.tap("stop")
        self.client.button_command.assert_not_called()

    async def test_other_speaker_and_expired_processing_context(self):
        self.set_speaker()
        req = Context()
        self.h.states.async_set(SAT, "listening", context=req)
        await self.h.async_block_till_done()
        self.h.states.async_set(SAT, "processing", context=Context())
        await self.speak("play a quiz", context=req)
        self.h.states.async_set(SAT, "responding", context=Context())
        await self.external_play(other=True)
        await self.tap("stop")
        self.client.button_command.assert_called_once_with(32, device_id=0)

    async def test_delayed_voice_stop_after_relaunch(self):
        await self.voice_story()
        old = self.request
        self.display = "idle"
        await self.tap("stop")
        self.h.states.async_set(SAT, "idle")
        await self.h.async_block_till_done()
        fresh = Context()
        self.h.states.async_set(SAT, "listening", context=fresh)
        await self.h.async_block_till_done()
        self.h.states.async_set(SAT, "processing", context=fresh)
        await self.speak("play a quiz", context=fresh)
        self.h.states.async_set(SAT, "responding", context=fresh)
        await self.h.async_block_till_done()
        turn = self.agent.turn
        self.assertTrue(turn)
        self.client.reset_mock()
        await self.speak("stop", context=old)
        self.assertEqual(self.agent.turn, turn)
        self.client.button_command.assert_not_called()

    async def test_repeat_and_late_idle(self):
        await self.touch_story()
        await self.tap("repeat")
        self.h.states.async_set(self.speaker_id, "idle")
        self.h.states.async_set(self.speaker_id, "playing")
        await self.h.async_block_till_done()
        self.client.reset_mock()
        await self.tap("stop")
        self.assert_audio_stop()

    async def test_repeat_stop_before_playing(self):
        await self.touch_story()
        await self.tap("repeat")
        self.h.states.async_set(self.speaker_id, "idle")
        await self.h.async_block_till_done()
        self.client.reset_mock()
        await self.tap("stop")
        self.assert_audio_stop()

    def assert_audio_stop(self):
        from aioesphomeapi import MediaPlayerCommand

        self.client.media_player_command.assert_called_once_with(
            31, command=MediaPlayerCommand.STOP, announcement=True, device_id=0
        )
        self.client.button_command.assert_not_called()

    async def test_background_music_does_not_remove_stop(self):
        await self.touch_story()
        await self.external_play(announce=False)
        self.client.reset_mock()
        await self.tap("stop")
        self.assert_audio_stop()

    async def test_announcement_replaces_touch(self):
        await self.touch_story()
        await self.external_play()
        self.client.reset_mock()
        await self.tap("stop")
        self.client.media_player_command.assert_not_called()
        self.client.button_command.assert_not_called()

    async def test_native_wire(self):
        from unittest.mock import Mock

        from aioesphomeapi import APIClient, MediaPlayerCommand

        self.set_speaker()
        connection = Mock()
        self.runtime.client = APIClient("example.invalid", 6053, "")
        with patch.object(APIClient, "_get_connection", return_value=connection):
            await self.speak("tell me a story")
            await self.tap("pick0")
            await self.tap("stop")
        start, stop = [item.args[0] for item in connection.send_message.call_args_list]
        for packet in (start, stop):
            self.assertEqual(packet.key, 31)
            self.assertEqual(packet.device_id, 0)
            self.assertTrue(packet.has_announcement and packet.announcement)
            self.assertFalse(packet.has_volume)
        self.assertTrue(start.has_media_url)
        self.assertFalse(start.has_command)
        self.assertTrue(stop.has_command)
        self.assertEqual(stop.command, MediaPlayerCommand.STOP)
        self.assertFalse(stop.has_media_url)

    async def test_touch_expired_disconnected_and_restored(self):
        await self.touch_story()
        self.h.states.async_set(self.speaker_id, "idle")
        await self.h.async_block_till_done()
        self.h.states.async_set(self.speaker_id, "playing")
        self.client.reset_mock()
        await self.tap("stop")
        self.client.media_player_command.assert_not_called()
        await self.speak("tell a story")
        await self.tap("pick0")
        self.client.reset_mock()
        self.h.states.async_set(SAT, "unavailable")
        self.h.states.async_set(SAT, "idle")
        await self.h.async_block_till_done()
        await self.tap("stop")
        self.client.media_player_command.assert_not_called()

    async def test_voice_replaced_by_other_request(self):
        await self.voice_story()
        self.h.states.async_set(SAT, "listening", context=Context())
        self.h.states.async_set(SAT, "responding", context=Context())
        await self.h.async_block_till_done()
        await self.tap("stop")
        self.client.button_command.assert_not_called()
        self.client.media_player_command.assert_not_called()

    async def test_control_disabled_or_old_show(self):
        self.set_speaker()
        await self.speak("tell me a story")
        self.device.project_version = "v1.6.40"
        await self.tap("pick0")
        self.device.project_version = "v1.6.91"
        self.entries[1].disabled = True
        await self.tap("repeat")
        self.entries[1].disabled = False
        self.device.model = "another speaker"
        await self.tap("repeat")
        self.device.model = "Echo Show 5 2nd gen (cronos)"
        self.pipelines.return_value = [self.pipe, self.pipe]
        await self.tap("repeat")
        self.pipelines.return_value = [self.pipe]
        await self.tap("stop")
        self.make_stream.assert_not_called()
        self.client.media_player_command.assert_not_called()
        self.assertEqual(self.styles, ["Cue light", "Orb"])

    async def test_no_interrupt_during_phone_call(self):
        await self.voice_story()
        self.h.states.async_set(self.phone_id, "Ringing")
        self.display = "idle"
        await self.tap("stop")
        self.client.button_command.assert_not_called()
        await self.speak("tell me a story")
        await self.tap("pick0")
        self.client.media_player_command.assert_not_called()
        self.assertTrue(self.agent.turn)

    async def test_quiet_window(self):
        self.set_speaker()
        await self.speak("tell me a story")
        self.h.states.async_set(self.quiet_id, "10 PM – 7 AM")
        with patch(
            "custom_components.mira_kids.narration.dt_util.now", return_value=NS(hour=6)
        ):
            await self.tap("pick0")
        self.client.media_player_command.assert_not_called()
        with patch(
            "custom_components.mira_kids.narration.dt_util.now", return_value=NS(hour=7)
        ):
            await self.tap("repeat")
        self.client.media_player_command.assert_called_once()

    async def test_deferred_stop_never_retried(self):
        from aioesphomeapi import APIConnectionError

        await self.touch_story()
        old = self.agent.turn
        self.client.reset_mock()
        self.client.media_player_command.side_effect = APIConnectionError("fiction")
        await self.tap("stop")
        await self.tap("stop", turn=old)
        await self.agent._expire(old)
        self.assert_audio_stop()
        self.assertFalse(self.agent.turn)
        self.assertEqual(self.styles, ["Cue light", "Orb"])

    async def test_timeout_and_local_release(self):
        await self.touch_story()
        self.client.reset_mock()
        await self.agent._expire(self.agent.turn)
        self.assert_audio_stop()
        await self.speak("tell me a story")
        await self.tap("pick0")
        self.client.reset_mock()
        await self.tap("release")
        self.assert_audio_stop()

    async def test_no_interruption_on_stale_tap(self):
        await self.touch_story()
        self.client.reset_mock()
        await self.tap("stop", turn="outdated")
        await self.tap("stop", device_id="another")
        self.client.media_player_command.assert_not_called()
        await self.tap("stop")
        self.assert_audio_stop()

    async def test_unknown_stop_during_voice(self):
        await self.voice_story()
        token = self.agent.turn
        await self.speak("stop", context=Context())
        self.assertEqual(self.agent.turn, token)
        self.client.button_command.assert_not_called()

    async def test_expired_stop_after_many_requests(self):
        self.set_speaker()
        old = Context()
        self.h.states.async_set(SAT, "listening", context=old)
        for _ in range(18):
            self.h.states.async_set(SAT, "idle")
            self.h.states.async_set(SAT, "listening", context=Context())
        self.h.states.async_set(SAT, "idle")
        await self.h.async_block_till_done()
        await self.speak("play a quiz")
        token = self.agent.turn
        self.assertTrue(token)
        await self.speak("stop", context=old)
        self.assertEqual(self.agent.turn, token)
        self.client.button_command.assert_not_called()

    async def test_touch_does_not_replace_another_voice(self):
        await self.voice_story()
        other = Context()
        for phase in ("listening", "processing", "responding"):
            self.h.states.async_set(SAT, phase, context=other)
        await self.h.async_block_till_done()
        await self.tap("repeat")
        self.client.media_player_command.assert_not_called()
        self.client.button_command.assert_not_called()

    async def test_touch_does_not_replace_announcement(self):
        await self.touch_story()
        await self.external_play()
        self.client.reset_mock()
        await self.tap("repeat")
        self.client.media_player_command.assert_not_called()
        self.client.button_command.assert_not_called()

    async def test_unrelated_device_announcement(self):
        await self.touch_story()
        self.client.reset_mock()
        self.h.bus.async_fire(
            "call_service",
            {
                "domain": "assist_satellite",
                "service": "announce",
                "service_data": {"device_id": ["another"]},
            },
        )
        await self.h.async_block_till_done()
        await self.tap("stop")
        self.assert_audio_stop()

    async def test_mixed_device_announcement(self):
        await self.touch_story()
        self.client.reset_mock()
        self.h.bus.async_fire(
            "call_service",
            {
                "domain": "assist_satellite",
                "service": "announce",
                "service_data": {"device_id": ["another", DEVICE]},
            },
        )
        await self.h.async_block_till_done()
        await self.tap("stop")
        self.client.media_player_command.assert_not_called()

    async def test_tap_during_follow_up(self):
        self.set_speaker()
        await self.speak("tell me a story")
        self.h.states.async_set(SAT, "listening", context=Context())
        await self.h.async_block_till_done()
        await self.tap("pick0")
        self.client.media_player_command.assert_not_called()
        self.h.states.async_set(SAT, "idle")
        await self.h.async_block_till_done()
        self.client.media_player_command.assert_called_once()
        self.client.reset_mock()
        await self.tap("stop")
        self.assert_audio_stop()

    async def test_stop_before_follow_up_ends(self):
        self.set_speaker()
        await self.speak("tell me a story")
        self.h.states.async_set(SAT, "listening", context=Context())
        await self.h.async_block_till_done()
        await self.tap("pick0")
        self.display = "idle"
        await self.tap("stop")
        self.h.states.async_set(SAT, "idle")
        await self.h.async_block_till_done()
        self.client.media_player_command.assert_not_called()
        self.stream.async_set_message.assert_not_called()

    async def test_stop_same_tick_as_idle(self):
        self.set_speaker()
        await self.speak("tell me a story")
        self.h.states.async_set(SAT, "listening", context=Context())
        await self.h.async_block_till_done()
        await self.tap("pick0")
        self.display = "idle"
        self.event("stop")
        self.h.states.async_set(SAT, "idle")
        await self.h.async_block_till_done()
        self.client.media_player_command.assert_not_called()
        self.stream.async_set_message.assert_not_called()

    async def test_idle_same_tick_as_stop(self):
        self.set_speaker()
        await self.speak("tell me a story")
        self.h.states.async_set(SAT, "listening", context=Context())
        await self.h.async_block_till_done()
        await self.tap("pick0")
        self.display = "idle"
        self.h.states.async_set(SAT, "idle")
        self.event("stop")
        await self.h.async_block_till_done()
        self.client.media_player_command.assert_not_called()
        self.stream.async_set_message.assert_not_called()

    async def test_delayed_source_never_becomes_ours(self):
        await self.touch_story()
        self.client.reset_mock()
        await self.external_play()
        await self.tap("repeat")
        self.h.states.async_set(self.speaker_id, "playing", {"new_announcement": True})
        await self.h.async_block_till_done()
        await self.tap("stop")
        self.client.media_player_command.assert_not_called()
        self.client.button_command.assert_not_called()

    async def test_other_device_announcement_while_responding(self):
        await self.voice_story()
        self.h.bus.async_fire(
            "call_service",
            {
                "domain": "assist_satellite",
                "service": "announce",
                "service_data": {"device_id": "another"},
            },
        )
        await self.h.async_block_till_done()
        await self.tap("stop")
        self.client.button_command.assert_called_once_with(32, device_id=0)

    async def test_own_device_announcement_while_responding(self):
        await self.voice_story()
        self.h.bus.async_fire(
            "call_service",
            {
                "domain": "assist_satellite",
                "service": "announce",
                "service_data": {"device_id": DEVICE},
            },
        )
        await self.h.async_block_till_done()
        await self.tap("stop")
        self.client.button_command.assert_not_called()

    async def test_group_delayed_announcement(self):
        await self.touch_story()
        self.h.states.async_set(
            "group.rooms", "on", {"entity_id": [self.speaker_id, "media_player.other"]}
        )
        self.client.reset_mock()
        self.h.bus.async_fire(
            "call_service",
            {
                "domain": "media_player",
                "service": "play_media",
                "service_data": {"entity_id": "group.rooms", "announce": True},
            },
        )
        await self.h.async_block_till_done()
        await self.tap("repeat")
        self.h.states.async_set(self.speaker_id, "playing", {"new_announcement": True})
        await self.tap("stop")
        self.client.media_player_command.assert_not_called()

    async def test_group_excluding_show(self):
        await self.touch_story()
        self.h.states.async_set(
            "group.others", "on", {"entity_id": ["media_player.other"]}
        )
        self.client.reset_mock()
        for target in (
            {"entity_id": "group.others"},
            {"entity_id": "all", "exclude": {"entity_id": [self.speaker_id]}},
        ):
            self.h.bus.async_fire(
                "call_service",
                {
                    "domain": "media_player",
                    "service": "play_media",
                    "service_data": dict(target, announce=True),
                },
            )
        await self.h.async_block_till_done()
        await self.tap("stop")
        self.assert_audio_stop()

    async def test_rapid_interleaving(self):
        await self.voice_story()
        self.event("stop")
        other = Context()
        self.h.states.async_set(SAT, "listening", context=other)
        self.h.states.async_set(SAT, "processing", context=other)
        await self.h.async_block_till_done()
        self.client.button_command.assert_not_called()

    async def test_late_cue_ack(self):
        async def late(call):
            option = call.data["option"]
            self.styles.append(option)
            if option == "Cue light":
                raise TimeoutError()
            self.set_style(option)

        self.h.services.async_register("select", "select_option", late)
        reply = await self.speak("tell me a story")
        self.assertFalse(reply.continue_conversation)
        self.set_style("Cue light")
        await self.h.async_block_till_done()
        self.assertEqual(self.styles, ["Cue light", "Orb"])
        self.assertFalse(self.agent.cue.pending)

    # clock race
    async def clock_race(self, phase, phrase):
        self.h.states.async_set(SAT, "idle")
        self.agent.guard_until = float("inf")
        orig = screen._send
        calls = 0
        req = Context()

        async def send(hass, target, name, args):
            nonlocal calls
            calls += 1
            if calls == phase:
                self.h.states.async_set(SAT, "listening", context=req)
                self.h.states.async_set(SAT, "processing", context=req)
                await asyncio.sleep(0)
            return await orig(hass, target, name, args)

        with patch.object(screen, "_send", side_effect=send):
            await self.tap("game", addon="cloud-club", name="play")
        self.assertEqual(bool(self.agent.turn), phase == 3)
        await self.speak(phrase, context=req)
        if phrase == "stop":
            self.assertFalse(self.agent.turn)
        else:
            self.assertEqual(self.agent.last.state.mode, "quiz")

    async def test_clock_idle_voice(self):
        await self.clock_race(1, "quiz")

    async def test_clock_before_send(self):
        await self.clock_race(2, "quiz")

    async def test_clock_during_send(self):
        await self.clock_race(3, "stop")

    async def test_story_builder(self):
        self.h.states.async_set(SAT, "idle")
        await self.tap("story", addon="cloud-club", name="play")
        self.assertEqual(self.agent.last.state.mode, "stories")
        await self.tap("pick0")
        self.assertEqual(self.agent.last.state.mode, "maker")
        await self.tap("stop")

    async def test_story_maker_voice(self):
        self.general.reset_mock()
        for line in (
            "Alexa, let's make a story",
            "unicorns and trolls",
            "turn on the lights",
            "a castle",
            "the troll",
        ):
            self.assertTrue((await self.speak(line)).continue_conversation, line)
        reply = await self.speak("no thanks")
        self.assertFalse(reply.continue_conversation)
        self.assertEqual(self.agent.last.reason, "story")
        self.assertEqual(reply.response.speech["plain"]["speech"], self.agent.last.body)
        await self.tap("stop")
        self.general.assert_not_awaited()

    async def test_cloud_quiz_chooser(self):
        self.h.states.async_set(SAT, "idle")
        await self.tap("quiz", addon="cloud-club", name="play")
        self.assertEqual(self.agent.last.state.mode, "quizzes")
        await self.tap("pick1")
        self.assertEqual(self.agent.last.state.mode, "pokemon")
        await self.tap("clue")
        self.assertTrue(self.agent.last.state.clue)
        await self.tap("stop")
        self.assertFalse(self.agent.turn)

    async def test_pokemon_voice(self):
        await self.speak("let's play a pokemon quiz")
        self.assertEqual(self.agent.last.state.mode, "pokemon")
        await self.speak(self.agent.last.state.rounds[0].answer)
        self.assertEqual(self.agent.last.state.score, 1)
        await self.speak("stop")
        self.assertFalse(self.agent.turn)

    async def test_cloud_club(self):
        self.h.states.async_set(SAT, "idle")
        self.set_style("Rainbow")
        for invalid in (
            {"device_id": "unknown"},
            {"name": "other"},
            {"action": "turn on light"},
        ):
            data = {
                "device_id": DEVICE,
                "addon": "cloud-club",
                "name": "play",
                "action": "game",
            }
            self.h.bus.async_fire("esphome.techo5_addon", data | invalid)
            await self.h.async_block_till_done()
            self.assertFalse(self.agent.turn)
        await self.tap("game", addon="cloud-club", name="play")
        self.assertEqual(self.agent.last.state.mode, "game")
        self.assertEqual(journal.display_claim(self.store, "fake-style"), "Rainbow")
        await self.tap("story", addon="cloud-club", name="play")
        self.assertEqual(self.agent.last.state.mode, "game")
        await self.tap("stop")
        self.assertEqual(self.styles, ["Cue light", "Rainbow"])

    async def test_restore_rainbow(self):
        journal.display_claim(self.store, "fake-style", "Rainbow")
        self.set_style("Cue light")
        await self.agent.async_will_remove_from_hass()
        self.agent = MiraKids(self.entry)
        self.agent.hass = self.h
        self.agent.entity_id = "conversation.mira_kids"
        await self.agent.async_added_to_hass()
        self.assertEqual(self.styles, ["Rainbow"])

    async def test_rainbow_manual_override(self):
        self.set_style("Rainbow")
        await self.speak("play a quiz")
        self.set_style("Orb")
        await self.h.async_block_till_done()
        await self.speak("stop")
        self.assertEqual(self.styles, ["Cue light"])

    async def test_override_during_reconnect(self):
        await self.speak("play a quiz")
        for value in ("unavailable", "Wave", "Cue light"):
            self.set_style(value)
            await self.h.async_block_till_done()
        await self.speak("stop")
        self.assertEqual(self.styles, ["Cue light"])
        self.assertFalse(self.agent.cue.pending)

    async def test_missing_selector_at_start(self):
        self.set_style("Cue light")
        journal.display_claim(self.store, "fake-style", True)
        await self.agent.async_will_remove_from_hass()
        self.agent = MiraKids(self.entry)
        self.agent.hass = self.h
        self.agent.entity_id = "conversation.mira_kids"
        self.style.disabled = True
        await self.agent.async_added_to_hass()
        self.style.disabled = False
        self.h.states.async_set(SAT, "idle")
        await self.h.async_block_till_done()
        self.assertEqual(self.styles, ["Orb"])

    async def test_late_service(self):
        await self.speak("play a quiz")
        self.h.services.async_remove("esphome", SERVICE)
        await self.tap("stop")
        self.assertTrue(self.agent.cue.pending)
        self.h.services.async_register("esphome", SERVICE, AsyncMock())
        await self.h.async_block_till_done()
        self.assertEqual(self.styles, ["Cue light", "Orb"])
        self.assertFalse(self.agent.cue.pending)

    async def test_stop_across_tap(self):
        await self.speak("play a quiz")
        request = Context()
        self.h.states.async_set(SAT, "listening", context=request)
        await self.h.async_block_till_done()
        await self.tap("pick0")
        await self.speak("stop", context=request)
        self.assertEqual(self.display, "idle")
        await self.speak("play a game")
        self.h.states.async_set(SAT, "idle")
        old = Context()
        self.h.states.async_set(SAT, "listening", context=old)
        await self.h.async_block_till_done()
        self.display = "idle"  # The device closes locally before sending Stop.
        await self.tap("stop")
        self.h.states.async_set(SAT, "idle")
        await self.h.async_block_till_done()
        await self.speak("play a quiz")
        self.assertEqual(self.display, "visible")
        await self.speak("stop", context=old)
        self.assertEqual(self.display, "visible")

    async def test_repeated_starts(self):
        with patch("custom_components.mira_kids.conversation.HOLD_INTERVAL", 10):
            for _ in range(3):
                await self.speak("quiz")
                self.assertEqual(self.display, "visible")
                await self.speak("stop")
            self.assertEqual(len(self.calls), 6)
            response = await self.speak("quiz")
            self.assertIn("wait", response.response.speech["plain"]["speech"])
            self.assertEqual(len(self.calls), 6)
            self.assertEqual(self.display, "idle")
            self.assertFalse(self.agent.turn)
            self.assertEqual(
                journal.review(self.store)["turns"][-1]["delivery"], "launch deferred"
            )
            self.agent.hold_budget_at -= 10
            await self.speak("play a game")
            self.assertEqual(self.display, "visible")
            await self.speak("stop")
            self.assertEqual(self.styles, ["Cue light", "Orb"] * 4)

    async def test_selector_appears_last(self):
        self.set_style("Cue light")
        self.h.states.async_set(SAT, "idle")
        await self.h.async_block_till_done()
        journal.display_claim(self.store, "fake-style", True)
        await self.agent.async_will_remove_from_hass()
        self.agent = MiraKids(self.entry)
        self.agent.hass = self.h
        self.agent.entity_id = "conversation.mira_kids"
        self.style.disabled = True
        with patch("custom_components.mira_kids.cue.RETRY", 0.02):
            await self.agent.async_added_to_hass()
            self.style.disabled = False
            self.set_style("Cue light")
            await asyncio.sleep(0.15)
            await self.h.async_block_till_done()
        self.assertEqual(self.styles, ["Orb"])
        self.assertFalse(self.agent.cue.pending)

    async def test_manual_choice_during_startup(self):
        self.set_style("Cue light")
        journal.display_claim(self.store, "fake-style", True)
        await self.agent.async_will_remove_from_hass()
        self.agent = MiraKids(self.entry)
        self.agent.hass = self.h
        self.agent.entity_id = "conversation.mira_kids"

        async def transient(call):
            self.styles.append(call.data["option"])
            if len(self.styles) == 1:
                raise HomeAssistantError("offline")
            self.set_style(call.data["option"])

        self.h.services.async_register("select", "select_option", transient)
        await self.agent.async_added_to_hass()
        self.assertTrue(self.agent.cue.pending)
        self.set_style("Orb")
        self.set_style("Cue light")
        await self.h.async_block_till_done()
        self.assertEqual(self.styles, ["Orb"])
        self.assertEqual(self.h.states.get(self.style.entity_id).state, "Cue light")
        self.assertFalse(self.agent.cue.pending)

    async def test_uncertain_relaunch(self):
        async def flaky(call):
            self.styles.append(call.data["option"])
            if call.data["option"] == "Cue light":
                raise TimeoutError()
            self.set_style(call.data["option"])

        self.h.services.async_register("select", "select_option", flaky)
        await self.speak("quiz")
        self.assertTrue(self.agent.cue.pending)
        # A late Cue crosses a new request. Never overwrite the existing claim.
        original = self.agent.cue._claim

        async def delayed(value=None):
            if value:
                self.set_style("Cue light")
            await original(value)

        with patch.object(self.agent.cue, "_claim", side_effect=delayed):
            await self.speak("quiz")
        self.set_style("Cue light")
        await self.h.async_block_till_done()
        if self.agent.turn:
            await self.speak("stop")
        self.assertEqual(self.styles, ["Cue light", "Orb"])
        self.assertFalse(self.agent.cue.pending)

    async def test_lost_launch_ack_budget(self):
        self.fail_show = True
        with (
            patch("custom_components.mira_kids.conversation.HOLD_INTERVAL", 10),
            patch("custom_components.mira_kids.conversation.PAGE_INTERVAL", 0.03),
        ):
            for _ in range(3):
                await self.speak("quiz")
            attempts = len(self.calls)
            previous = self.agent.next_page
            reply = await self.speak("quiz")
            self.assertEqual(len(self.calls), attempts)
            self.assertGreater(previous, 0)
            self.assertGreaterEqual(self.h.loop.time(), previous)
            self.assertIn("wait", reply.response.speech["plain"]["speech"])
            self.assertEqual(self.display, "idle")
            self.agent.hold_budget_at -= 10
            self.fail_show = False
            await self.speak("quiz")
            self.assertEqual(self.display, "visible")
            await self.speak("stop")

    async def test_manual_choice_before_service(self):
        self.set_style("Cue light")
        journal.display_claim(self.store, "fake-style", True)
        await self.agent.async_will_remove_from_hass()
        self.h.services.async_remove("esphome", SERVICE)
        self.agent = MiraKids(self.entry)
        self.agent.hass = self.h
        self.agent.entity_id = "conversation.mira_kids"
        await self.agent.async_added_to_hass()
        for style in ("Orb", "Cue light"):
            self.set_style(style)
            await self.h.async_block_till_done()
        self.h.services.async_register("esphome", SERVICE, AsyncMock())
        await self.h.async_block_till_done()
        self.assertFalse(self.styles)
        self.assertFalse(self.agent.cue.pending)

    async def test_missing_selector_retry_during_activity(self):
        self.set_style("Cue light")
        journal.display_claim(self.store, "fake-style", True)
        await self.agent.async_will_remove_from_hass()
        self.agent = MiraKids(self.entry)
        self.agent.hass = self.h
        self.agent.entity_id = "conversation.mira_kids"
        self.style.disabled = True
        await self.agent.async_added_to_hass()
        await self.speak("quiz")
        self.agent.cue.retry_now()
        await self.h.async_block_till_done()
        self.style.disabled = False
        self.display = "idle"
        await self.tap("stop")
        self.assertEqual(self.styles, ["Orb"])
        self.assertFalse(self.agent.cue.pending)

    async def test_pace_relaunch(self):
        with patch("custom_components.mira_kids.conversation.PAGE_INTERVAL", 0.12):
            await self.speak("quiz")
            await self.speak("stop")
            earliest = self.agent.next_page
            await self.speak("quiz")
            self.assertGreaterEqual(self.h.loop.time(), earliest)

    async def test_restore_after_transport_error(self):
        attempts = 0

        async def flaky(call):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise HomeAssistantError("fictional disconnect")
            self.set_style(call.data["option"])

        with patch("custom_components.mira_kids.cue.RETRY", 0.02):
            await self.speak("play a game")
            await self.h.async_block_till_done()
            self.h.services.async_register("select", "select_option", flaky)
            await self.h.async_block_till_done()
            await self.speak("stop")
            async with asyncio.timeout(2):
                while self.agent.cue.pending:
                    await asyncio.sleep(0.01)
        self.assertEqual(attempts, 2)
        self.assertIsNone(self.agent.cue.retry)
        self.assertEqual(self.h.states.get(self.style.entity_id).state, "Orb")

    async def test_cleanup_without_ack(self):
        async def lost(call):
            raise TimeoutError()

        with (
            patch("custom_components.mira_kids.cue.ACK_GRACE", 0.04),
            patch("custom_components.mira_kids.cue.RETRY", 0.01),
        ):
            self.h.services.async_register("select", "select_option", lost)
            await self.speak("quiz")
            async with asyncio.timeout(2):
                while self.agent.cue.pending:
                    await asyncio.sleep(0.01)
            self.assertIsNone(self.agent.cue.retry)
            await self.speak("quiz")
            await self.agent._shutdown()
            self.assertIsNone(self.agent.cue.retry)

    async def test_style_temporary(self):
        await self.speak("what time is it")
        self.assertFalse(self.styles)
        await self.speak("tell me a story")
        self.assertEqual(self.styles, ["Cue light"])
        self.assertTrue(journal.display_claim(self.store, "fake-style"))
        await self.speak("unicorns and trolls")
        await self.tap("repeat")
        await self.tap("stop")
        self.assertEqual(self.styles, ["Cue light", "Orb"])
        self.assertFalse(journal.display_claim(self.store, "fake-style"))
        self.assertNotIn("fake-style", str(journal.review(self.store)))

    async def test_style_existing_or_user_choice(self):
        for value in ("Cue light", "Wave"):
            self.set_style(value)
            await self.speak("play a game")
            await self.speak("stop")
        self.assertFalse(self.styles)
        self.set_style("Orb")
        await self.speak("play a game")
        self.set_style("Wave")
        self.set_style("Cue light")
        await self.h.async_block_till_done()
        await self.speak("stop")
        self.assertEqual(self.styles, ["Cue light"])
        self.assertFalse(journal.display_claim(self.store, "fake-style"))

    async def test_style_identification_and_reconnect(self):
        self.style.device_id = "another"
        await self.speak("play a game")
        await self.speak("stop")
        self.assertFalse(self.styles)
        self.style.device_id = DEVICE
        await self.speak("play a game")
        self.set_style("unavailable")
        await self.tap("stop")
        self.assertTrue(self.agent.cue.pending)
        self.set_style("Cue light")
        await self.h.async_block_till_done()
        self.assertEqual(self.styles, ["Cue light", "Orb"])
        self.assertFalse(self.agent.cue.pending)

    async def test_style_shutdown(self):
        await self.speak("play a game")
        await self.agent._shutdown()
        self.assertEqual(self.styles, ["Cue light", "Orb"])
        self.assertEqual(self.display, "idle")

    async def test_style_startup(self):
        self.set_style("Cue light")
        journal.display_claim(self.store, "fake-style", True)
        await self.agent.async_will_remove_from_hass()
        self.agent = MiraKids(self.entry)
        self.agent.hass = self.h
        self.agent.entity_id = "conversation.mira_kids"
        await self.agent.async_added_to_hass()
        self.assertEqual(self.styles, ["Orb"])
        self.assertFalse(journal.display_claim(self.store, "fake-style"))

    async def test_style_failure_and_timeout(self):
        self.fail_show = True
        await self.speak("quiz")
        self.fail_show = False
        self.assertEqual(self.styles, ["Cue light", "Orb"])
        await self.speak("quiz")
        await self.agent._expire(self.agent.turn)
        self.assertEqual(self.styles, ["Cue light", "Orb"] * 2)

    async def test_rate_guard(self):
        with patch("custom_components.mira_kids.conversation.PAGE_INTERVAL", 0.12):
            await self.speak("quiz")
            deadline = self.agent.next_page
            await self.tap("clue")
            self.assertGreaterEqual(self.h.loop.time(), deadline)
            with patch("custom_components.mira_kids.conversation.PAGE_INTERVAL", 5):
                await self.tap("skip")
                await asyncio.wait_for(self.tap("stop"), 1)
        self.assertEqual(self.styles, ["Cue light", "Orb"])

    async def test_review_permissions(self):
        await self.speak("Let's play a quiz")

        async def review(uid):
            return await self.h.services.async_call(
                "mira_kids",
                "review",
                {},
                blocking=True,
                return_response=True,
                context=Context(user_id=uid),
            )

        for who in (None, "child", "admin"):
            with self.assertRaises(Unauthorized):
                await review(who)
        rows = (await review("owner"))["turns"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[-1]["delivery"], "screen accepted")

    async def test_isolation(self):
        for args in (
            {"device": "different"},
            {"sat": "assist_satellite.other"},
            {"user": "child"},
        ):
            result = await self.speak("play a game", **args)
            self.assertEqual(result.response.speech["plain"]["speech"], UNAVAILABLE)
        self.assertFalse(self.calls)
        self.assertFalse((self.store / "sessions.sqlite").exists())
        await self.speak("What time is it?")
        self.assertFalse((self.store / "sessions.sqlite").exists())
        self.general.assert_awaited_once()
        before_game = self.general.await_args.args[2]
        self.general.reset_mock()
        result = await self.speak("Alexa, tell me a story")
        self.assertTrue(result.continue_conversation)
        self.assertNotIn("say", self.calls[-1][1])
        await self.speak("Tell a story about my private contact information")
        self.assertEqual(self.agent.last.reason, "redirect")
        await self.speak("turn off the lights")
        self.assertEqual(self.agent.last.reason, "redirect")
        result = await self.speak("a unicorn and a troll")
        self.assertFalse(result.continue_conversation)
        self.assertNotIn("private", result.response.speech["plain"]["speech"])
        await self.tap("repeat")
        self.assertNotIn("say", self.calls[-1][1])
        await self.speak("stop")
        self.assertEqual(self.calls[-1][0], "finish")
        self.general.assert_not_awaited()
        await self.speak("What time is it?")
        self.general.assert_awaited_once()
        self.assertNotEqual(self.general.await_args.args[2], before_game)
        self.assertNotIn("What time", str(journal.review(self.store)))

    async def test_tap_then_voice(self):
        await self.speak("let's play a game")
        self.assertEqual(self.agent.last.state.mode, "game")
        token = self.agent.turn
        for invalid in (
            {"device_id": "other"},
            {"addon": "wrong"},
            {"name": "other"},
            {"turn": "stale"},
        ):
            await self.tap("pick0", **invalid)
        await self.tap("run_script")
        self.assertEqual(len(self.calls), 1)
        request = Context()
        self.h.states.async_set(SAT, "listening", context=request)
        await self.h.async_block_till_done()
        # Duplicate notifications carry the exact token of the tapped page.
        self.event("pick0", turn=token)
        self.event("pick0", turn=token)
        await self.h.async_block_till_done()
        self.assertEqual(len(self.agent.last.state.rounds), 4)
        await self.tap("pick2", turn=token)
        self.assertEqual(len(self.calls), 2)
        self.h.states.async_set(SAT, "processing", context=request)
        await self.speak("option two", context=request)
        self.h.states.async_set(SAT, "idle")
        await self.h.async_block_till_done()
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[1][1]["previous"], token)
        old = self.agent.turn
        await self.speak("skip")
        await self.agent._expire(old)
        self.assertEqual(len(self.agent.last.state.rounds), 3)
        await self.agent._expire(self.agent.turn)
        self.assertIsNone(self.agent.last)
        self.assertEqual(self.calls[-1][0], "finish")

    async def test_competing_voice(self):
        await self.speak("quiz")
        await asyncio.gather(self.speak("one"), self.speak("two"))
        self.assertEqual(len(self.agent.last.state.rounds), 4)
        await self.tap("release")
        self.assertIsNone(self.agent.last)
        self.assertFalse(self.agent.turn)
        self.general.assert_not_awaited()

    async def test_failure(self):
        self.fail_show = True
        result = await self.speak("play a game")
        self.assertFalse(result.continue_conversation)
        self.assertEqual(
            journal.review(self.store)["turns"][0]["delivery"], "unconfirmed"
        )
        self.assertEqual(self.calls[-1][0], "finish")
        self.assertIsNone(self.agent.last)
        self.fail_show = False
        await self.speak("play a game")
        with patch.object(journal, "record", side_effect=OSError()):
            result = await self.speak("skip")
        self.assertFalse(result.continue_conversation)
        self.assertIsNone(self.agent.last)
        self.assertEqual(self.calls[-1][0], "finish")
        self.general.assert_not_awaited()

    async def test_cancel(self):
        gate = asyncio.Event()

        async def hang(hass, target, name, args):
            if name == "status":
                return "kids1 idle"
            if name == "show":
                gate.set()
                await asyncio.Event().wait()
            else:
                self.assertEqual(name, "finish")
                return "ok"

        with patch.object(screen, "command", side_effect=hang) as runner:
            task = asyncio.create_task(self.speak("quiz"))
            await asyncio.wait_for(gate.wait(), 3)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertEqual(runner.await_count, 3)
            self.assertIsNone(self.agent.last)
        self.assertEqual(
            journal.review(self.store)["turns"][0]["delivery"], "unconfirmed"
        )

    async def test_unconfirmed_release(self):
        await self.speak("quiz")
        with patch.object(screen, "command", side_effect=HomeAssistantError("offline")):
            await self.speak("clue")
            await self.speak("an imaginary answer")
            self.assertIsNone(self.agent.last)
            self.general.assert_not_awaited()
            self.called.assert_not_awaited()
        self.assertEqual(self.display, "visible")
        result = await self.speak("another imaginary answer")
        self.assertEqual(result.response.speech["plain"]["speech"], UNAVAILABLE)
        self.general.assert_not_awaited()
        self.assertEqual(self.display, "idle")
        await self.speak("what time is it")
        self.general.assert_awaited_once()

    async def check_inflight(self, startup):
        if startup:
            self.display = "held"
        else:
            await self.speak("quiz")
            self.fail_show = True
        real = screen.command
        gate = asyncio.Event()
        release = asyncio.Event()

        async def hold_finish(hass, target, name, args):
            if name == "finish":
                gate.set()
                await release.wait()
            return await real(hass, target, name, args)

        with patch.object(screen, "command", side_effect=hold_finish):
            pending = asyncio.create_task(self.speak("one"))
            await asyncio.wait_for(gate.wait(), 2)
            incoming = asyncio.create_task(self.speak("a fictional late answer"))
            await asyncio.sleep(0)
            release.set()
            await asyncio.gather(incoming, pending)
        self.assertEqual(self.display, "idle")
        self.general.assert_not_awaited()
        self.called.assert_not_awaited()
        self.assertNotIn("late answer", str(journal.review(self.store)))
        await self.speak("what time is it")
        self.general.assert_awaited_once()

    async def test_inflight_startup(self):
        await self.check_inflight(True)

    async def test_inflight_close(self):
        await self.check_inflight(False)

    async def test_lost_local_exit(self):
        for question in ("what time is it", "a private fictional answer"):
            await self.speak("quiz")
            # The physical release or Stop succeeded while the event link was down.
            self.display = "idle"
            original = journal.review(self.store)
            await self.speak(question)
            self.assertEqual(original, journal.review(self.store))
            self.assertIsNone(self.agent.last)
            self.general.assert_not_awaited()
            self.called.assert_not_awaited()
        await self.speak("what time is it")
        self.general.assert_awaited_once()
        self.assertNotIn("what time", str(journal.review(self.store)))

    async def test_startup(self):
        self.display = "held"
        await self.speak("a private fictional answer")
        self.assertEqual(self.display, "idle")
        self.general.assert_not_awaited()
        self.assertEqual(self.calls[0][0], "finish")

    async def test_incorrect_key(self):
        self.fingerprint = "0000000000000000"
        await self.speak("play a game")
        self.assertFalse(self.calls)
        self.general.assert_not_awaited()

    async def test_followup_once(self):
        async def ask(hass, text, conversation_id, context, **kwargs):
            reply = intent.IntentResponse(language="en")
            reply.async_set_speech("Choose one" if text == "prompt" else "Got it")
            return conversation.ConversationResult(
                reply, conversation_id, text == "prompt"
            )

        self.general.side_effect = ask
        first = await self.speak("prompt", thread="fiction")
        self.assertTrue(first.continue_conversation)
        local = intent.IntentResponse(language="en")
        local.async_set_speech("Strict match")
        self.called.return_value = local
        response = await self.speak("what time is it", thread="fiction")
        self.assertEqual(response.response.speech["plain"]["speech"], "Got it")
        self.assertFalse(response.continue_conversation)
        self.assertEqual(self.general.await_count, 2)
        self.assertEqual(self.called.await_count, 1)
        response = await self.speak("what time is it", thread="fiction")
        self.assertEqual(response.response.speech["plain"]["speech"], "Strict match")
        self.assertEqual(self.called.await_count, 2)
        self.called.return_value = None
        await self.speak("prompt", thread="fiction")
        self.called.return_value = local
        await self.speak("lets play a quiz", thread="fiction")
        self.assertEqual(self.agent.last.state.mode, "quiz")
        await self.speak("stop", thread="fiction")
        self.assertEqual(
            (await self.speak("next request", thread="fiction")).response.speech[
                "plain"
            ]["speech"],
            "Strict match",
        )
        self.assertEqual(self.general.await_count, 3)

    async def test_ordinary_context(self):
        local = intent.IntentResponse(language="en")
        local.async_set_speech("A local answer")
        self.called.return_value = local
        await self.speak("fictional target", thread="outside")
        saved = self.called.await_args.args[2]
        self.called.return_value = None
        await self.speak("about that target", thread="outside")
        self.assertNotEqual(saved.conversation_id, "outside")
        self.assertEqual(self.general.await_args.args[2], saved.conversation_id)
        await self.speak("tell me a story about dragons", thread="outside")
        await self.speak("stop", thread="outside")
        await self.speak("next request", thread="outside")
        self.assertNotEqual(self.general.await_args.args[2], saved.conversation_id)
        self.assertNotIn("dragons", str(self.called.await_args.args[2].content))
        self.assertNotIn("dragons", str(saved.content))

    async def test_preserve_fallback_answer_once(self):
        for writes_history in (False, True):

            async def prompt(
                hass, text, conversation_id, context, save=writes_history, **kwargs
            ):
                history = self.called.await_args.args[2]
                self.assertEqual(history.conversation_id, conversation_id)
                if save:
                    history.async_add_assistant_content_without_tools(
                        conversation.AssistantContent(
                            agent_id=kwargs["agent_id"], content="Choose one"
                        )
                    )
                response = intent.IntentResponse(language="en")
                response.async_set_speech("Choose one")
                return conversation.ConversationResult(response, conversation_id)

            self.general.side_effect = prompt
            thread = f"prompt-{writes_history}"
            await self.speak("ask me", thread=thread)
            # Inspect the next turn just before the ordinary agent answers.
            self.general.side_effect = self.ordinary
            await self.speak("another request", thread=thread)
            history = self.called.await_args.args[2]
            replies = [
                msg.content for msg in history.content if msg.role == "assistant"
            ]
            self.assertEqual(replies, ["Choose one", "From home"])

    async def test_expired_prompt(self):
        async def prompt(hass, text, conversation_id, context, **kwargs):
            response = intent.IntentResponse(language="en")
            response.async_set_speech("Choose one")
            return conversation.ConversationResult(response, conversation_id, True)

        self.general.side_effect = prompt
        await self.speak("a prompt", thread="outer")
        inner = self.general.await_args.args[2]
        self.h.data[chat_session.DATA_CHAT_SESSION].pop(inner).async_cleanup()
        strict = intent.IntentResponse(language="en")
        strict.async_set_speech("Fresh match")
        self.called.return_value = strict
        reply = await self.speak("what time is it", thread="outer")
        self.assertEqual(reply.response.speech["plain"]["speech"], "Fresh match")
        self.general.assert_awaited_once()
        self.assertNotEqual(inner, self.called.await_args.args[2].conversation_id)

    async def test_nonlaunch(self):
        for text in (
            "play Toy Story",
            "play Game of Thrones",
            "turn off the story light",
            "stop the quiz",
        ):
            await self.speak(text)
        self.assertFalse(self.calls)
        self.assertFalse((self.store / "sessions.sqlite").exists())
        self.assertEqual(self.general.await_count, 4)
