# Bus API
<!-- agent-hint
covers: every MessageBus topic that ovos-media subscribes to or emits, with the handler and the session gate
source: ovos_media/bus/api.py, ovos_media/bus/schemas.py, ovos_media/player/__init__.py, ovos_media/media_backends/base.py
generated: no
verify: python3 docs/check_examples.py
see: sessions.md
-->

This page lists every topic that the daemon answers, and the messages that it emits on the player path. The MPRIS exporter also sends `mycroft.volume.get` and `mycroft.volume.set`, and the voice skill sends its own dialog and intent messages. `OCPBusApi` (`ovos_media/bus/api.py`) holds one registration table for the player, `NowPlaying`, the catalog and `MediaService`. Each entry names the payload decoder, the session gate and the handler.

## How a message is handled

1. A decoder from `ovos_media/bus/schemas.py` checks the payload. A rejected payload never reaches the handler. A rejected `ovos.common_play.play` makes the voice skill speak `invalid_request`, when the session of the message passes the gate.
2. A gated topic then passes `is_default_session()`. See [Sessions](sessions.md).
3. A command that changes the player goes to the dispatcher and runs in arrival order. A query answers at the edge and does not wait for the dispatcher. `status`, `track_info` and `disambiguation` read the published `PlayerSnapshot`. See [Architecture](architecture.md#execution-model).

## Topics the daemon answers

### Daemon

| Topic | Reply | Notes |
| :--- | :--- | :--- |
| `ovos.common_play.ping` | `ovos.common_play.pong` | Proves that the daemon lives. |
| `opm.audio.query` | `opm.audio.query.response` with `{"plugins": [names], "configs": {name: {"supported_uris": [...], "remote": bool}}, "options": {}}` | Lists the loaded audio backends. |

### Transport and queue (gated, run on the dispatcher)

| Topic | Handler | Payload and effect |
| :--- | :--- | :--- |
| `ovos.common_play.play` | `handle_play_request` | `media`, optional `playlist`, `disambiguation`, `repeat`, `announce_end`. See [Getting started](getting-started.md#4-play-something). |
| `ovos.common_play.pause` | `handle_pause_request` | Pauses and sets `PlayerState.PAUSED`. |
| `ovos.common_play.play_pause` | `handle_pause_toggle_request` | Resumes when paused, else pauses. |
| `ovos.common_play.resume` | `handle_resume_request` | Resumes and sets `PlayerState.PLAYING`. |
| `ovos.common_play.stop` | `handle_stop_request` | Stops, then resets the queue and the flags. |
| `ovos.common_play.next` | `handle_next_request` | Runs `play_next`. See [Queue](queue.md#next-track-selection). |
| `ovos.common_play.previous` | `handle_prev_request` | Plays the previous track. At the first track it does nothing. |
| `ovos.common_play.seek` | `handle_seek_request` | `{"seekValue": ms}` for an absolute position, or `{"seconds": n}` for an offset from the current position. On a video track the player does not ask the backend for the position: the offset counts from the last `ovos.common_play.playback_time` value, or from the start of the track when there is none. A valid `seekValue` wins. A relative seek that goes before the start lands at 0. With no known position, a skill that declares `can_seek` gets the `seconds` offset itself. |
| `ovos.common_play.set_track_position` | `handle_set_track_position_request` | `{"position": ms}`. |
| `ovos.common_play.playlist.set` | `handle_playlist_set_request` | `{"tracks": [...]}` replaces the queue. A non-list value keeps the old queue. |
| `ovos.common_play.playlist.queue` | `handle_playlist_queue_request` | `{"tracks": [...]}` appends. |
| `ovos.common_play.playlist.clear` | `handle_playlist_clear_request` | Empties the queue. |
| `ovos.common_play.shuffle.set`, `ovos.common_play.shuffle.unset`, `ovos.common_play.shuffle.toggle` | `handle_set_shuffle`, `handle_unset_shuffle`, `handle_shuffle_toggle_request` | Shuffle flag. |
| `ovos.common_play.repeat.set`, `ovos.common_play.repeat.unset`, `ovos.common_play.repeat.toggle` | `handle_set_repeat`, `handle_unset_repeat`, `handle_repeat_toggle_request` | Repeat flag. `repeat.set` takes an optional `{"mode": "track"}`. |
| `ovos.common_play.like`, `ovos.common_play.unlike` | `handle_like`, `handle_unlike` | Add or remove `uri` (default: the current track) in the liked songs. With no URI and nothing playing, the skill speaks `nothing_playing`. |
| `ovos.common_play.duck`, `ovos.common_play.unduck` | `handle_duck_request`, `handle_unduck_request` | Lower and restore the volume. |
| `ovos.common_play.cork`, `ovos.common_play.uncork` | `handle_cork_request`, `handle_uncork_request` | Pause while the microphone is open, and resume. |
| `ovos.audio.output.started`, `ovos.audio.output.ended` | `handle_duck_request`, `handle_unduck_request` | [`ovos-audio`](https://github.com/OpenVoiceOS/ovos-audio) emits these on every TTS output. They share the duck handlers. |
| `recognizer_loop:record_begin` | `handle_cork_request` | Corks. |
| `recognizer_loop:record_end` | `handle_record_end` | Waits up to 8 seconds for `speak`. With none, it uncorks. It runs at the edge, not on the dispatcher. |
| `ovos.utterance.handled` | `handle_utterance_handled` | Resumes a corked player, or restores the volume of a ducked one. |

### Legacy topics (gated, run on the dispatcher)

| Topic | Handler | Payload and effect |
| :--- | :--- | :--- |
| `ovos.common_play.search.populate` | `handle_search_populate` | `{"playlist": [...], "replace": false, "sort_by_conf": true}` changes the search results that `ovos.common_play.disambiguation` returns. With `replace` true, the list replaces the results, and an empty list clears them. With `replace` false, each entry is added to the end. With `sort_by_conf` true, the results are sorted by `match_confidence`, highest first. An absent or non-list `playlist` keeps the results. |

OCP-1 does not name `ovos.common_play.search.populate`. The OCP pipeline sends it after `ovos.common_play.play` with all the search results. In OCP-1, the `disambiguation` field of `ovos.common_play.play` carries the search results. A play request with an empty or absent `disambiguation` sets the search results to its `playlist`.

### Not gated

| Topic | Handler | Payload and effect |
| :--- | :--- | :--- |
| `mycroft.stop` | `handle_mycroft_stop` | When not stopped: stops, resets, and emits `mycroft.stop.handled` with `{"by": "ovos-media"}`. |
| `ovos.common_play.mpris.now_playing` | `handle_mpris_now_playing` | Reflects an external MPRIS player. See [MPRIS](mpris.md#inbound-reflection). |
| `ovos.common_play.media.state` | `handle_player_media_update` | Backend and player state messages. See [Backend events](backend-events.md). |
| `ovos.common_play.track.state` | `NowPlaying.handle_track_state_change` | Confirms playback. |
| `ovos.common_play.playback_time` | `NowPlaying.handle_sync_seekbar` | `{"length": ms, "position": ms}`. |
| `ovos.common_play.announce` | `MediaCatalog.handle_skill_announce` | An OCP skill announces itself, with its media types and `can_seek`. |
| `ovos.common_play.skills.detach` | `MediaCatalog.handle_ocp_skill_detach` | Removes a skill. |

`ovos.common_play.play` also reaches `NowPlaying.handle_external_play`, which gates on the session as well.

### Queries (not gated, answered at the edge)

| Topic | Reply payload |
| :--- | :--- |
| `ovos.common_play.status` | `ovos.common_play.status.response` with `playback_type`, `media_type`, `player_state`, `loop_state`, `media_state`, `shuffle`, `playlist_position`, `playlist_size`, `title`, `artist`, `image`, `next_track`, `next_track_hint`. |
| `ovos.common_play.track_info` | The `as_dict` of the current track, with `album`. `album` is empty when the source reports none. |
| `ovos.common_play.get_track_length` | `{"length": ms}`. 0 stands for unknown. |
| `ovos.common_play.get_track_position` | `{"position": ms}`. An unknown position is 0. |
| `ovos.common_play.list_backends` | The `available_backends()` dict of the audio manager. |
| `ovos.common_play.SEI.get` | `{"SEI": [...]}`: the identifiers that the stream extractors support. |
| `ovos.common_play.disambiguation` | `{"entries": [...]}`: the search results of the last play request, in their current order. `ovos.common_play.search.populate` can change them, and a stop empties them. A result that is a playlist is one entry, with its tracks in `playlist` and no `uri`. |
| `ovos.common_play.likes` | `{"entries": [...]}`: the liked songs. |
| `ovos.common_play.collection` | `{"name": ..., "entries": [...]}` |

Each reply uses the query topic with `.response` at the end. For an audio track, length and position come live from the backend. For other tracks, they are the last values from `ovos.common_play.playback_time` or from the track metadata.

To play a different search result, send its entry as `media` in `ovos.common_play.play`. To play one track of a playlist result, send the track as `media` and the tracks of that playlist as `playlist`. In both cases, send all the `entries` as `disambiguation`, or the other results are lost. The play request sorts the results by `match_confidence`, highest first, so the order can change.

### Named collections

`ovos.common_play.collection` takes `{"name": "recently played"}` or `{"name": "most played"}`. It also accepts the keyword synonyms of each collection (`ovos_media/catalog/keywords.py`), case-insensitively. Each reply holds at most 50 entries from the play history. An unknown name, a missing name, a non-string name and a disabled history store all answer with an empty list. The name "liked songs" belongs to `ovos.common_play.likes` and answers empty here. The synonyms are English only (see [Issue 246](https://github.com/OpenVoiceOS/ovos-media/issues/246)).

## Messages the daemon emits

| Topic | Emitter | Payload |
| :--- | :--- | :--- |
| `ovos.common_play.player.state` | `OCPMediaPlayer.set_player_state` | `{"state": PlayerState}` |
| `ovos.common_play.media.state` | `set_media_state`, `BaseMediaService` | `{"state": MediaState}` |
| `ovos.common_play.track.state` | `BaseMediaService`, `SkillPlayerAdapter.play` | `{"state": TrackState}` |
| `ovos.common_play.status.response` | `handle_status` | Status snapshot. The player also sends it at start-up and after every state change and `set_now_playing`. |
| `ovos.common_play.SEI.get.response` | `handle_get_SEIs` | Also sent at start-up. |
| `ovos.common_play.pong` | ping handler | none |
| `ovos.common_play.search.stop` | `OCPMediaPlayer.stop` | none |
| `ovos.common_play.<skill_id>.<verb>` | `SkillPlayerAdapter` | Verbs: `play`, `pause`, `resume`, `stop`, `next`, `previous`, `seek`. |
| `ovos.common_play.register_keyword` | `KeywordRegistrar` | Teaches the [OCP pipeline](https://github.com/OpenVoiceOS/ovos-ocp-pipeline-plugin) the liked-song and history keywords. |
| `mycroft.audio.play_sound` | `on_invalid_stream`, `handle_like`, `handle_unlike` | `{"uri": "snd/error.mp3"}` or `{"uri": "snd/acknowledge.mp3"}` |
| `mycroft.stop.handled` | `handle_mycroft_stop`, `BaseMediaService` | `{"by": "ovos-media"}` or `{"by": "OCP"}` |

A reply keeps the session of the request. A report about a playback keeps the session of the play request that started it.

One `mycroft.stop` can give two `mycroft.stop.handled` messages. Both carry the session of the stop request:

| `by` | Sent when | Context |
| :--- | :--- | :--- |
| `OCP` | A backend stopped a track, for `ovos.common_play.stop` and `mycroft.stop`. A skill or an external MPRIS player that plays the track gives none. | A reply: its `destination` is the `source` of the request. |
| `ovos-media` | `mycroft.stop` stopped the player. A player that is already stopped sends none. | The `source` and `destination` of the request, not swapped. |

Two stops in the first second of a track give one `OCP` message. It replies to the first request.

A stop that no bus message asked for, such as an MPRIS Stop, gives an `OCP` message with no `destination`.

## Known limits

- A play request with a media entry that has no `playback` field plays nothing and reports no error ([#353](https://github.com/OpenVoiceOS/ovos-media/issues/353)).
- A text `match_confidence` on a playlist result in `disambiguation` stops the play request ([#357](https://github.com/OpenVoiceOS/ovos-media/issues/357)).
- When the last track ends with `autoplay` off, or when the player speaks `playback_failed`, the player keeps the play request. If a later `previous` or `next` starts a track, that track plays with the context and the `announce_end` value of that request ([#335](https://github.com/OpenVoiceOS/ovos-media/issues/335)).
- A status answer can be older than the last state report ([#348](https://github.com/OpenVoiceOS/ovos-media/issues/348)).
- `ovos.common_play.list_backends` reports only the audio backends ([#368](https://github.com/OpenVoiceOS/ovos-media/issues/368)).

## Topics without a subscriber

`ovos.common_play.home`, `.search.start` and `.search.end` are signals from the OCP pipeline for a GUI. This daemon has no GUI and no state to change for them, so it does not subscribe to them. A message with no subscriber is legal.

`ovos-media` does not implement the classic `mycroft.audio.service.*` API. The legacy stack answers it. See the [Migration guide](migration-guide.md).

---
[← Architecture](architecture.md) · [Home](index.md) · [Sessions →](sessions.md)
