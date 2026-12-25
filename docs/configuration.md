# Configuration reference
<!-- agent-hint
covers: every media config key that ovos-media reads, with its default and the code that reads it
source: ovos_media/player/__init__.py:_cfg, ovos_media/media_backends/base.py:load_services, ovos_media/mpris/manager.py, ovos_media/mpris/loop.py, ovos_media/service.py
generated: no
verify: python3 docs/check_examples.py
see: backends.md
-->

This page lists every key that the daemon reads from the `media` block of the OVOS configuration, with its default value.

## Example

```json
{
  "enable_old_audioservice": false,
  "media": {
    "preferred_audio_services": ["ovos-media-audio-plugin-vlc", "ovos-media-audio-plugin-mpv"],
    "preferred_video_services": ["ovos-media-video-plugin-vlc"],
    "autoplay": true,
    "enable_mpris": true,
    "manage_external_players": false
  }
}
```

## Where the daemon reads config

`ovos-config` merges `/etc/mycroft/mycroft.conf` and the user file `~/.config/mycroft/mycroft.conf`, with the user file winning. Put the `media` block in the user file. The environment variables `OVOS_CONFIG_BASE_FOLDER` and `OVOS_CONFIG_FILENAME` change the folder name and the file name.

`OCPMediaPlayer.__init__` reads the `media` block once into `self.ocp_config`. Some keys are read again on every use (`OCPMediaPlayer._cfg`), so a change to the file takes effect without a restart. Other keys are read once at start-up. The tables name the kind of each key.

Two other top-level keys matter:

