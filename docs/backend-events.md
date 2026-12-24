# Backend events (MediaBackend v2)
<!-- agent-hint
covers: the MediaBackend v2 event contract and the message sequence for play, pause, stop, natural end and error
source: ovos_media/media_backends/base.py:_play, ovos_media/media_backends/base.py:_handle_backend_event, ovos_media/media_backends/base.py:_perform_stop, ovos_media/player/events.py:handle_player_media_update, ovos-plugin-manager ovos_plugin_manager/templates/media.py
generated: no
verify: grep -q 'def _handle_backend_event' ovos_media/media_backends/base.py && grep -q 'PlaybackEvent.TRACK_START' ovos_media/media_backends/base.py && grep -q 'invalid_stream_delay: float = 3.0' ovos_media/player/__init__.py && grep -q 'def handle_playback_ended' ovos_media/player/events.py
see: media-providers.md
-->

A v2 backend plugin reports what it observes with `PlaybackEvent` values. The daemon turns those reports into `ovos.common_play.*` messages and drives the player state. This page lists the contract and the message sequence for play, pause, stop, natural end and error.

## The contract

The template is `ovos_plugin_manager.templates.media.MediaBackend` in [`ovos-plugin-manager`](https://github.com/OpenVoiceOS/ovos-plugin-manager) (`ovos-plugin-manager>=3.1.0a1`).

| Rule | Detail |
| :--- | :--- |
| `load_track(uri, metadata=None)` returns `True` or `False` | It reports nothing. The daemon emits `LOADED_MEDIA` on `True` and `INVALID_MEDIA` on `False`, on `None` and on an exception. |
| The plugin reports events with `self.report(event, **data)` | `report` calls the reporter that the daemon bound through `bind_event_reporter`. The reporter runs on the thread of the caller. |
| The plugin never emits `ovos.common_play.*` state messages | The daemon owns that wire. `self.bus` is for plugin-private traffic. |
| The plugin attaches `uri=` to `END_OF_MEDIA`, `ERROR` and `STOPPED` | The daemon drops an event whose `uri` differs from the loaded URI. Without `uri`, the daemon cannot detect a stale event. For `TRACK_START`, `PAUSED` and `RESUMED`, the daemon drops the event only when its `uri` is the URI loaded just before. |
| `stop()` is a template method | It sets a stop flag and calls `_stop()`. Plugins implement `_stop()`. |
| `report_track_end(uri, error)` picks the event | `ERROR` when `error` is set, `STOPPED` when `stop()` ran since the last report, else `END_OF_MEDIA`. |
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

The service drops an event when the reporting backend is not the active backend (`self.current`). It also drops an `END_OF_MEDIA`, `ERROR` or `STOPPED` whose `uri` differs from the loaded URI, and a `TRACK_START`, `PAUSED` or `RESUMED` whose `uri` is the URI loaded just before. A `uri` that the service did not load passes for these three events, because one loaded URI can play more than one track. An event without `uri` passes. `TRACK_START` may arrive before `play()` is called, because some engines start in `load_track`.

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

When another backend of the same manager plays, step 3 stops it.

If `load_track` returns `False`, raises, or no backend claims the URI, the service emits `INVALID_MEDIA` and the error sequence below follows. A track of an earlier request stops too.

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

`pause()` emits no track or media message. The player sets `PlayerState.PAUSED` itself, so a plugin needs no `PAUSED` report. A plugin reports `PAUSED` or `RESUMED` only when the user pauses or resumes from outside OVOS, such as from the Chromecast app. The daemon never waits for one after a `pause()` call.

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
4. A stop within one second of the start of the track runs when that second ends.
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
2. The player stops the backend, speaks `track_failed` once per queue, sets `PlayerState.STOPPED`, and with `autoplay` on calls `on_invalid_stream`.
3. `on_invalid_stream` plays the error sound, marks the URI as failed, and schedules `play_next` after `invalid_stream_delay` (3 seconds).
4. A later play, stop or reset raises the dispatcher epoch, and the retry is dropped.
5. The player remembers failed URIs until a track plays. Shuffle skips them. When every track failed and shuffle or repeat is on, or when the repeated track failed, the player stops and speaks `playback_failed`.

A stream that fails validation before any backend runs follows the same steps. The player emits `INVALID_MEDIA` itself, and the steps 2 to 5 apply.

## Late reports

The player handles each `media.state` on its dispatcher, after the commands that came before it. A later play, a stop from the bus or an external MPRIS player can thus end the playback first. The player then ignores the report: it does not advance the queue, stop the new track or speak. After a stop, a failure of the stopped track is silent too.

## Limits

- `PAUSED` and `RESUMED` are observation-only. A plugin without an external observer never reports them.
- A plugin that reports an event without `uri` gets no stale-event protection for that event.
- A late `TRACK_START`, `PAUSED` or `RESUMED` of a track inside an earlier loaded album or playlist passes, because its `uri` was not loaded. A late event from two or more loads back passes.
- A `TRACK_START`, `PAUSED` or `RESUMED` of a track inside a loaded album or playlist is dropped when that track was the load just before.
- The daemon plays one track at a time. It does not preload the next track on a second backend instance. [Queue](queue.md#known-limits) links the issue.

---
[← Backends](backends.md) · [Home](index.md) · [Media providers →](media-providers.md)
