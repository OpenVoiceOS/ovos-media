# Plugin migration
<!-- agent-hint
covers: how to port a MediaBackend v1 playback plugin to the v2 event contract
source: ovos-plugin-manager ovos_plugin_manager/templates/media.py, ovos_media/media_backends/base.py, ovos_media/player/__init__.py
generated: no
verify: python3 -c "import re,subprocess,sys; t=open('docs/plugin-migration.md').read(); c=re.search(r'\x60\x60\x60python\n(.*?)\x60\x60\x60',t,re.S).group(1); w=re.search(r'\x60\x60\x60text\n(.*?)\x60\x60\x60',t,re.S).group(1); p=subprocess.run([sys.executable,'-'],input=c,text=True,capture_output=True); assert p.returncode==0 and p.stdout==w,(p.stdout,p.stderr,w)"
see: backend-events.md
-->

This page ports a playback plugin from the MediaBackend v1 template to the v2 template of `ovos-plugin-manager`. `ovos-media` requires v2 (`ovos-plugin-manager>=3.1.0a1`, `pyproject.toml`). The daemon identifies two common v1 failures. It skips a plugin whose constructor raises `TypeError`. It treats a `load_track` return of `None` as a failed load. Both cases log that the plugin is likely a v1 plugin (`ovos_media/media_backends/base.py`, `_load_plugin` and `_play`).

## Example

This script ports a minimal audio backend without an observer and drives it the way the daemon does. Run it with `ovos-plugin-manager>=3.1.0a1` installed:

```python
from ovos_plugin_manager.templates.media import AudioPlayerBackend, PlaybackEvent

URI = "https://example.com/track.mp3"


class PortedBackend(AudioPlayerBackend):
    can_seek = False

    def supported_uris(self):
        return ["http", "https", "file"]

    def load_track(self, uri, metadata=None) -> bool:
        self._uri = uri
        return True  # the daemon emits LOADED_MEDIA on True

    def play(self):
        self.report(PlaybackEvent.TRACK_START, uri=self._uri)

    def _stop(self) -> bool:
        self.report(PlaybackEvent.STOPPED, uri=self._uri)
        return True

    def pause(self):
        pass  # no observer: PAUSED is never reported

    def resume(self):
        pass  # no observer: RESUMED is never reported


class V1ShapedBackend(AudioPlayerBackend):
    """A v1-shaped plugin: it implements stop(), not _stop()."""

    def supported_uris(self):
        return ["file"]

    def load_track(self, uri, metadata=None):
        return True

    def play(self):
        pass

    def stop(self):
        return True

    def pause(self):
        pass

    def resume(self):
        pass


events = []
backend = PortedBackend({})
backend.bind_event_reporter(lambda event, **data: events.append((event.value, data)))

backend.load_track(URI)
backend.play()
backend.stop()                                  # _stop reports STOPPED

for name, data in events:
    print(f"{name} {data}")

try:
    V1ShapedBackend({})
    print("v1-shaped plugin instantiated: no error")
except TypeError as e:
    print(f"v1-shaped plugin raised {type(e).__name__}")
```

Output of a real run:

```text
track_start {'uri': 'https://example.com/track.mp3'}
stopped {'uri': 'https://example.com/track.mp3'}
v1-shaped plugin raised TypeError
```

`PortedBackend` is a backend without an observer: its verbs report. A backend with an observer keeps the same methods, but moves each `report()` call into the observer (step 6).

The last line shows the v1 failure. A plugin that implements `stop()` instead of `_stop()` raises `TypeError` at instantiation. `_stop` is abstract.

## Steps

1. Pin `ovos-plugin-manager>=3.1.0a1` in the `pyproject.toml` of the plugin. This is the floor of `ovos-media`.
2. Rename the capability flags: `supports_seek` becomes `can_seek`, and `supports_pause` becomes `can_pause`. A remote backend sets `is_remote = True` or subclasses a `Remote*` class. The v2 default for `can_seek` is `False`, so set it explicitly when the player can seek.
3. Make `load_track(uri, metadata=None)` return `True` or `False`. Delete its `ovos.common_play.media.state` emission. The daemon emits `LOADED_MEDIA` on `True`. It emits `INVALID_MEDIA` on `False`, on `None` and on an exception. A return of `None` also logs the v1 warning.
4. Delete the `ocp_*` methods (`ocp_start`, `ocp_stop`, `ocp_pause`, `ocp_resume`, `ocp_error`) and every emission of an `ovos.common_play.*` state message. The daemon owns that wire. `self.bus` is for plugin-private traffic.
5. Implement `_stop() -> bool` instead of `stop()`. The template `stop()` records the stop request and calls `_stop()`.
6. Report physical events with `self.report(PlaybackEvent.<event>, **data)`. The daemon binds the reporter with `bind_event_reporter`. Where the report goes depends on the kind of backend:
   - **With an external observer** (an engine callback, a status listener or a poller). Report every event from the observer only, `TRACK_START` included. `play`, `pause`, `resume` and `_stop` make no `report()` call. A request to a remote player does not prove that the player did it.
   - **Without an observer.** Report `TRACK_START` from `play()`, or from `load_track` when the engine starts playback there. Report `STOPPED` from `_stop()`. Do not report `PAUSED` or `RESUMED`. It cannot report a natural end.
   - **A player process that signals only its exit.** Report `TRACK_START` from `play()`. Call `report_track_end` from the exit callback (step 7), and make no other end report. Pass no `error` for a stop that was requested: a stopped player can exit with a non-zero code, and an `error` makes the report `ERROR`, not `STOPPED`. `_stop` stops the process and returns only after the callback has reported, so a late report cannot end a new play of the same URI. When the host calls `stop()` from inside that report, `_stop` must not wait for its own thread. Some players exit with code 0 for a file that they cannot open (`ffplay` does). This rule reports such a file as `END_OF_MEDIA`.
