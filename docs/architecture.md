# Architecture
<!-- agent-hint
covers: the layers of the ovos-media daemon, its execution model, state machine and voice front-end
source: ovos_media/service.py, ovos_media/player/__init__.py, ovos_media/player/dispatcher.py, ovos_media/skill.py, ovos_media/catalog/
generated: no
verify: for f in service.py skill.py player/dispatcher.py player/queue.py player/tree.py player/now_playing.py player/roster.py player/adapters.py player/streams.py bus/api.py bus/schemas.py catalog/catalog.py catalog/likes.py catalog/history.py catalog/keywords.py mpris/loop.py mpris/exporter.py mpris/manager.py; do test -f ovos_media/$f || exit 1; done
see: bus-api.md
-->

This page explains the layers of the daemon, how commands run in order, and how the state enums move. For the topics, see [Bus API](bus-api.md).

## The media flow end to end

```mermaid
flowchart TD
    U["utterance"] --> P["ovos-core: OCP pipeline<br/>classify, query providers, rank"]
    P -->|ovos.common_play.play| M["ovos-media<br/>queue, current track, backend dispatch"]
    M --> B["playback backend<br/>opm.media.audio, .video, .web"]
    B --> X["stream extractor<br/>opm.ocp.extractor"]
    M -->|state messages| S["bus clients and MPRIS"]
```

The pipeline finds and ranks media. It never plays anything. `ovos-media` is a bus-connected service, not a skill. It owns the queue, the current-track entry, the state and the choice of backend. A backend plays one track. An extractor resolves a deferred `{sei}//{uri}` identifier when playback starts.

## Layers

| Layer | Code | Role |
| :--- | :--- | :--- |
| `MediaService` | `ovos_media/service.py` | The process entry point, a `Thread`. It opens the bus connection, builds the liked-songs store, the history store, `OCPMediaPlayer` and `OCPVoiceSkill`, and registers the daemon topics last. |
| `OCPMediaPlayer` | `ovos_media/player/__init__.py` | The virtual player. It is not a skill. It holds the state machine, the queue, `NowPlaying`, the roster of players and the three backend managers. |
| Backend events | `ovos_media/player/events.py` | `BackendEventsMixin`, the player methods that react to backend events and to failed media. |
| Queue policy | `ovos_media/player/policy.py` | `QueuePolicyMixin`, the player methods that select the next or previous track and read the shuffle and repeat settings. |
| Bus handlers | `ovos_media/player/handlers.py` | `BusHandlersMixin`, the player methods that answer bus requests and queries. |
| Backend managers | `ovos_media/media_backends/` | `AudioService`, `VideoService` and `WebService` load the plugins and select one for a URI. See [Backends](backends.md). |
| Bus edge | `ovos_media/bus/api.py` | One table of subscriptions for the daemon, the player, `NowPlaying` and the catalog. The same table drives teardown. |
| Payload schemas | `ovos_media/bus/schemas.py` | One function per rule: finite numbers, no newline characters in a URI, entry-by-entry track coercion, bare integer states. |
| Queue | `ovos_media/player/queue.py`, `tree.py` | `PlayQueue` owns the user queue as a `PlayTree`. A second `PlayQueue` holds the search results. See [Queue](queue.md). |
| `NowPlaying` | `ovos_media/player/now_playing.py` | The current track and its seek position. |
| Roster and adapters | `ovos_media/player/roster.py`, `adapters.py` | One interface over the audio, video and web managers, the playing skill and external MPRIS players. |
| Catalog | `ovos_media/catalog/` | `MediaCatalog` (announced skills and search results), `LikedSongsStore`, `PlayHistoryStore` and `KeywordRegistrar`. |
| MPRIS | `ovos_media/mpris/` | The D-Bus exporter and the external-player manager. See [MPRIS](mpris.md). |

The backend managers hold no bus subscription. Each v2 backend reports through a reporter callback that the manager binds. See [Backend events](backend-events.md).

### NowPlaying

`OCPMediaPlayer.now_playing` is a `NowPlaying` instance, a `MediaEntry` subclass that holds the metadata, the `TrackState` and the seek position of the current track. The bus edge routes `ovos.common_play.track.state`, `ovos.common_play.play` and `ovos.common_play.playback_time` to it. The player calls `on_end_of_media` itself, as a plain method call, so the reset cannot race the autoplay decision that reads the finished track. When a backend confirms playback with a `PLAYING_*` track state, `NowPlaying` sets `PlayerState.PLAYING`. It ignores that confirmation after a stop request.

No `TrackState` value means paused. Pause lives in `PlayerState`.

## The voice front-end

`MediaService` builds one real skill, `OCPVoiceSkill` (`ovos_media/skill.py`). It is the only part of the daemon that speaks. It owns the media intents, the liked-songs search and every dialog. Playback code never calls `speak_dialog`. When a track fails, a queue ends or no backend exists, the player asks its catalog to announce a dialog, and the skill speaks it. A player without the skill stays silent. Intent and dialog files exist for `en-us` and `da-dk` (`ovos_media/locale/`).

