# Mira Kids for TECHO5

This branch adds an independent English activity agent to Home Assistant and a native page for one Echo Show 5. The original Mira cooking add-on remains separate. The activity agent uses a local catalogue. It needs no Mira service, generative model or API subscription.

## Play

Tap **Story** on the clock menu, then **Make a story** or **Quick story**. Try “a unicorn and a troll”, “in a forest”, “the troll” and “a treasure hunt”. The Show reads the same story that it displays. Use **More ideas** for other suggestions. **Back** changes the previous answer. **Another** keeps the choices and gives a different story. Mira uses only local, reviewed ideas. If it does not recognise a suggestion, it offers choices again.


| Say | What happens |
| --- | --- |
| “Alexa, let's play a quiz.” | Answer five questions. Pick an answer by name, number, letter or touch. |
| “Alexa, play a Pokémon quiz.” | Play five Who am I? riddles. Say a name or answer by number, letter or touch. |
| “Alexa, let's play a game.” | Play five rounds from 31 Guess the Animal riddles. |
| “Alexa, let’s make a story.” | Choose one or two subjects, a place, a main character and an optional detail. Say “no thanks” or tap **Skip** for a surprise ending. |
| “Alexa, tell me a story about a dragon.” | Hear a short story and read it on screen. |
| “Alexa, tell me a story.” | Answer with one or two ideas, such as “unicorns and trolls”. You can also tap a suggestion. |

Tap **Quiz** on the clock menu or in Mira Kids. Choose **Quick quiz** or **Pokémon**. A spoken request for a quiz still starts the general quiz directly. Say **Clue** for the Pokédex number and a hint. Choose **Play again** to stay in the same quiz.

