# Sessions
<!-- agent-hint
covers: why ovos-media acts only on the default session, which topics the gate covers, and how to turn it off
source: ovos_media/utils.py:is_default_session, ovos_media/bus/api.py, ovos_media/player/__init__.py:validate_source, ovos_media/service.py
generated: no
verify: grep -q 'def is_default_session' ovos_media/utils.py && grep -q 'gated=True' ovos_media/bus/api.py && grep -q '"validate_source", True' ovos_media/player/__init__.py && python3 -c "import json,re; [json.loads(b) for b in re.findall(r'\x60\x60\x60json\n(.*?)\x60\x60\x60', open('docs/sessions.md').read(), re.S)]"
see: mpris.md
-->

`ovos-media` is one player that is bound to one device, the `default` session. This page explains how that works in a HiveMind split and how to configure it.

## The problem

On a single device, every message uses the `default` session, so every playback command is local. In a HiveMind split, the [OCP pipeline](https://github.com/OpenVoiceOS/ovos-ocp-pipeline-plugin) runs on the server. It forwards playback commands with the `session_id` of the satellite that asked. If the server-side `ovos-media` acted on every `ovos.common_play.*` message, a satellite that asks for music would start playback on the server speakers.

## The rule

`ovos-media` acts only on commands from the `default` session. It ignores commands with any other session id.

- A server-side `ovos-media` ignores the command of a satellite (`session_id != "default"`).
- A daemon embedded in a HiveMind player ([`hivemind-media-player`](https://github.com/JarbasHiveMind/hivemind-media-player)) must set `validate_source` to `false`. [`hivemind-core`](https://github.com/JarbasHiveMind/HiveMind-core) puts a namespace before the session id of each non-admin client on the server bus (`<namespace>:<session_id>`), so the embedded daemon never sees `default` from such a satellite. An admin client keeps its own session id. The namespace stays the same for each client identity (`session_namespace` in `hivemind_core/protocol.py`).

[`ovos-audio`](https://github.com/OpenVoiceOS/ovos-audio) scopes TTS the same way.

## Implementation

The bus edge (`ovos_media/bus/api.py`) marks each topic that changes playback as gated. A gated topic reaches its handler when one of these holds (`is_default_session`, `ovos_media/utils.py`):

- The message is `None`, which means an internal call.
- `validate_source` is false.
- `SessionManager.get(message).session_id` equals `"default"`.

A session value that is not a JSON object (a malformed container) fails the gate, and the message is dropped with a warning. A malformed `session_id` field inside a valid session counts as `default` and passes. The first drop for each session logs a warning that names the topic, the session and the remedy (`validate_source: false`). Later drops for that session log at debug level. After 32 sessions, the daemon warns on every drop.

| Gated | Topics |
| :--- | :--- |
| Player | `ovos.common_play.play`, `.pause`, `.play_pause`, `.resume`, `.stop`, `.next`, `.previous`, `.seek`, `.set_track_position`, `.playlist.set`, `.playlist.queue`, `.playlist.clear`, `.shuffle.*`, `.repeat.*`, `.duck`, `.unduck`, `.cork`, `.uncork`, `.like`, `.unlike`, `ovos.audio.output.started`, `ovos.audio.output.ended`, `recognizer_loop:record_begin`, `recognizer_loop:record_end`, `ovos.utterance.handled` |
| `NowPlaying` | `ovos.common_play.play` (`handle_external_play`), so that a non-default play does not change the local current-track metadata |

Not gated:

- The read-only queries: `status`, `track_info`, `get_track_length`, `get_track_position`, `list_backends`, `SEI.get`, `disambiguation`, `likes` and `collection`. They reply to the asker, so a server-side pipeline can read the state.
- `mycroft.stop`, backend state messages (`media.state`, `track.state`), `ovos.common_play.mpris.now_playing`, and the skill announcements.

### Voice intents

The voice skill does not apply the gate. "Turn on shuffle" from a satellite sends `ovos.common_play.shuffle.set` with the session of the satellite. The server-side player ignores the request, and the player of the satellite acts on it when it accepts that session (see [Configuration](#configuration)).

The skill does not know whether the satellite has a player that accepts the request. When no player does, nothing changes:

- Shuffle and repeat: the user still hears the confirmation, for example "shuffle is on".
- Like, unlike and seek: the user hears nothing. A like or an unlike that works plays a short sound. A seek that works is silent.

When a confirmation has no effect, look for one of these causes on the satellite:

- It has no player. The program on the satellite must embed one, as in the example below.
- Its player still has `validate_source: true`. The log of that player then has a warning that contains `this player acts only on the 'default' session`. The first ignored message of a session gives the warning, so it can name a different topic. Set `validate_source` to `false` on the satellite. The server-side player logs the same warning, and that is correct. Do not change the value on the server, because its player then acts on the requests of every satellite.
- An external MPRIS player plays the media. The shuffle and repeat intents change only the state of `ovos-media`.

Questions such as "is shuffle on" get the state of the player that answers `ovos.common_play.status`. On a server, that is the server-side player, so the answer does not describe the player of the satellite.

`MediaService` always starts the voice skill. When the server and the satellite both run it, both can handle one intent. The satellite then gets the request two times, so a relative seek moves two times. The user also hears the speech, or the sound of a like, two times.

No setting prevents this. The program on the satellite must embed the player alone, in place of `MediaService`:

```python
from ovos_media.player import OCPMediaPlayer

player = OCPMediaPlayer(bus, validate_source=False)
```

This player has no voice intents, no dialogs and no liked-songs search. The server must run `MediaService` for the intents, and its search does not find the songs that the satellite stores as liked.

`ovos-media` does not implement the classic `mycroft.audio.service.*` API. The legacy stack answers it, with its own session gate.

## Configuration

```json
{
  "media": {
    "validate_source": true
  }
}
```

- `true` (default): act only on the `default` session. This suits a normal device and a server-side daemon.
- `false`: act on every session. Use it on a daemon embedded in a HiveMind player.

`MediaService(validate_source=...)` and `OCPMediaPlayer(validate_source=...)` override the config value in code. An argument other than `None` always wins. With `None`, the player reads the config key on each message, so a satellite can change it without a restart.

## Why one player

The daemon stays one global player. The OCP pipeline holds per-session state on the server. Each device runs its own daemon. N virtual players in one daemon would collide on the backend events, because the reports of a backend plugin carry no session id. The daemon adds the session of the play request to the messages that it emits for a playback.

---
[← Bus API](bus-api.md) · [Home](index.md) · [MPRIS →](mpris.md)
