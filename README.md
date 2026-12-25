# ovos-media
<!-- agent-hint
covers: what ovos-media is, how to install and enable it, and where the documentation lives
source: docs/index.md, pyproject.toml
generated: no
verify: python3 docs/check_examples.py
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

Every release of `ovos-media` on PyPI is a prerelease, so install with `--prerelease=allow`:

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

Ask OVOS to play something and the OCP pipeline routes the request to the daemon. The command takes two options: `--help` and `--version`. [Voice commands](docs/voice-commands.md) lists what you can say about the current track.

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
| [Voice commands](docs/voice-commands.md) | Intents, answers and languages |
| [Configuration](docs/configuration.md) | Every key and default |
| [Backends](docs/backends.md), [Backend events](docs/backend-events.md) | Write and load a playback plugin |
| [Media providers](docs/media-providers.md), [OCP skills](docs/ocp-skills.md) | Catalogs and search |
| [Queue](docs/queue.md) | Tree, shuffle, repeat, preview |
| [Architecture](docs/architecture.md), [Bus API](docs/bus-api.md) | Layers and every topic |
| [Sessions](docs/sessions.md), [MPRIS](docs/mpris.md) | Session gate and desktop control |
| [Migration guide](docs/migration-guide.md), [Plugin migration](docs/plugin-migration.md), [FAQ](docs/faq.md) | Move from the legacy service, port a playback plugin, quick answers |
| [OVOS technical manual](https://openvoiceos.github.io/beta-technical-manual/ovos-media/) | How `ovos-media` fits in the OVOS stack |

## License

Apache 2.0. See [LICENSE](LICENSE).

## Credits

The original [OCP dataset](https://github.com/NeonGeckoCom/OCP-dataset) used to train the media classifiers was sponsored by [@NeonGeckoCom](https://github.com/NeonGeckoCom/) as part of [The OCP Sprint](https://github.com/OpenVoiceOS/ovos-ocp-audio-plugin/issues/74). Media-metadata datasets are maintained by TigreGotico and published in the [Media Metadata collection on Hugging Face](https://huggingface.co/collections/TigreGotico/media-metadata).
