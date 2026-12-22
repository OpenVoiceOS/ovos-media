# ovos-media documentation
<!-- agent-hint
covers: the reading order of the ovos-media docs and one line for each page
source: docs/
generated: no
verify: diff <(ls docs/*.md | grep -v index.md | xargs -n1 basename | sort) <(grep -o '([a-z0-9-]*\.md)' docs/index.md | tr -d '()' | sort -u) && python3 -c "import json,re; [json.loads(b) for b in re.findall(r'\x60\x60\x60json\n(.*?)\x60\x60\x60', open('docs/index.md').read(), re.S)]"
see: ../README.md
-->

`ovos-media` plays audio, video and web media for OpenVoiceOS, tracks what plays, and publishes that state on the MessageBus and over MPRIS.

```mermaid
flowchart LR
    U["utterance: play jazz"] --> P["OCP pipeline in ovos-core<br/>finds and ranks media"]
    P -->|ovos.common_play.play| M["ovos-media<br/>queue, state, session gate"]
    M --> B["playback backend<br/>vlc, mpv, chromecast ..."]
    B -->|PlaybackEvent| M
    M -->|ovos.common_play.*.state| C["bus clients and MPRIS"]
```

Every arrow crosses a plugin boundary or the MessageBus, so each part can change on its own. [The media system](ecosystem.md) names the repository for each box.

## Quickstart

Install the daemon and one audio backend. Install with `--prerelease=allow`.

```bash
uv pip install --prerelease=allow ovos-media ovos-media-plugin-vlc
```

Turn off the legacy audio service in `~/.config/mycroft/mycroft.conf`. [`ovos-audio`](https://github.com/OpenVoiceOS/ovos-audio) keeps running for TTS.

```json
{
  "enable_old_audioservice": false
}
```

Start the daemon, and ask for media by voice or send a play request on the bus.

```bash
ovos-media
```

[Getting started](getting-started.md) shows the bus request and the replies to expect.

## Pages

| Page | What you get there |
| :--- | :--- |
| [Glossary](glossary.md) | The terms and the three plugin roles: provider, backend and extractor. |
| [The media system](ecosystem.md) | The path from the utterance to sound, the repository that owns each step, and a link to each repository. |
| [Getting started](getting-started.md) | Install, enable, start the daemon, and make a first playback on the bus. |
| [Configuration](configuration.md) | Every `media` and `media_providers` key, with its default and the code that reads it. |
| [Backends](backends.md) | How the daemon loads, selects and routes to playback plugins, and how to write one. |
| [Backend events](backend-events.md) | The MediaBackend v2 contract and the event sequence for play, pause, stop, natural end and error. |
| [Media providers](media-providers.md) | The catalog and search plugins, the `search()` contract and the provider list. |
| [OCP skills](ocp-skills.md) | Search skills (superseded) and game skills (supported), and how to test them. |
| [Queue](queue.md) | The PlayTree queue: nodes, shuffle, repeat, next-track preview, and known limits. |
| [Architecture](architecture.md) | Layers, execution model, state machine and the voice front-end. |
| [Bus API](bus-api.md) | Every topic the daemon answers and emits, with payloads and handlers. |
| [Sessions](sessions.md) | The default-session filter for HiveMind satellites and servers. |
| [MPRIS](mpris.md) | The D-Bus exporter, the external-player manager and `playerctl`. |
| [Migration guide](migration-guide.md) | Moving from the legacy audio service, with config and topic mappings. |
| [Plugin migration](plugin-migration.md) | Port a MediaBackend v1 playback plugin to the v2 event contract. |
| [FAQ](faq.md) | Short answers with links into the pages above. |
