# Playback backends
<!-- agent-hint
covers: how the daemon loads, selects and routes to backend plugins, and how to write a MediaBackend v2 plugin
source: ovos_media/media_backends/base.py, ovos_media/player/roster.py, ovos_media/player/adapters.py, ovos-plugin-manager ovos_plugin_manager/templates/media.py
generated: no
verify: grep -nE 'def load_services|def _select_service|def select|ovos-plugin-manager>=' ovos_media/media_backends/base.py ovos_media/player/roster.py pyproject.toml
see: backend-events.md
-->

A backend is a plugin that plays one track at a time. This page shows how the daemon loads backends, picks one for a track, and how to write your own. Backends differ from [media providers](media-providers.md), which find what to play.

## Example

A minimal audio backend. The class implements the abstract members of the MediaBackend v2 template:

```python
from ovos_plugin_manager.templates.media import AudioPlayerBackend, PlaybackEvent


class MyAudioBackend(AudioPlayerBackend):
    can_seek = False

    def supported_uris(self):
        return ["http", "https", "file"]

    def load_track(self, uri, metadata=None) -> bool:
        self._uri = uri
        return True              # the daemon emits LOADED_MEDIA on True

    def play(self):
        ...                      # start the player, then:
        self.report(PlaybackEvent.TRACK_START)

    def _stop(self) -> bool:
        return True              # True when something stopped

    def pause(self):
        ...

    def resume(self):
        ...
```

Register it in `pyproject.toml`:

```toml
[project.entry-points."opm.media.audio"]
my-audio-backend = "my_package:MyAudioBackend"
```

Use the group `opm.media.video` for video and `opm.media.web` for web views. The daemon builds the plugin as `MyAudioBackend(plug_cfg, bus)`. `plug_cfg` is the entry from `media.audio_players`, or an empty dict for an autoloaded plugin.

## Steps

1. Subclass `AudioPlayerBackend`, `VideoPlayerBackend` or `WebPlayerBackend` from `ovos_plugin_manager.templates.media`. A backend for remote hardware subclasses `RemoteAudioPlayerBackend`, `RemoteVideoPlayerBackend` or `RemoteWebPlayerBackend`.
2. Implement `supported_uris`, `load_track`, `play`, `_stop`, `pause` and `resume`. Do not implement `stop`: the template `stop()` records the stop and calls `_stop()`.
3. Report what the player observes with `self.report(...)`. [Backend events](backend-events.md) states the contract and the event sequences.
4. Set `can_seek = True` and implement `get_track_position`, `get_track_length` and `set_track_position` when the player can seek. Positions are milliseconds.
5. Register the class under the entry-point group.

`supported_uris()` returns the URI prefixes that the backend plays. The daemon compares `uri.split(":")[0]` with these values, so a plugin that plays `https://` URLs lists `"https"`. A plugin that raises or returns a non-list counts as supporting nothing.

## How the daemon loads backends

Three manager classes load backends. Each one subclasses `BaseMediaService` (`ovos_media/media_backends/base.py`).

| Type | Manager | Entry-point group | Config block | Preference key |
| :--- | :--- | :--- | :--- | :--- |
| Audio | `AudioService` | `opm.media.audio` | `media.audio_players` | `media.preferred_audio_services` |
| Video | `VideoService` | `opm.media.video` | `media.video_players` | `media.preferred_video_services` |
| Web | `WebService` | `opm.media.web` | `media.web_players` | `media.preferred_web_services` |

`BaseMediaService.load_services` runs once at start-up:

