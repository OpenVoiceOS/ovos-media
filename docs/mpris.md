# MPRIS
<!-- agent-hint
covers: how ovos-media exports itself over MPRIS, reflects and manages external players, and the config keys that control it
source: ovos_media/mpris/__init__.py, ovos_media/mpris/exporter.py, ovos_media/mpris/manager.py, ovos_media/mpris/loop.py, ovos_media/player/__init__.py:set_external_now_playing
generated: no
verify: python3 docs/check_examples.py
see: migration-guide.md
-->

MPRIS is the freedesktop D-Bus standard that lets desktop tools find and control media players. KDE Connect, the Plasma media widget, GNOME Shell and `playerctl` all speak it. This page covers what `ovos-media` does with it and how to configure it.

## Example

With the daemon running on a desktop session, control it from a shell:

```bash
playerctl --player=OCP status
playerctl --player=OCP metadata title
playerctl --player=OCP next
playerctl --player=OCP position 30
```

`--player=OCP` selects the bus name `org.mpris.MediaPlayer2.OCP`.

## The three parts

1. **OCP as an MPRIS server (Role A, outbound).** The player exports itself on the D-Bus session bus. It runs unless `enable_mpris` is `false`.
2. **External player as current-track (inbound reflection).** The title, artist, album, art and state of another MPRIS player appear as the OCP current-track entry. OCP drives no backend for it. Voice queries and bus clients then show what really plays.
3. **OCP managing external players (Role B, opt-in).** With `manage_external_players: true`, and `enable_mpris` not `false`, OCP scans the session bus, mirrors the active external player, and sends its transport commands to that player.

## Architecture

`OcpMprisExporter` (`ovos_media/mpris/__init__.py`) is what the player holds. It joins three units:

- `DbusLoop` (`loop.py`) owns the thread, the `asyncio` loop and the D-Bus connection. Work crosses onto that thread with `DbusLoop.call_async`. Player changes cross back through the dispatcher, so the player keeps one writer.
- `MprisExporter` (`exporter.py`) is Role A. It exports three interfaces at `/org/mpris/MediaPlayer2` and requests the name `org.mpris.MediaPlayer2.OCP`: `org.mpris.MediaPlayer2` (identity, MIME types, URI schemes), `org.mpris.MediaPlayer2.Player` (state, metadata, transport) and `org.mpris.MediaPlayer2.Playlists`. The `Playlists` interface is a stub that lists no playlists, so shells that probe for it find it. `HasTrackList` is `false`.
- `ExternalPlayerManager` (`manager.py`) is Role B. It does nothing unless `manage_external_players` is `true`.

A machine with no session bus logs one warning and keeps running. A lost connection logs a warning, and desktop control stays off until a restart.

### Reading state from the D-Bus thread

Property getters run on the D-Bus thread. They answer from the `PlayerSnapshot` that the dispatcher publishes after each command, not from live player attributes. Some reads are live: `Position` holds the last value of `ovos.common_play.playback_time` (0 for an audio or video track without one), `Metadata` and the track id come from the live entry of the track, `CanGoNext`, `CanGoPrevious` and `CanSeek` ask the player, and `Volume` asks the bus. `set_player_state` republishes the snapshot before it emits `PropertiesChanged`, so a controller that reads a property after the signal sees the new state.

## Role A: OCP as an MPRIS player

| MPRIS property | Value |
| :--- | :--- |
| `PlaybackStatus` | `PLAYING` gives `"Playing"`, `PAUSED` gives `"Paused"`, anything else `"Stopped"`. |
| `Metadata` | `now_playing.mpris_metadata` plus `mpris:trackid`. With nothing loaded, it holds an empty `xesam:url` and the `NoTrack` id. A malformed value gives an empty dict. |
| `Position` | `now_playing.position` in milliseconds, times 1000 on the wire, clamped to int64. A missing or malformed value gives 0. |
| `Volume` | Read with `mycroft.volume.get` (timeout 0.5 seconds, fallback 1.0). Writes send `mycroft.volume.set` with `{"percent": value}`. |
| `Shuffle` | The shuffle flag. Writable. |
| `LoopStatus` | `"None"`, `"Track"` or `"Playlist"`. Writable. |
| `Rate` | 1.0. Read-only. |
| `CanSeek` | True when a player in the roster takes the seek verb for the playback type. False while idle. |
| `CanPlay` | True when the player is paused. |
| `CanPause` | True when playing and a player takes the pause verb, or an external MPRIS player plays. |
| `CanGoNext`, `CanGoPrevious` | `OCPMediaPlayer.can_next` and `can_prev`. |
| `CanControl` | Always true. |
| `Identity`, `DesktopEntry` | `"OCP"`. |

`LoopStatus` maps to `LoopState` like this:

| MPRIS | `LoopState` |
| :--- | :--- |
| `"Track"` | `REPEAT_TRACK` |
| `"Playlist"` | `REPEAT` |
| `"None"` | `NONE` |

### Seeking

The Player interface has `Seek(x offset_us)` and `SetPosition(o track_id, x position_us)`. It emits `Seeked(x position_us)` after a seek. The wire uses microseconds and the player uses milliseconds, so both calls convert. A relative seek before the start lands at 0.

