# Migration guide
<!-- agent-hint
covers: how to move media playback from the legacy audio service to ovos-media, with the config and topic mapping
source: ovos_media/bus/api.py, ovos_media/player/__init__.py, ovos-audio ovos_audio/service.py, ovos-ocp-audio-plugin ovos_plugin_common_play/ocp/player.py
generated: no
verify: grep -q 'ovos.audio.output.started' ovos_media/bus/api.py && grep -q '"enable_mpris", True' ovos_media/player/__init__.py && grep -q '"validate_source"' ovos_media/player/__init__.py && python3 -c "import json,re; [json.loads(b) for b in re.findall(r'\x60\x60\x60json\n(.*?)\x60\x60\x60', open('docs/migration-guide.md').read(), re.S)]"
see: faq.md
-->

This page moves media playback from the legacy audio service to the `ovos-media` daemon. The legacy service is the OCP plugin (PyPI package [`ovos-plugin-common-play`](https://github.com/OpenVoiceOS/ovos-ocp-audio-plugin), repository [`ovos-ocp-audio-plugin`](https://github.com/OpenVoiceOS/ovos-ocp-audio-plugin)) hosted inside [`ovos-audio`](https://github.com/OpenVoiceOS/ovos-audio). After the move, `ovos-media` plays audio, video and web media, and `ovos-audio` keeps TTS.

## What changes

| Concern | Legacy audio service | ovos-media |
| :--- | :--- | :--- |
| Process | Inside `ovos-audio` | A separate `ovos-media` daemon |
| Config location | `Audio.backends.OCP` | The top-level `media` block |
| Search and catalog | OCP search skills | [MediaProvider plugins](media-providers.md), loaded in the [OCP pipeline](https://github.com/OpenVoiceOS/ovos-ocp-pipeline-plugin) |
| Playback backends | Audio plugins | `opm.media.audio`, `.video` and `.web` plugins |
| Bus namespace | `ovos.common_play.*` and `mycroft.audio.service.*` | `ovos.common_play.*` only |
| MPRIS | `disable_mpris` turns it off | `enable_mpris` (default `true`) |

## Steps

### 1. Turn off the legacy audio service

```json
{
  "enable_old_audioservice": false
}
```

Put this in `~/.config/mycroft/mycroft.conf`. `ovos-audio` reads the key (`ovos_audio/service.py`) and keeps running for TTS. To keep the legacy service on and drop only its OCP plugin, set `"disable_ocp": true` instead.

### 2. Install ovos-media and a backend

```bash
uv pip install --prerelease=allow ovos-media ovos-media-plugin-vlc
```

### 3. Configure

```json
{
  "media": {
    "preferred_audio_services": ["ovos-media-audio-plugin-vlc"],
    "enable_mpris": true
  }
}
```

Installed backends load without an entry. A backend with no entry has its entry-point name. See [Configuration](configuration.md).

### 4. Install media providers

The OCP pipeline finds media through [MediaProvider plugins](media-providers.md):

```bash
uv pip install --prerelease=allow ovos-media-provider-youtube ovos-media-provider-bandcamp
```

### 5. Run and test

```bash
ovos-media
```

Say "play jazz", "next track", "pause", "resume" or "what song is this". With MPRIS on, check from a shell:

```bash
playerctl --player=OCP status
playerctl --player=OCP play-pause
```

## Configuration mapping

| Legacy (`Audio.backends.OCP`) | ovos-media (`media`) |
| :--- | :--- |
| `disable_mpris` | `enable_mpris` (inverted) |
| `manage_external_players` | `manage_external_players` |
| `preferred_audio_services` | `preferred_audio_services` (ordered list) |

Declare backends under `audio_players`, `video_players` and `web_players`, or let autoload find them.

## Bus topics

`ovos-media` uses the `ovos.common_play.*` namespace, like the legacy OCP plugin. It does not implement the classic `mycroft.audio.service.*` API. Skills that call it need the legacy stack.

| Action | Topic |
| :--- | :--- |
| Start | `ovos.common_play.play` |
| Pause, resume, stop | `ovos.common_play.pause`, `.resume`, `.stop` |
| Next, previous | `ovos.common_play.next`, `.previous` |
| Queue | `ovos.common_play.playlist.set`, `.queue`, `.clear` |
| Shuffle, repeat | `ovos.common_play.shuffle.toggle`, `ovos.common_play.repeat.toggle` |
| Player and media state | `ovos.common_play.player.state`, `ovos.common_play.media.state` |
| Full status | `ovos.common_play.status` |
| Track info | `ovos.common_play.track_info` |
| Backend discovery | `opm.audio.query` |
| Like, unlike | `ovos.common_play.like`, `.unlike` |
| Reflect an external MPRIS player | `ovos.common_play.mpris.now_playing` |
| Stream extractors | `ovos.common_play.SEI.get` |

[Bus API](bus-api.md) has every topic and payload.

### Volume and ducking

| Event | ovos-media handler |
| :--- | :--- |
| `ovos.audio.output.started` (TTS starts) | Lower the volume (`handle_duck_request`) |
| `ovos.audio.output.ended` | Restore the volume |
| `ovos.common_play.duck`, `.unduck` | The same handlers |
| `recognizer_loop:record_begin` | Pause (cork) |
| `ovos.common_play.uncork`, and `recognizer_loop:record_end` after 8 seconds with no `speak` | Resume |
| `ovos.utterance.handled` | Resume a corked player, or restore a ducked one |

`ovos-audio` emits `ovos.audio.output.started` and `.ended` on every TTS output, so ducking works with no config.

## Search skills to providers

OCP search skills subclass `OVOSCommonPlaybackSkill` and answer `ovos.common_play.query` over the bus. MediaProviders subclass `MediaProvider`, load in process and return `mediavocab.Release` objects. Skills still work. Write each catalog integration as a provider. See [Media providers](media-providers.md#migration-from-ocp-search-skills).

## Troubleshooting

| Symptom | Check |
| :--- | :--- |
| No sound, log line "No audio backends loaded" | Install a backend, for example [`ovos-media-plugin-vlc`](https://github.com/OpenVoiceOS/ovos-media-plugin-vlc), and check `autoload_backends` and `active`. |
| A plugin fails with a `TypeError` or says `load_track() returned None` | The plugin is a MediaBackend v1 plugin. Upgrade it. See [Plugin migration](plugin-migration.md). |
| A request does nothing on a satellite or hub | The session gate dropped it. See [Sessions](sessions.md). |
| `playerctl` shows no `OCP` player | Set `enable_mpris` to `true`, and confirm that a D-Bus session bus exists. |

Watch the daemon log with `journalctl -u ovos-media -f` when it runs as a systemd unit.

---
[← MPRIS](mpris.md) · [Home](index.md) · [Plugin migration →](plugin-migration.md)
