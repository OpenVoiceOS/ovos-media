# Getting started
<!-- agent-hint
covers: how to install ovos-media, enable it, start it and make a first playback on the bus
source: ovos_media/__main__.py, ovos_media/service.py, ovos_media/bus/api.py, ovos_media/player/__init__.py:handle_play_request, pyproject.toml
generated: no
verify: grep -q 'ovos.common_play.play' ovos_media/bus/api.py && grep -q 'ovos-media = "ovos_media.__main__:main"' pyproject.toml && grep -q '"announce_end"' ovos_media/player/__init__.py && python3 -c "import json,re; [json.loads(b) for b in re.findall(r'\x60\x60\x60json\n(.*?)\x60\x60\x60', open('docs/getting-started.md').read(), re.S)]"
see: configuration.md
-->

This page installs the daemon, enables it, starts it, and sends a first play request on the MessageBus.

## Example

With the daemon running and one backend installed, this request plays one file:

```python
from ovos_bus_client import MessageBusClient, Message

bus = MessageBusClient()
bus.run_in_thread()

track = {
    "uri": "https://example.com/song.mp3",
    "title": "Some Jazz",
    "media_type": 2,   # MediaType.MUSIC
    "playback": 2,     # PlaybackType.AUDIO
}
bus.emit(Message("ovos.common_play.play", {"media": track, "playlist": [track]}))
```

The daemon then emits `ovos.common_play.media.state` (`LOADED_MEDIA`), `ovos.common_play.track.state` (`PLAYING_AUDIO`) and `ovos.common_play.player.state` (`PLAYING`). [Backend events](backend-events.md) lists the full sequence.

## Steps

### 1. Install

Install with `--prerelease=allow`. The daemon needs v2 backend plugins:

```bash
uv pip install --prerelease=allow ovos-media
uv pip install --prerelease=allow ovos-media-plugin-vlc
```