The offline Pokémon bank covers National Pokédex numbers 1–200 plus Blissey, Cosmoem, Wailord and Ninjask. The riddles use the standard forms and current types. Names, types and stats were checked against [PokéAPI data](https://github.com/PokeAPI/pokeapi/tree/master/data/v2/csv). The quiz needs no API access.

Say **Menu**, **Clue**, **Skip**, **Repeat** or **Stop** when available. Use **Back** to return from a clue. After a story, choose **Another** or **New topic**. If the microphone is no longer listening, use the wake word again. A tap can start narration. The next voice turn may need the wake word.

The Show holds the page until you stop or three minutes pass without a new page. Native alerts can interrupt it. Tap **Stop** to exit. The Show releases the page locally. Home Assistant also stops the current narration. To force a local release, hold both volume buttons for five seconds. If the Show loses its connection or another announcement has taken over, the page can close while sound continues.

If the paired Show uses **Orb**, the agent temporarily selects **Cue light**. The edge light and listening icon leave the words visible. The first wake can still show the Orb before the agent receives the request. The setting affects all speech on that Show while the activity is open. The agent restores Orb on exit and respects other selected styles. A firmware error message can briefly cover the bottom buttons. Tap that message to dismiss it, then tap the button.

## Limits and safety

- The activity catalogue supplies all questions, answers, topics and narration. An unrecognised topic, including an unsupported word mixed with a valid idea, prompts a new choice. Requests are never read back verbatim by the activity engine.
- While a page is open, this agent consumes the answers it receives. Outside activities, it runs local Assist matching and can use your usual conversation agent with a separate history. That agent can control your home. Other wake words, Assist sentence triggers, native commands and unrecognised launches can take a different path. This feature does **not** provide parental controls for Home Assistant.
- Use local speech recognition and speech synthesis to keep the audio path local. Check your usual agent, Assist debug history, backups and device recording settings separately.
- With the 0.1.2 Home Assistant component, a voice reply uses Assist and the paired **Cancel request** button. The firmware can play a short cancellation sound. A tapped choice uses an interruptible speaker announcement through the same pipeline's speech engine. Mira sets the announcement flag on both play and stop. It never issues a music stop, changes volume or toggles mute.
- The Show has no per-announcement identifier. Mira discards cancellation rights when Home Assistant reports a replacement announcement, a new request or a disconnection. External controllers can bypass those reports. Mira sends no delayed retry. The firmware's local stop word can cut speech without ending the activity. Tap **Stop** to close it.
- Home Assistant saves activity inputs (up to 1,024 characters, with a truncation flag), proposed replies, pages, navigation, timestamps and delivery results in a private SQLite database. A screen receipt confirms acceptance of a page. It does not prove that someone saw it or heard audio. A crash can leave a proposed turn without a delivery result. If the first write of the proposed turn fails, Mira refuses to send the page. If the delivery record fails later, Mira tries to close the page. The add-on records no audio.
- As the Home Assistant owner, open **Developer tools → Actions**. Run `mira_kids.review`. Use `limit` from 1 to 100. To read older turns, set `before` to the oldest returned ID. The default is 30 turns. The records remain until you remove them. Host administrators and anyone with access to backups may also be able to read them.
- The device uses the TECHO5 add-on socket. It opens no network ports and requests no root, microphone, camera or direct home control access. Each display command requires a fresh challenge and an Ed25519 signature. Keep the signing key and the paired device private.

## Build and pair

Use the `kids-local` branch. The supported target is a TECHO5 Echo Show 5 (`cronos`) with the native add-on API, tested with firmware v1.6.91. Use an existing encrypted ESPHome connection. Confirm that the satellite, its add-on command and the `esphome.techo5_addon` tap events work. The agent recognises the stock **Turn screen** selector. Do not expose the device setup page to the internet.

The 0.1.2 component works with the existing 0.1.1 native add-on. The speech controls require a recognised Show 5 (cronos) running v1.6.91 or a later 1.6 patch. Keep **Speaker**, **Phone**, **Cancel request** and the Playback **Quiet hours** selector available. Use the same time zone on both systems. Keep one Assist pipeline for this agent. Touch navigation stays available without speech when its controls or speech engine are unavailable or quiet hours apply.

1. Back up Home Assistant and the Show settings. Record the original wake word, assistant, speech engines and turn style. Check that both devices are idle.
2. Use Go 1.27 and the pinned module in the repository root. For Python tests, use a separate Home Assistant Core 2026.12.4 development environment with the conversation, media player, ESPHome, Assist pipeline, voice support and TTS dependencies. The fixtures use a simulated Show and synthetic keys.

```sh
go test -race ./...
go vet ./...
python3 -m unittest discover -s tests -v
```

3. On the Home Assistant side, run the following command as the user who owns the Core configuration. Set `HA_CONFIG` to the absolute path of the existing Core configuration directory. Use a trusted Python 3 environment with the OpenSSL CLI and access to that directory. The command creates a private signing key on first use. Subsequent runs reuse it. Transfer only the printed public value to the build machine.

```sh
test -d "${HA_CONFIG:?Set HA_CONFIG}" && python3 kids/pair.py "$HA_CONFIG"
```

4. Set `MIRA_PUBLIC_KEY` to the 64-character public value on the build machine. Set `PRIVATE_BASE` to a dedicated private download directory URL. Do not use a path inside the source tree for the hosted files. Set `OUT` to a fresh absolute directory outside the checkout.

```sh
set -eu
: "${OUT:?Set OUT}" "${PRIVATE_BASE:?Set PRIVATE_BASE}" "${MIRA_PUBLIC_KEY:?Set MIRA_PUBLIC_KEY}"
export MIRA_PUBLIC_KEY
sh kids/build.sh "$OUT"
(cd "$OUT" && sha256sum -c SHA256SUMS)
python3 kids/entry.py "$OUT" "$PRIVATE_BASE" > "$OUT/entry.json"
go tool mkcatalog -entry "$OUT/entry.json" -manifest kids/addon.json
```

5. Use a trusted temporary file server restricted to the paired Show. Serve only the entry, manifest and the two named binaries. Prefer authenticated transport with a certificate the device trusts. TECHO5 can also accept private LAN HTTP for a private entry. In that case independently verify the actual offer and file hashes through the authenticated setup connection. Never expose the checkout, keys, checksums file, journals or backups. An owner entry has no catalogue review.
6. Open the Show's authenticated setup page. Under **System**, use **Install your own add-on** with the private entry URL. Check the exact name, version, permissions, publisher and binary hash against the local build. Only accept an offer you trust. Confirm the add-on is running. Close setup and stop the temporary file server.
7. Copy only `custom_components/mira_kids` into the Core configuration under `custom_components`. Check the configuration. Restart Core when safe. Add **Mira Kids** through **Settings → Devices & services**. Select the Show satellite and the usual conversation agent. The paired add-on must be idle. Never choose Mira Kids itself as the fallback.
8. Create a separate English Assist pipeline using the usual local speech engines and the **Mira Kids** agent. Disable **Prefer handling commands locally** on this pipeline so the agent can handle active turns first. Assign it only to the intended wake word on this Show. Leave the default pipeline unchanged.

## Verify, update and recover

1. Try all five phrases above. Check voice and touch, a clue, a topic outside the catalogue, the restored turn style and a normal time request. Tap **Stop** partway through a spoken story. Repeat after tapping a topic and after pressing **Repeat**. Confirm that the words stop as well as the page closing. Check the review action as the owner. Ordinary time requests should be absent from the activity database.
2. Space independent launches. The firmware accepts three quick screen holds and replenishes one every ten seconds. Use **Menu** to change games without a new hold. Page changes are paced. A failed tap can be tried again after five seconds. **Stop** stays available locally.
3. For an add-on update, retain the original private entry URL and public pairing value. Build a reviewed newer version. Temporarily serve the files at that same URL. Use **Check its entry for an update** on the installed row. Verify the offer and wait for the device trial to finish. Check the installed version and running state. Close setup and the temporary service. Update the Home Assistant component separately after a backup.
4. To roll back, exit the activity. Restore the original assistant selection first. If recovery could not reach the Show, check **Turn screen** and restore the previous choice manually. Verify an ordinary request. Disable the dedicated pipeline and integration when unused. Stop the add-on from the Show setup page. To revert code, restore only the saved component files and restart Core after validation. Keep current settings, data and signing keys. A failed device trial can roll back automatically.
5. Removing the integration retains its private storage. The database also remembers a pending turn style restoration. Before deliberate transcript removal, exit the activity. If the Show is offline, defer removal until it reconnects. Verify that **Turn screen** has returned to the original or deliberately chosen setting. Then stop the integration, verify the owner and back up anything required. Remove only the activity database and its SQLite sidecars from the integration's private storage while closed. Keep the signing key. Review backup retention separately.