1. It calls the plugin loader (`find_ocp_audio_plugins`, `find_ocp_video_plugins` or `find_ocp_web_plugins` from [`ovos-plugin-manager`](https://github.com/OpenVoiceOS/ovos-plugin-manager)) for a dict of entry-point names and classes.
2. It walks the `*_players` entries in config order. An entry that names a missing plugin logs an error. An entry with `active: false` is skipped.
3. Unless `autoload_backends` is `false`, it loads every remaining plugin in sorted order with an empty config. A remote backend is never autoloaded.
4. A plugin that raises while it is built is logged and skipped. A `TypeError` logs that the plugin is probably a MediaBackend v1 plugin.
5. It sorts local backends before remote ones into `self.services`.
6. It calls `bind_event_reporter` on each backend, so the plugin can report events.
7. It sets the `_loaded` event.

With no loaded backend, a manager logs an error and emits `ovos.common_play.media.state` with `NO_MEDIA`. When all three managers are empty, the player speaks `no_playback_backend` once, at the first play attempt (`OCPMediaPlayer.play_media`).

### Plugin names

The pip package name and the entry-point name differ. The `module` key in config takes the entry-point name.

| Pip package | Entry-point names | Remote |
| :--- | :--- | :--- |
| [`ovos-media-plugin-vlc`](https://github.com/OpenVoiceOS/ovos-media-plugin-vlc) | `ovos-media-audio-plugin-vlc`, `ovos-media-video-plugin-vlc` | no |
| [`ovos-media-plugin-cli`](https://github.com/OpenVoiceOS/ovos-media-plugin-cli) | `ovos-media-audio-plugin-cli` | no |
| [`ovos-media-plugin-spotify`](https://github.com/OpenVoiceOS/ovos-media-plugin-spotify) | `ovos-media-audio-plugin-spotify` | yes |
| [`ovos-media-plugin-chromecast`](https://github.com/OpenVoiceOS/ovos-media-plugin-chromecast) | `ovos-media-audio-plugin-chromecast`, `ovos-media-video-plugin-chromecast` | yes |
| [`ovos-media-plugin-mpv`](https://github.com/OpenVoiceOS/ovos-media-plugin-mpv) | `ovos-media-audio-plugin-mpv`, `ovos-media-video-plugin-mpv` | no |
| `ovos-media-plugin-mplayer` | `ovos-media-audio-plugin-mplayer`, `ovos-media-video-plugin-mplayer` | no |
| `ovos-media-plugin-ffplay` | `ovos-media-audio-plugin-ffplay` | no |

The names come from the `pyproject.toml` of each plugin. `ovos-media-plugin-mass` also installs with this daemon; its `pyproject.toml` lists its entry-point names. `ovos-media-plugin-simple` does not install with this daemon: it needs `ovos-plugin-manager<3`. The only release of `ovos-media-plugin-qt5` is older than the MediaBackend v2 contract. A remote plugin needs an explicit `*_players` entry.

### Dual-target plugins

A plugin can also serve the legacy [`ovos-audio`](https://github.com/OpenVoiceOS/ovos-audio) AudioService. It then declares a second entry point in the group `mycroft.plugin.audioservice` next to the `opm.media.audio` entry. `ovos-media` needs only the `opm.media.*` group.

## How the daemon picks a backend

`OCPMediaPlayer.play` asks `PlayerRoster.select` (`ovos_media/player/roster.py`) for the player that owns the playback type of the track.

| `PlaybackType` | Player | Action |
| :--- | :--- | :--- |
| `AUDIO` | audio manager | `AudioService.play(uri, preferred)` |
| `VIDEO` | video manager | `VideoService.play(uri, preferred)` |
| `WEBVIEW` | web manager | `WebService.play(uri, preferred)` |
| `SKILL` | skill adapter | Emits `ovos.common_play.<skill_id>.play` and `ovos.common_play.track.state` with `PLAYING_SKILL` |

A video or web track that no loaded backend claims plays on an audio backend, so a headless install still plays the sound. An `MPRIS` track never starts a backend. The player only reflects it through `set_external_now_playing` (see [MPRIS](mpris.md)).

Before the manager runs, `OCPMediaPlayer.validate_stream` resolves a deferred URI (`{sei}//{uri}`) through the stream extractors. It skips this step for `SKILL`, `MPRIS` and `UNDEFINED`. It then refuses a stream that does not start with `http`, `file` or `/`, unless a loaded backend claims the scheme. A refused stream plays the error sound and moves on to the next track after 3 seconds, even when `autoplay` is `false`. With `playback_mode` set to `FORCE_AUDIO`, the player sets the playback type to `AUDIO` after extraction.

`BaseMediaService._select_service` picks the backend for a URI in this order:

1. The preferred backend, when it supports the scheme.
2. The backend that plays the track, when it supports the scheme.
3. The first backend in `self.services` that supports the scheme.

With no match, the manager emits `INVALID_MEDIA`. It does not stop a track that another request left playing ([#359](https://github.com/OpenVoiceOS/ovos-media/issues/359)). The preferred backend comes from `OCPMediaPlayer._resolve_preferred_service`: it reads the preferred list in order and returns the backend of the first entry that matches the `name` or an alias of a loaded backend. A backend with no `aliases` in config answers to its local name, its entry-point name, and the short name after `-plugin-` (`mpv` for `ovos-media-audio-plugin-mpv`). When two backends of one service have the same short name, the first loaded backend wins. Each name of the preferred list that matches no loaded backend gives one warning when the backends load.

## BaseMediaService reference

| Method | Behaviour |
| :--- | :--- |
| `available_backends()` | Returns `{name: {"supported_uris": [...], "remote": bool}}`. |
| `claimed_schemes()` | The union of all `supported_uris()` values. |
| `can_play(uri, preferred_service)` | True when some backend would claim the URI. It loads nothing. |
| `play(uri, preferred_service)` | Cancels a deferred stop, selects a backend, loads and starts the track. |
| `pause()` | Calls `current.pause()`. It emits nothing. |
| `resume()` | Calls `current.resume()` and emits `ovos.common_play.track.state` with the `PLAYING_*` value of the namespace. |
| `stop(message=None)` | Calls `on_stop`, then stops the backend. A stop within one second of the start of the track runs when that second ends. `message` is the bus message that asked for the stop. The manager does not pass it to the backend. |
| `lower_volume()`, `restore_volume()` | Call the backend once per duck cycle. |
| `get_track_position()`, `get_track_length()` | Milliseconds from the backend, or `None` when no backend is active. |
| `set_track_position(ms)` | Calls the backend. It does nothing with no active backend. |
| `wait_for_load(timeout=180)` | Blocks until the load step ends. Returns `True` on success. |

When the `_stop()` of the backend returns `True`, the manager emits `ovos.common_play.media.state` with `END_OF_MEDIA` and `mycroft.stop.handled` with `{"by": "OCP"}`. The second one is a reply to `message`. With no `message`, it has no `destination`.

## Limits

- A backend that returns `None` from `load_track` counts as a failed load: the daemon logs that the plugin is probably a v1 plugin.
- `ovos.common_play.list_backends` reports only the audio backends ([#368](https://github.com/OpenVoiceOS/ovos-media/issues/368)).
- A spoken stop can leave the volume of a backend low, and the next track plays at that volume ([#381](https://github.com/OpenVoiceOS/ovos-media/issues/381)).
- `PlaybackEvent.PAUSED` and `RESUMED` are optional observations. The daemon never waits for them after a `pause()` call.

---
[← Configuration](configuration.md) · [Home](index.md) · [Backend events →](backend-events.md)