Install at least one audio backend. Other backends that install with this daemon are [`ovos-media-plugin-cli`](https://github.com/OpenVoiceOS/ovos-media-plugin-cli), [`ovos-media-plugin-mpv`](https://github.com/OpenVoiceOS/ovos-media-plugin-mpv), [`ovos-media-plugin-spotify`](https://github.com/OpenVoiceOS/ovos-media-plugin-spotify) and [`ovos-media-plugin-chromecast`](https://github.com/OpenVoiceOS/ovos-media-plugin-chromecast). The daemon requires the MediaBackend v2 contract, which ships in `ovos-plugin-manager>=3.1.0a1` (`pyproject.toml`). A v1 plugin fails to load with a logged error that names the upgrade.

[`ovos-media-plugin-vlc`](https://github.com/OpenVoiceOS/ovos-media-plugin-vlc) wraps `python-vlc`, which needs the native `libvlc` library. A missing `libvlc` raises no install error. At start-up the daemon logs `Failed to load ovos-media-audio-plugin-vlc` with a traceback, and no audio backend is available. Install the system package as well, for example `apt install vlc`, or `libvlc5` on distros that split the runtime from the dev headers.

For development, install the clone in editable mode:

```bash
git clone https://github.com/OpenVoiceOS/ovos-media
uv pip install --prerelease=allow -e ovos-media
```

The `extras` install adds the stream-extractor plugins for YouTube, M3U, RSS, local files and news feeds:

```bash
uv pip install --prerelease=allow "ovos-media[extras]"
```

### 2. Enable

Turn off the legacy audio service so that only one service plays media. Put this in `~/.config/mycroft/mycroft.conf`:

```json
{
  "enable_old_audioservice": false
}
```

Keep [`ovos-audio`](https://github.com/OpenVoiceOS/ovos-audio) running for TTS. The [migration guide](migration-guide.md) explains the full move.

The pip package name and the `module` name in config differ. The package `ovos-media-plugin-vlc` registers the entry points `ovos-media-audio-plugin-vlc` and `ovos-media-video-plugin-vlc`. A `module` value in `media.audio_players` must match the entry-point name. Every installed backend also loads with no entry in config, so a `module` entry is optional. See [Configuration](configuration.md#declaring-backends).

### 3. Start the daemon

Start a MessageBus first (`ovos-messagebus`). The daemon connects to it at start-up.

```bash
ovos-media
```

The console script runs `ovos_media.__main__:main`. It accepts `--help` and `--version`, connects to the MessageBus, builds `MediaService` and marks the process ready through `ProcessStatus`. It sets the log level to `DEBUG`.

To embed the daemon in another process:

```python
from ovos_utils import wait_for_exit_signal
from ovos_media.service import MediaService

svc = MediaService()   # connects to the bus, builds OCPMediaPlayer and the voice skill
svc.daemon = True
svc.start()            # run() marks ProcessStatus READY
wait_for_exit_signal()
svc.shutdown()
```

`MediaService(validate_source=False)` makes an embedded daemon act on every session. See [Sessions](sessions.md).

### 4. Play something

With a full OVOS install, say "play some jazz". The [OCP pipeline](https://github.com/OpenVoiceOS/ovos-ocp-pipeline-plugin) in [`ovos-core`](https://github.com/OpenVoiceOS/ovos-core) classifies the request, queries the installed [media providers](media-providers.md) and sends the winner to `ovos-media`.

Without `ovos-core`, send the request yourself, as in the example above. The handler reads these fields from `message.data`:

| Field | Required | Meaning |
| :--- | :--- | :--- |
| `media` | yes | The track dict. The daemon ignores a request with no valid `media` and speaks the `invalid_request` dialog. |
| `playlist` | no | A list of track dicts. It replaces the queue. Without it, the queue holds only `media`. |
| `disambiguation` | no | The candidate list that the choice came from. It defaults to `playlist`. |
| `repeat` | no | When true, the loop state becomes `LoopState.REPEAT`. |
| `announce_end` | no | When `false`, the daemon does not speak `queue_finished` at the end of this queue. The default is `true`. Each play request sets the value again. |

`media_type` and `playback` are the integer values of `ovos_utils.ocp.MediaType` and `PlaybackType`. `MediaType.AUDIO` is 1, `MUSIC` is 2, `VIDEO` is 3 and `PODCAST` is 6. `PlaybackType.VIDEO` is 1, `AUDIO` is 2 and `WEBVIEW` is 5. A `uri` must be a non-empty string. At playback the daemon accepts a stream that starts with `http`, `file` or `/`, or with a scheme that a loaded backend claims through `supported_uris()`.

A play request always replaces the queue. A later `ovos.common_play.playlist.set` replaces it again. To play one track inside a larger queue, send the whole list in `playlist`.

### 5. Check that the daemon is alive

```python
bus.emit(Message("ovos.common_play.ping"))   # reply: ovos.common_play.pong
```

### 6. Read the status

A reply to `<topic>` uses the topic `<topic>.response`. To read the full status, send `ovos.common_play.status`:

```python
reply = bus.wait_for_response(Message("ovos.common_play.status"),
                              reply_type="ovos.common_play.status.response",
                              timeout=5)
print(sorted(reply.data))
```

```text
['artist', 'image', 'loop_state', 'media_state', 'media_type', 'next_track', 'next_track_hint', 'playback_type', 'player_state', 'playlist_position', 'playlist_size', 'shuffle', 'title']
```

The key list comes from `PlayerSnapshot.as_status_dict` (`ovos_media/player/dispatcher.py`). Other queries follow the same pattern: `ovos.common_play.track_info`, `.get_track_length`, `.get_track_position` and `.list_backends`. [Bus API](bus-api.md) lists them all.

## Isolated test setup

`ovos-config` finds `mycroft.conf` through the XDG base directories. A throwaway `XDG_CONFIG_HOME` runs the daemon against an isolated config:

```bash
export XDG_CONFIG_HOME=~/tmp/ovos-media-test/config
mkdir -p "$XDG_CONFIG_HOME/mycroft"
echo '{"enable_old_audioservice": false}' > "$XDG_CONFIG_HOME/mycroft/mycroft.conf"
ovos-media
```

The liked-songs file (`OCP_liked_songs.json`) and the play-history file (`OCP_play_history.json`) live under the XDG cache directory (`json_database.JsonStorageXDG`, which reads `XDG_CACHE_HOME`). Set `XDG_CACHE_HOME` too for a full isolation.

## Reference

### Runtime dependencies

The dependency list is in [`pyproject.toml`](../pyproject.toml). The daemon needs `ovos-plugin-manager>=3.1.0a1` for the MediaBackend v2 contract and `dbus_next` for MPRIS.

The optional `ner` extra adds `ahocorasick_ner`. It is not a speed-up. Without it, the local keyword matcher is off, and a search by name in the liked songs or the play history ("play my liked songs") finds nothing. The OCP pipeline still learns the keywords over the bus (`ovos_media/catalog/keywords.py`).

### Python version

`requires-python = ">=3.10"` in `pyproject.toml`.

---
[← The media system](ecosystem.md) · [Home](index.md) · [Configuration →](configuration.md)