7. Attach `uri=` to `END_OF_MEDIA`, `ERROR` and `STOPPED` reports. For these end reports, the daemon drops an event whose `uri` differs from the loaded URI. The template drops an `END_OF_MEDIA` or `ERROR` report without a `uri` from `ovos-plugin-manager>=3.1.1a1`. Attach the `uri` on every v2 version. Use `report_track_end(uri, error)` from an exit or status callback that cannot tell a stop from a natural end. It reports `ERROR` when `error` is set. It reports `STOPPED` when `stop()` requested the end of the current play. It reports `END_OF_MEDIA` otherwise. A subprocess backend reports a non-zero exit as `ERROR`, but not the exit of a stop that was requested.
8. Delete `seek_forward`, `seek_backward` and `set_track_start_callback`. The daemon answers `ovos.common_play.seek` and `ovos.common_play.set_track_position` itself. It calls `set_track_position(milliseconds)`. Set `can_seek = True` and implement `get_track_position`, `get_track_length` and `set_track_position` when the player can seek. Positions are milliseconds.
9. Keep the `opm.media.audio`, `opm.media.video` or `opm.media.web` entry point and the config block unchanged. See [Backends](backends.md).

## Reference

| v1 template | v2 template |
| :--- | :--- |
| `supports_seek`, `supports_pause` | `can_seek`, `can_pause`, `is_remote` |
| `load_track` returns nothing and emits `LOADED_MEDIA` | `load_track(...) -> bool`. The daemon emits `LOADED_MEDIA` and `INVALID_MEDIA` |
| `ocp_start`, `ocp_stop`, `ocp_pause`, `ocp_resume`, `ocp_error` emit state messages | Deleted. The daemon owns all `ovos.common_play.*` state emission |
| `stop()` is abstract | `stop()` is a template method. The plugin implements `_stop() -> bool` |
| The plugin emits `player.state`, `media.state` and `track.state` | `self.report(PlaybackEvent.<event>, **data)`. The daemon emits the wire messages |
| The plugin emits the natural end and the error | `report(END_OF_MEDIA, uri=...)`, `report(ERROR, error=..., uri=...)`, or `report_track_end(uri, error)` |
| `set_track_start_callback` | Removed. Report `TRACK_START` |
| `seek_forward`, `seek_backward` | Removed. The daemon seeks through `set_track_position(ms)` |
| `playback_time` property | Not in the v2 template. The daemon still accepts `ovos.common_play.playback_time` and stores `length` and `position` in milliseconds. Use `get_track_position` and `get_track_length` for the v2 API |
| Abstract `lower_volume`, `restore_volume`, `get_track_length`, `get_track_position`, `set_track_position` | Concrete defaults (no-op or `None`). Override what the player supports |
| `track.state` with `QUEUED_*` from `load_track` | The daemon emits no `QUEUED_*` state |

## What does not change

- The `ovos.common_play.*` state topics and payload shapes stay the same. Reports tied to a play request carry its session in `message.context`. A v2 plugin reports events to the daemon. It does not emit the state messages or set their session.
- The entry-point groups and the `media.*_players` config blocks stay the same. See [Backends](backends.md) and [Configuration](configuration.md).
- The daemon still accepts `ovos.common_play.playback_time`. See [Bus API](bus-api.md).

## Removed topics

The daemon does not emit `ovos.<namespace>.playing_track` and `ovos.<namespace>.queue_end`. A consumer of those topics uses the `ovos.common_play.*` state topics. See [Bus API](bus-api.md).

## Limits

- `PAUSED` and `RESUMED` are observation-only. A plugin without an external observer never reports them, and cannot report `END_OF_MEDIA`.
- The daemon cannot check the staleness of an event without `uri`. [Backend events](backend-events.md) lists the exact filter rules.

---
[← Migration guide](migration-guide.md) · [Home](index.md) · [FAQ →](faq.md)
