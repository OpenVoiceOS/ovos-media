# ovos-media
<!-- agent-hint
covers: what ovos-media is, how to install and enable it, and where the documentation lives
source: docs/index.md, pyproject.toml
generated: no
verify: test -f docs/index.md && grep -q 'ovos-media' pyproject.toml && python3 -c "import json,re; [json.loads(b) for b in re.findall(r'\x60\x60\x60json\n(.*?)\x60\x60\x60', open('README.md').read(), re.S)]"
see: docs/index.md
-->

> **Warning:** this is pre-release software. Its APIs may change without notice.

`ovos-media` is the OVOS media player daemon. It plays audio, video and web content, keeps the queue and the playback state, and publishes that state on the MessageBus and over MPRIS. It implements OCP (OVOS Common Playback), specified in [OVOS-OCP-1](https://github.com/OpenVoiceOS/architecture/blob/dev/ocp-1.md), and replaces the legacy audio service ([`ovos-ocp-audio-plugin`](https://github.com/OpenVoiceOS/ovos-ocp-audio-plugin) inside [`ovos-audio`](https://github.com/OpenVoiceOS/ovos-audio)).

The OCP pipeline ([`ovos-ocp-pipeline-plugin`](https://github.com/OpenVoiceOS/ovos-ocp-pipeline-plugin)) finds media, providers supply catalogs, backends play streams and extractors resolve URIs. Every part is a plugin:

| Concern | Plugin group |
| :--- | :--- |
| Find media | `opm.media.provider` |
| Play audio, video, web | `opm.media.audio`, `opm.media.video`, `opm.media.web` |
| Resolve a stream URI | `opm.ocp.extractor` |

[The media system](docs/ecosystem.md) shows the full path of a request and links each related repository.

## Install

Install with `--prerelease=allow`:

```bash
uv pip install --prerelease=allow ovos-media ovos-media-plugin-vlc
```

## Enable

`ovos-media` runs next to `ovos-audio`, which keeps TTS. Turn off the legacy audio service in `mycroft.conf`, then start the daemon:

```json
{
  "enable_old_audioservice": false
}
```

```bash
ovos-media
```

Ask OVOS to play something and the OCP pipeline routes the request to the daemon.

## Configure

The settings live under the `"media"` key. The common ones:

```json
{
  "media": {
    "preferred_audio_services": ["ovos-media-audio-plugin-vlc"],
    "enable_mpris": true
  }
}
```

[Configuration](docs/configuration.md) lists every key and default.

## Documentation

Start at [docs/index.md](docs/index.md).

| Page | Content |
| :--- | :--- |
| [The media system](docs/ecosystem.md) | Each repository from the utterance to sound |
| [Getting started](docs/getting-started.md) | Install, enable, first playback |
| [Configuration](docs/configuration.md) | Every key and default |
| [Backends](docs/backends.md), [Backend events](docs/backend-events.md) | Write and load a playback plugin |
| [Media providers](docs/media-providers.md), [OCP skills](docs/ocp-skills.md) | Catalogs and search |
| [Queue](docs/queue.md) | Tree, shuffle, repeat, preview |
| [Architecture](docs/architecture.md), [Bus API](docs/bus-api.md) | Layers and every topic |
| [Sessions](docs/sessions.md), [MPRIS](docs/mpris.md) | Session gate and desktop control |
| [Migration guide](docs/migration-guide.md), [Plugin migration](docs/plugin-migration.md), [FAQ](docs/faq.md) | Move from the legacy service, port a playback plugin, quick answers |

## Credits

The original [OCP dataset](https://github.com/NeonGeckoCom/OCP-dataset) used to train the media classifiers was sponsored by [@NeonGeckoCom](https://github.com/NeonGeckoCom/) as part of [The OCP Sprint](https://github.com/OpenVoiceOS/ovos-ocp-audio-plugin/issues/74). Media-metadata datasets are maintained by TigreGotico and published in the [Media Metadata collection on Hugging Face](https://huggingface.co/collections/TigreGotico/media-metadata).