Do not check the session in an intent handler. Send the control request with `message.forward(...)`, which keeps the session, so that the player of that session can act on it. The gate of the bus handlers (`gated=True` in `ovos_media/bus/api.py`) keeps the player of this daemon out of other sessions, unless `validate_source` is false. See [Sessions](sessions.md#voice-intents).

| Intent | Effect |
| :--- | :--- |
| What song, album or artist is this | Reads the status reply and speaks the title or the artist. The album comes from the `track_info` reply. When the source reports no album, the skill says so. |
| Shuffle on, shuffle off | Emits `ovos.common_play.shuffle.set` or `.unset`. |
| Is shuffle on | Reads the `shuffle` flag. It changes nothing. |
| What is next | Reads `next_track` and `next_track_hint`. See [Queue](queue.md#preview). |
| Like, unlike | Emits `ovos.common_play.like` or `.unlike`. The [OCP pipeline](https://github.com/OpenVoiceOS/ovos-ocp-pipeline-plugin) leaves these intents off in favour of this skill. |
| Repeat on, repeat off | Emits `repeat.set` with no mode (repeat the queue) or `repeat.unset`. |
| Repeat this song | Emits `repeat.set` with `{"mode": "track"}`. |
| Skip forward, skip back | Reads a length of time from the utterance and emits `ovos.common_play.seek` with positive or negative `seconds`. |

The seek amount is the first length of time in the utterance, which chronologia reads in the language of the session: "a minute and a half" seeks 90 seconds and "to minutter" seeks 120. A whole number without a unit counts seconds. An utterance without an amount seeks 10 seconds, and so does a length below one second. The intent sets the direction, so "go back minus 30 seconds" moves back. A fraction counts only as part of a length: "half a minute" seeks 30 seconds, and "the second half" seeks the default 10 seconds.

## Execution model

Commands reach the player from several threads: the bus client pool, the MPRIS thread and the timer behind the retry after a bad stream. Everything that changes the player runs on one worker thread, the `Dispatcher` (`ovos_media/player/dispatcher.py`). It drains a FIFO queue.

- The bus edge submits one command per accepted message, in arrival order.
- The MPRIS thread submits at its boundary. A `Next` from a desktop widget is a queued command.
- The retry after `INVALID_MEDIA` carries the dispatcher epoch. `play()`, `stop()` and `reset()` raise the epoch. A retry with an old epoch is dropped when it runs.
- `play()` captures the current track and resolves its stream on one background worker. The result returns to the command queue with the epoch of that play. A later `play()`, `stop()` or `reset()` raises the epoch, and the player drops the stale result before it reaches a backend.

One writer means the state machine needs no lock. Two `END_OF_MEDIA` events are two commands, and the second sees the state that the first wrote.

Reads are not serialized. `PlayerSnapshot` is an immutable view that the player republishes after every command. The query topics answer from it at the edge, so a status request never waits behind a playback command. The live position and length come straight from the backend, which is the one sanctioned read from another thread. `Dispatcher.settle()` waits until the player is idle, including stream extraction and work that a command queues with a bus emit. Tests use it to read the player state after an emit.

No dispatched command may block. `handle_record_end` waits up to 8 seconds for a `speak` message, so it runs at the edge and submits only the resume.

## State machine

`OCPMediaPlayer` tracks two enums from `ovos_utils.ocp`.

### PlayerState

| Value | Meaning |
| :--- | :--- |
| `PLAYING` | Media plays. |
| `PAUSED` | Playback pauses and can resume. |
| `STOPPED` | Nothing plays. |

`set_player_state` is the only writer. It stores the state, emits `ovos.common_play.player.state`, updates MPRIS and sends the full status reply.

### MediaState

| Value | Meaning |
| :--- | :--- |
| `NO_MEDIA` | Nothing is loaded, or no backend exists. |
| `LOADING_MEDIA` | `play()` started. This value is set without a message. |
| `LOADED_MEDIA` | The backend loaded the track. |
| `BUFFERED_MEDIA` | The external-player path uses this value for a playing track. |
| `END_OF_MEDIA` | A track ended, or a stop ended it. `NowPlaying` resets. |
| `INVALID_MEDIA` | The track cannot play. The player stops, and retries the next track when `autoplay` is on. |

`LOADING_MEDIA` exists so that two bad tracks in a row each produce a distinct `INVALID_MEDIA` change.

## Bus as the UI contract

The daemon has no GUI. A client subscribes to `ovos.common_play.player.state`, `.media.state`, `.track.state` and `.status.response`, and sends `ovos.common_play.status` for a snapshot. Video and web backends render their own content and report state on the same topics.

## MPRIS

OCP is a desktop MPRIS player by default. `OCPMediaPlayer.__init__` builds `OcpMprisExporter` unless `enable_mpris` is `false`. The exporter runs on its own thread. A machine without a session bus logs one warning and keeps running. An external player can show as the current-track entry (`PlaybackType.MPRIS`). [MPRIS](mpris.md) covers both directions.

## Per-session behaviour

The OCP pipeline tracks one player proxy for each session. `ovos-media` stays one player that is bound to its own device, the `default` session. Gated handlers ignore a command from another session, and queries stay open. [Sessions](sessions.md) has the details.

---
[← Queue](queue.md) · [Home](index.md) · [Bus API →](bus-api.md)