`SetPosition` compares `track_id` with the current track and ignores a mismatch, as the specification requires. The id is `mpris:trackid` in `Metadata`. It derives from the URI, so it stays stable while a track plays and differs for the next track. With nothing loaded it is `/org/mpris/MediaPlayer2/TrackList/NoTrack`. A seek or `SetPosition` while idle is ignored.

## Inbound reflection

`OCPMediaPlayer.set_external_now_playing(data)` mirrors an external player into the current track. It is reachable two ways:

- Over the bus: the `ovos.common_play.mpris.now_playing` message (`handle_mpris_now_playing`). An out-of-process watcher can emit this message. No published package provides one.
- In process: with `manage_external_players` on, `ExternalPlayerManager` mirrors the active external player itself, through the same takeover and the same state setters.

The method reads these keys:

| Key | Meaning |
| :--- | :--- |
| `external_player` or `skill_id` | The MPRIS bus name. Required. |
| `title`, `artist`, `album`, `image`, `length` | Metadata. `length` is in milliseconds. |
| `state` | `"Playing"` (default), `"Paused"` or `"Stopped"`. |
| `skill_icon` | Optional icon. |

The reflection sets `playback_type` to `MPRIS` and the track state to `PLAYING_MPRIS`. When a different external player starts, it first calls `OCPMediaPlayer.handle_MPRIS_takeover()`. That stops the audio, video and web backends and the active skill, so the two do not overlap.

## Role B: external player management

With `manage_external_players: true`, `ExternalPlayerManager` scans the session bus.

- **Discovery.** `scan_players` calls `org.freedesktop.DBus.ListNames` and keeps names that contain `org.mpris.MediaPlayer2`. It skips known players, KDE Connect proxies (`org.mpris.MediaPlayer2.kdeconnect.*`) and the names in `ignored_players`. Each discovered player gets an introspection and a property-change handler.
- **Main player.** The first external player that reports `"Playing"` becomes the main player. When another one starts, the manager stops the others.
- **Takeover.** A `Playing` external state calls `handle_MPRIS_takeover()` and sets `playback_type` to `MPRIS`. The manager mirrors title, artist, album and art into the current track. Spotify, Firefox, Chromium, VLC, MPV and Audacious get their own icon. Other players get the generic MPRIS icon.
- **Roster.** Each external player joins the player roster as an `MprisPlayerAdapter`. `handle_MPRIS_takeover` skips these adapters, because stopping the player that triggered the takeover would end its playback.
- **Control.** For an `MPRIS` track while `manage_external_players` is on, `next`, `previous` and `resume` go to the main external player. `pause` goes to every external player that is playing.
- **Polling.** One cycle scans for players, waits `mpris_poll_interval` seconds, queries each known player (some browsers send no event on autoplay), and waits again.
- **Lost players.** The manager removes a player when its name is not on the session bus at a scan, or after three failed queries in a row. A removed player leaves the roster, stops being the main player, and its signals have no effect. The manager does not add a name again while that name stays on the bus after three failed queries. When the name leaves the bus, the manager forgets the failures, and a player that starts again with that name is queried again.

## Configuration

| Key | Type | Default | Effect |
| :--- | :--- | :--- | :--- |
| `enable_mpris` | bool | `true` | Role A, and the D-Bus connection that Role B needs. Only an explicit `false` turns it off. With `false`, `manage_external_players` has no effect. |
| `manage_external_players` | bool | `false` | Role B. |
| `mpris_poll_interval` | number | `1` | Seconds between scan steps. |
| `dbus_type` | string | `"session"` | `"session"` or `"system"`. |
| `ignored_players` | list | `["org.mpris.MediaPlayer2.OCP", "org.mpris.MediaPlayer2.plasma-browser-integration"]` | D-Bus names that the scan skips. |

[Configuration](configuration.md#mpris) holds the same keys in context.

## Behaviour notes

- `CanSeek` and `CanPause` follow the routing table in `ovos_media/player/roster.py`, not a fixed answer.
- Variable playback speed is not exposed.
- A signal of any external player changes the state of the track that OCP plays ([#349](https://github.com/OpenVoiceOS/ovos-media/issues/349)).
- An external player that the poll finds does not stop the track that OCP plays ([#344](https://github.com/OpenVoiceOS/ovos-media/issues/344)).
- An external player that quits stays the current track ([#352](https://github.com/OpenVoiceOS/ovos-media/issues/352)).
- A `Seek` counts from `Position`, not from the position that the backend reports. MediaBackend v2 plugins do not send `ovos.common_play.playback_time`, so on an audio or video track a `Seek` jumps to the offset from the start. The same occurs on a `can_seek` skill that reports no position ([#320](https://github.com/OpenVoiceOS/ovos-media/issues/320)).
- A player that exits and starts again between two scans keeps its name on the bus. After three failed queries, that name stays out until a scan does not find it.
- `ovos_media/mpris/loop.py` patches `dbus_next` at import time (`patch_dbus_next`) to ignore malformed introspection XML from some players.

---
[← Sessions](sessions.md) · [Home](index.md) · [Migration guide →](migration-guide.md)
