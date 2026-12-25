# Backend events (MediaBackend v2)
<!-- agent-hint
covers: the MediaBackend v2 event contract and the message sequence for play, pause, stop, natural end and error
source: ovos_media/media_backends/base.py:_play, ovos_media/media_backends/base.py:_handle_backend_event, ovos_media/media_backends/base.py:_perform_stop, ovos_media/player/events.py:handle_player_media_update, ovos-plugin-manager ovos_plugin_manager/templates/media.py
generated: no
verify: grep -nE 'def _handle_backend_event|def handle_playback_ended|def on_invalid_stream|invalid_stream_delay: float = 3.0' ovos_media/media_backends/base.py ovos_media/player/events.py ovos_media/player/__init__.py
see: media-providers.md
-->

A v2 backend plugin reports what it observes with `PlaybackEvent` values. The daemon turns those reports into `ovos.common_play.*` messages and drives the player state. This page lists the contract and the message sequence for play, pause, stop, natural end and error.

## The contract

The template is `ovos_plugin_manager.templates.media.MediaBackend` in [`ovos-plugin-manager`](https://github.com/OpenVoiceOS/ovos-plugin-manager) (`ovos-plugin-manager>=3.1.0a1`).

| Rule | Detail |
| :--- | :--- |
| `load_track(uri, metadata=None)` returns `True` or `False` | The return value reports the load. An engine that starts playback in `load_track` reports `TRACK_START` there. The daemon emits `LOADED_MEDIA` on `True` and `INVALID_MEDIA` on `False`, on `None` and on an exception. |
| The plugin reports events with `self.report(event, **data)` | `report` calls the reporter that the daemon bound through `bind_event_reporter`. The reporter runs on the thread of the caller. |
| The plugin never emits `ovos.common_play.*` state messages | The daemon owns that wire. `self.bus` is for plugin-private traffic. |
| The plugin attaches `uri=` to `END_OF_MEDIA`, `ERROR` and `STOPPED` | The daemon drops one of these events when its `uri` differs from the loaded URI. For `TRACK_START`, `PAUSED` and `RESUMED`, the daemon drops the event only when its `uri` is the URI loaded just before. |
| `END_OF_MEDIA` and `ERROR` need a `uri` | From `ovos-plugin-manager` 3.1.1a1, `report()` drops them when they have no `uri`, and logs an error. |
| `stop()` is a template method | It sets a stop flag and calls `_stop()`. Plugins implement `_stop()`. From `ovos-plugin-manager` 3.2.4a1, a `TRACK_START` that arrives up to 30 seconds after `stop()`, for a play that had not started, is not forwarded. The template calls `_stop()` again. |
| `report_track_end(uri, error)` picks the event | `ERROR` when `error` is set. `STOPPED` when `stop()` ran since the last report or ended the current play. Else `END_OF_MEDIA`. |
| A subprocess backend reports a non-zero exit as `ERROR` | A failed process must never count as a natural end. |
| A backend with an external observer reports from the observer only | The verbs `play`, `pause`, `resume` and `stop` then make no `report()` call of their own. |
| The daemon holds no lock across a plugin call | A plugin may call `report()` from inside `stop()`. |

### Events and what the daemon does

| `PlaybackEvent` | Daemon action (`BaseMediaService._handle_backend_event`) |
| :--- | :--- |
| `TRACK_START` | Emits `ovos.common_play.track.state` with `PLAYING_AUDIO`, `PLAYING_VIDEO` or `PLAYING_WEBVIEW`, by the namespace of the service. |
| `END_OF_MEDIA` | Emits `ovos.common_play.media.state` with `END_OF_MEDIA`. |
| `ERROR` | Logs `data["error"]` and emits `ovos.common_play.media.state` with `INVALID_MEDIA`. |
| `PAUSED`, `RESUMED` | Observation only. Calls the player callback `on_external_event`, which sets `PlayerState.PAUSED` or `PLAYING`. |
| `STOPPED` | Calls `on_external_event`, which records a stop request and sets `PlayerState.STOPPED`. |

The service drops an event when the reporting backend is not the active backend (`self.current`). It also drops an `END_OF_MEDIA`, `ERROR` or `STOPPED` whose `uri` differs from the loaded URI, and a `TRACK_START`, `PAUSED` or `RESUMED` whose `uri` is the URI loaded just before. A `uri` that the service did not load passes for these three events, because one loaded URI can play more than one track. The service passes an event that has no `uri`. `TRACK_START` may arrive before `play()` is called, because some engines start in `load_track`.

The daemon binds the reporter of every backend at load time. It binds the selected backend again on each play.

## Play

```mermaid
sequenceDiagram
    participant C as Bus client
    participant P as OCPMediaPlayer
    participant S as BaseMediaService
    participant B as MediaBackend
    C->>P: ovos.common_play.play
    P->>P: set_now_playing, validate_stream
    P->>S: play(uri, preferred)
    S->>B: bind_event_reporter
    S->>B: load_track(uri)
    B-->>S: True
    S-->>C: media.state LOADED_MEDIA
    S->>B: play()
    B-->>S: report(TRACK_START)
    S-->>C: track.state PLAYING_AUDIO
    P-->>C: player.state PLAYING
    P-->>C: status.response
```

`media.state`, `track.state`, `player.state` and `status.response` abbreviate `ovos.common_play.media.state`, `.track.state`, `.player.state` and `.status.response`.

1. The bus edge decodes the request, checks the session gate and submits `handle_play_request` to the dispatcher.
2. `OCPMediaPlayer.play` sets `media_state` to `LOADING_MEDIA` without a message, resolves a deferred URI, and records the play in the history.
3. `BaseMediaService._play` picks the backend, calls `load_track`, and emits `LOADED_MEDIA` on `True`.
4. It calls `play()`. The plugin reports `TRACK_START`, and the service emits `track.state`.
5. `NowPlaying` sets `PlayerState.PLAYING` when `track.state` arrives. `play()` sets the same state once the adapter call returns. The first of the two emits `player.state`. The other finds the state set and does nothing.

If `load_track` returns `False`, raises, or no backend claims the URI, the service emits `INVALID_MEDIA` and the error sequence below follows.

## Pause and resume

```mermaid
sequenceDiagram
    participant C as Bus client
    participant P as OCPMediaPlayer
    participant S as BaseMediaService
    participant B as MediaBackend
    C->>P: ovos.common_play.pause
    P->>S: pause()
    S->>B: pause()
    P-->>C: player.state PAUSED
    C->>P: ovos.common_play.resume
    P->>S: resume()
    S->>B: resume()
    S-->>C: track.state PLAYING_AUDIO
    P-->>C: player.state PLAYING
```

`pause()` emits no track or media message. The player sets `PlayerState.PAUSED` itself, so a plugin needs no `PAUSED` report. Only a plugin with an external observer reports `PAUSED` and `RESUMED`. It reports each transition that it sees. This includes a transition that a verb of the plugin caused, and one from outside OVOS, such as from the Chromecast app. The daemon never waits for one after a `pause()` call. These limits apply:

- The daemon reports `PAUSED` also when the player did not pause ([#332](https://github.com/OpenVoiceOS/ovos-media/issues/332)).
- A resume or a pause after the last track ended changes the player state, although nothing plays ([#345](https://github.com/OpenVoiceOS/ovos-media/issues/345)).
- After a `STOPPED` report from outside OVOS and a resume, the queue does not advance at the end of the track ([#350](https://github.com/OpenVoiceOS/ovos-media/issues/350)).

## Stop

```mermaid
sequenceDiagram
    participant C as Bus client
    participant P as OCPMediaPlayer
    participant S as BaseMediaService
    participant B as MediaBackend
    C->>P: ovos.common_play.stop
    P->>P: flag stop request, bump retry epoch
    P-->>C: ovos.common_play.search.stop
    P->>S: stop()
    S->>B: stop() then _stop()
    B-->>S: True
    S-->>C: media.state END_OF_MEDIA
    S-->>C: mycroft.stop.handled by OCP
    P-->>C: player.state STOPPED
    P->>P: reset: clear queue and current track
    P-->>C: media.state NO_MEDIA
```

1. `OCPMediaPlayer.stop` flags the stop request before it asks the backend, because the backend causes an `END_OF_MEDIA` message. The flag stops the queue from advancing when that message arrives (`handle_playback_ended`). When a play command runs before that message arrives, the message does not change the track that the play started.
2. `BaseMediaService.stop` clears `self.current` before it calls the plugin. A `STOPPED` report from inside `stop()` therefore finds no active backend and is dropped.
3. The service emits `END_OF_MEDIA` and `mycroft.stop.handled` only when `_stop()` returns `True`.
4. A stop within one second of the start of the track runs when that second ends. Such a stop leaves the media state at `END_OF_MEDIA` ([#343](https://github.com/OpenVoiceOS/ovos-media/issues/343)).
5. `handle_stop_request` and `handle_mycroft_stop` call `reset()` after `stop()`. The queue, the current-track entry, shuffle and repeat clear. `media.state` `NO_MEDIA` is emitted when the media state changes.

`pause` keeps the queue. `stop` clears it.

## Natural end

```mermaid
sequenceDiagram
    participant C as Bus client
    participant P as OCPMediaPlayer
    participant S as BaseMediaService
    participant B as MediaBackend
    B-->>S: report(END_OF_MEDIA, uri)
    S-->>C: media.state END_OF_MEDIA
    C->>P: media.state END_OF_MEDIA
    P->>P: reset current track, handle_playback_ended
    alt autoplay on and queue not empty
        P->>P: play_next
        P->>S: play(next uri)
    else autoplay off or empty queue
        P-->>C: player.state STOPPED
    end
```

1. The service forwards the report if the backend is active and the `uri` matches.
2. `handle_player_media_update` ignores a state equal to the stored `media_state`. Two `END_OF_MEDIA` messages therefore advance the queue once.
3. `handle_playback_ended` advances the queue when the queue holds tracks, `autoplay` is `true`, the playback type is neither `MPRIS` nor `UNDEFINED`, and no stop was requested.
4. At the end of the queue, `play_next` sets `PlayerState.STOPPED` and speaks `queue_finished`, unless the play request set `announce_end` to `false`. [Queue](queue.md#next-track-selection) shows how `play_next` selects a track.

## Error

```mermaid
sequenceDiagram
    participant C as Bus client
    participant P as OCPMediaPlayer
    participant S as BaseMediaService
    participant B as MediaBackend
    B-->>S: report(ERROR, error, uri)
    S-->>C: media.state INVALID_MEDIA
    C->>P: media.state INVALID_MEDIA
    P-->>C: player.state STOPPED
    alt autoplay on
        P-->>C: mycroft.audio.play_sound snd/error.mp3
        Note over P: mark uri failed, wait 3 s
        P->>P: play_next
    end
```

1. The service logs the error and emits `INVALID_MEDIA`. It keeps `self.current`, because the player owns the move away from a failed track.
2. The player speaks `track_failed` once until a track plays or the player resets, sets `PlayerState.STOPPED`, and with `autoplay` on calls `on_invalid_stream`.
3. `on_invalid_stream` plays the error sound, marks the URI as failed, and schedules `play_next` after `invalid_stream_delay` (3 seconds).
4. A later play, stop or reset raises the dispatcher epoch, and the retry is dropped.
5. The player remembers failed URIs until a track plays. Shuffle skips them. When every track failed and shuffle or repeat is on, or when the repeated track failed, the player stops and speaks `playback_failed`.

A stream that fails validation before any backend runs calls `on_invalid_stream` directly. It sends no `INVALID_MEDIA`, no `track_failed` dialog and no `player.state`, and it moves on after 3 seconds regardless of `autoplay`. When the first track of a queue fails this way, `mycroft.stop` does not cancel the retry ([#327](https://github.com/OpenVoiceOS/ovos-media/issues/327)).

## Limits

- `PAUSED` and `RESUMED` are observation-only. A plugin without an external observer never reports them.
- A `STOPPED`, `TRACK_START`, `PAUSED` or `RESUMED` with no `uri` gets no stale-event protection.
- A late `TRACK_START`, `PAUSED` or `RESUMED` of a track inside an earlier loaded album or playlist passes, because its `uri` was not loaded. A late event from two or more loads back passes.
- A `TRACK_START`, `PAUSED` or `RESUMED` of a track inside a loaded album or playlist is dropped when that track was the load just before.
- A media state of an earlier play can act on a later play ([#298](https://github.com/OpenVoiceOS/ovos-media/issues/298)).
- A load that fails after a stop still speaks `track_failed` and plays the error sound ([#299](https://github.com/OpenVoiceOS/ovos-media/issues/299)).
- A track that no backend can load, or that fails stream validation, can leave the old track playing ([#359](https://github.com/OpenVoiceOS/ovos-media/issues/359), [#351](https://github.com/OpenVoiceOS/ovos-media/issues/351)).
- A play request that fails ends the music that plays ([#382](https://github.com/OpenVoiceOS/ovos-media/issues/382)).
- A stream that fails validation advances the queue even with `autoplay` off ([#263](https://github.com/OpenVoiceOS/ovos-media/issues/263)).
- The daemon plays one track at a time. It does not preload the next track on a second backend instance. [Queue](queue.md#known-limits) links the issue.

---
[← Backends](backends.md) · [Home](index.md) · [Media providers →](media-providers.md)