| Key | Default | Effect |
| :--- | :--- | :--- |
| `enable_old_audioservice` | `true` | Read by [`ovos-audio`](https://github.com/OpenVoiceOS/ovos-audio) (`ovos_audio/service.py`). Set `false` so that the legacy audio service does not play media. |
| `disable_ocp` | `false` | Read by `ovos-audio`. Disables only the OCP plugin inside the legacy service, when that service stays on. |

## Backend selection

When a track starts, the daemon reads the preferred list in order and picks the backend of the first entry that matches the `name` or an alias of a loaded backend (`OCPMediaPlayer._resolve_preferred_service`). The check runs again on each play, so these keys are live.

| Key | Type | Default | Effect |
| :--- | :--- | :--- | :--- |
| `preferred_audio_services` | list of strings | none | Ordered backend names for audio. A name is the key of an `audio_players` entry or one of its `aliases`. For an entry with no `aliases` of its own, and for a plugin with no entry, the entry-point name and the short name after `-plugin-` also match (`mpv` for `ovos-media-audio-plugin-mpv`). The match is case-sensitive. When two plugins have the same short name, the first loaded plugin wins. A name that matches no loaded backend gives one warning at start. With no value, the list is every loaded audio backend in load order. |
| `preferred_video_services` | list of strings | none | The same for video. |
| `preferred_web_services` | list of strings | none | The same for web views. |

The player takes the backend of the first name in the list that matches a loaded backend, and only that one. When it does not support the URI scheme, the daemon falls back to the backend that plays the track, then to the first loaded backend that supports the scheme (`BaseMediaService._select_service`). Later names in the list are not tried.

## Declaring backends

Every installed backend plugin loads on its own. A `*_players` entry customises, orders or disables a plugin. The start-up code reads these keys once.

| Key | Type | Default | Effect |
| :--- | :--- | :--- | :--- |
| `autoload_backends` | bool | `true` | Load every installed plugin that no entry names. With `false`, only the declared entries load. |
| `audio_players` | dict | `{}` | Entries for `opm.media.audio` plugins, keyed by a local name. |
| `video_players` | dict | `{}` | Entries for `opm.media.video` plugins. |
| `web_players` | dict | `{}` | Entries for `opm.media.web` plugins. |

An entry has these keys:

| Entry key | Default | Effect |
| :--- | :--- | :--- |
| `module` | none (required) | The entry-point name of the plugin. An entry without it is ignored with an error. |
| `aliases` | the local name, the module name when they differ, and the short name after `-plugin-` in the module name | Spoken names that select this backend. |
| `active` | `true` | `false` skips the plugin, and autoload skips it as well. |
| any other key | none | Reaches the plugin in its `config`. The plugin receives the whole entry, including `module`, `aliases` and `active`. |

Entries load first, in config order. Plugins that no entry names load afterwards in sorted order, under their entry-point name and with an empty config. A backend that drives remote hardware (a subclass of `RemoteAudioPlayerBackend`, `RemoteVideoPlayerBackend` or `RemoteWebPlayerBackend`, or a plugin with `is_remote = True`) never autoloads. It needs an explicit entry.

```json
{
  "media": {
    "audio_players": {
      "vlc": {"module": "ovos-media-audio-plugin-vlc", "aliases": ["VLC"], "active": true},
      "cli": {"module": "ovos-media-audio-plugin-cli", "aliases": ["Command Line"]}
    },
    "video_players": {
      "vlc": {"module": "ovos-media-video-plugin-vlc", "aliases": ["VLC"]}
    }
  }
}
```

The `module` value is the entry-point name of the plugin, which differs from its pip package name. [Backends](backends.md#plugin-names) lists both.

## Playback behaviour

| Key | Type | Default | Kind | Effect |
| :--- | :--- | :--- | :--- | :--- |
| `autoplay` | bool | `true` | live | Advance to the next track when a track ends, and after a backend reports `INVALID_MEDIA`. With `false`, the player stops at the end of a track. A stream that fails validation before any backend runs moves on after 3 seconds even with `false` ([#263](https://github.com/OpenVoiceOS/ovos-media/issues/263)). |
| `merge_search` | bool | `true` | start-up | Append the search results of the last request to the user queue (without duplicate URIs) when the player looks for the next track. See [Queue](queue.md#the-merged-queue). |
| `playback_mode` | string or enum | unset | start-up | `FORCE_AUDIO` (or `PlaybackMode.FORCE_AUDIO`) plays video and web tracks on an audio backend. It does not change a track that a skill renders or an entry with no `playback`. No other value changes routing. An unknown string logs a warning. |
| `validate_source` | bool | `true` | live | Act only on the `default` session. See [Sessions](sessions.md). |

## Play history

The daemon records a play in `PlayHistoryStore` (`ovos_media/catalog/history.py`) after the stream of the track validated and before the backend starts to play. A stream that fails validation never enters the history. A track that validates but then fails to load or play is recorded ([#262](https://github.com/OpenVoiceOS/ovos-media/issues/262)). The store keeps the extracted stream address, not the requested URI ([#322](https://github.com/OpenVoiceOS/ovos-media/issues/322)). The store backs the two history collections. When the store holds `max_entries` URIs, it evicts the least-played, oldest entries first. It spares the most recent plays.

| Key | Type | Default | Effect |
| :--- | :--- | :--- | :--- |
| `history.enabled` | bool | `true` | Keep the store. With `false`, no file is created and no keywords register. |
| `history.max_entries` | int | `500` | The most distinct URIs that the store keeps. |

## MPRIS

| Key | Type | Default | Effect |
| :--- | :--- | :--- | :--- |
| `enable_mpris` | bool | `true` | Export the player on D-Bus as `org.mpris.MediaPlayer2.OCP`. Only an explicit `false` turns it off. A machine with no session bus logs one warning and keeps running. |
| `manage_external_players` | bool | `false` | Watch other MPRIS players and mirror the active one into the current track. It has no effect when `enable_mpris` is `false`. |
| `ignored_players` | list of strings | `["org.mpris.MediaPlayer2.OCP", "org.mpris.MediaPlayer2.plasma-browser-integration"]` | D-Bus names that the scan skips. A value replaces the default list. |
| `mpris_poll_interval` | number (seconds) | `1` | Pause between scan steps. |
| `dbus_type` | string | `"session"` | `"session"` or `"system"`. |

[MPRIS](mpris.md) explains the two roles and the polling loop.

## Providers

The `media_providers` key is not read by `ovos-media`. The OCP pipeline plugin ([`ovos-ocp-pipeline-plugin`](https://github.com/OpenVoiceOS/ovos-ocp-pipeline-plugin)) loads providers in its own process. [`ovos-plugin-manager`](https://github.com/OpenVoiceOS/ovos-plugin-manager) (`load_media_providers`) reads the mapping `media_providers.<entry-point name>` and skips a provider whose block sets `"enabled": false`. Any other key goes to the provider as its `config`. When the config block of the pipeline plugin has its own `media_providers` mapping, the loader gets that mapping instead of the top-level one. `media_providers.enabled: false` in the same place turns off every in-process provider (`ocp_pipeline/opm.py`, `_load_media_providers`).

```json
{
  "media_providers": {
    "bandcamp": {"max_pages": 2},
    "soundcloud": {"enabled": false}
  }
}
```

[Media providers](media-providers.md#configuration) has the details.

## Full example

```json
{
  "enable_old_audioservice": false,
  "media": {
    "preferred_audio_services": ["ovos-media-audio-plugin-vlc", "ovos-media-audio-plugin-mpv"],
    "preferred_video_services": ["ovos-media-video-plugin-vlc"],
    "autoplay": true,
    "merge_search": true,
    "validate_source": true,
    "history": {"enabled": true, "max_entries": 500},
    "enable_mpris": true,
    "manage_external_players": true,
    "mpris_poll_interval": 2,
    "dbus_type": "session",
    "ignored_players": [
      "org.mpris.MediaPlayer2.OCP",
      "org.mpris.MediaPlayer2.plasma-browser-integration",
      "org.mpris.MediaPlayer2.kdeconnect"
    ]
  }
}
```

This file prefers VLC for audio and video, watches external MPRIS players with a pause of two seconds between scan steps, and keeps the default history.

---
[← Voice commands](voice-commands.md) · [Home](index.md) · [Backends →](backends.md)
