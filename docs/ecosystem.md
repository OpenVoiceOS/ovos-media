# The media system
<!-- agent-hint
covers: the path of a media request from the utterance to sound, the repository that owns each step, and the stack that each part belongs to
source: pyproject.toml of each linked repository (entry points and package names), ovos-ocp-pipeline-plugin ocp_pipeline/opm.py, ovos-plugin-manager ovos_plugin_manager/utils/__init__.py
generated: no
verify: grep -q 'ovos-media = "ovos_media.__main__:main"' pyproject.toml && for g in opm.pipeline opm.media.provider opm.media.audio opm.media.video opm.media.web opm.ocp.extractor mycroft.plugin.audioservice hivemind.agent.protocol; do grep -q "\`$g\`" docs/ecosystem.md || exit 1; done && test "$(grep -c '^| \[' docs/ecosystem.md)" -ge 20
see: getting-started.md
-->

This page shows how a request such as "play some jazz" becomes sound, and which repository owns each step. `ovos-media` is one part of a larger system. Read this page to find the repository that holds a behaviour.

## The flow

```mermaid
flowchart TD
    U["utterance: play some jazz"] --> C["ovos-core<br/>intent service"]
    C --> P["ovos-ocp-pipeline-plugin<br/>classify, search, rank"]
    P -->|search| PR["media providers<br/>ovos-media-provider-*"]
    P -->|ovos.common_play.query| SK["OCP skills<br/>ovos-workshop"]
    P -->|ovos.common_play.play| M["ovos-media<br/>queue, state, backend choice"]
    P -.->|ovos.common_play.play| L["ovos-audio + ovos-plugin-common-play<br/>legacy stack"]
    M --> B["playback backends<br/>ovos-media-plugin-vlc, -mpv, -cli, -spotify, -chromecast"]
    M --> X["stream extractors<br/>ovos-ocp-youtube-plugin, -rss, -news, -m3u, -files"]
    M <-->|D-Bus| MP["MPRIS players<br/>ovos-media/mpris"]
    H["hivemind-core + hivemind-media-player<br/>satellites"] <-->|ovos.common_play.*| M
    OPM["ovos-plugin-manager<br/>templates and loaders"] -.-> PR
    OPM -.-> B
    OPM -.-> X
```

The solid arrows carry a request. The dotted arrows from `ovos-plugin-manager` mean "defines the template and loads the plugin". The dotted arrow to the legacy stack means that the same play message reaches the legacy player when it runs instead of `ovos-media`.

## The steps

1. **Intent match.** [`ovos-core`](https://github.com/OpenVoiceOS/ovos-core) runs the intent pipeline. [`ovos-ocp-pipeline-plugin`](https://github.com/OpenVoiceOS/ovos-ocp-pipeline-plugin) is one stage of it, in the `opm.pipeline` group. It classifies a "play ..." utterance and its media type.
2. **Search.** The pipeline calls each installed media provider (`opm.media.provider`) inside the pipeline process. It builds the provider context from the global configuration and the session id of the request: supported playback types, blocked genres, region and `session_id` (`_build_query_context` in `ocp_pipeline/opm.py`). It also asks the OCP search skills over the bus. See [Media providers](media-providers.md) and [OCP skills](ocp-skills.md).
3. **Play request.** The pipeline ranks the results and sends the winner on the bus as `ovos.common_play.play`, through `OCPInterface` from [`ovos-bus-client`](https://github.com/OpenVoiceOS/ovos-bus-client).
4. **Playback.** [`ovos-media`](https://github.com/OpenVoiceOS/ovos-media) takes the request, keeps the queue and the state, and selects a playback backend (`opm.media.audio`, `opm.media.video`, `opm.media.web`). See [Backends](backends.md).
5. **Stream resolution.** When a track has a deferred URI such as `youtube//...`, a stream extractor (`opm.ocp.extractor`) returns the real stream URL at playback time.
6. **State.** `ovos-media` publishes the state on the bus as `ovos.common_play.*` messages and over MPRIS. See [Bus API](bus-api.md) and [MPRIS](mpris.md).

## The parts

| Part | Stack | What it does |
| :--- | :--- | :--- |
| `ovos-core` and the OCP pipeline | both | Match the intent, search, rank and send the play request. The play message reaches the player that runs. |
| `ovos-plugin-manager` | both | Defines the plugin groups and the templates `MediaBackend` (`templates/media.py`), `MediaProvider` (`templates/media_provider.py`) and `OCPStreamExtractor` (`templates/ocp.py`), and loads the plugins. |
| `ovos-media` | ovos-media | The daemon: queue, current track, backend choice, bus state and MPRIS. |
| Media providers | both | Catalog and search plugins. They run inside the pipeline, so they serve the player that runs. |
| Stream extractors | both | Resolve deferred URIs. `ovos-media` and `ovos-plugin-common-play` both load them through `ovos-plugin-manager`. |
| Playback backends | both | Each plugin has an `opm.media.*` entry point for `ovos-media` and a `mycroft.plugin.audioservice` entry point for the legacy audio service. |
| `ovos-audio` | both | Speaks TTS in both stacks. In the legacy stack it also hosts the audio service, with `ovos-plugin-common-play` as its OCP player. `"enable_old_audioservice": false` turns the legacy service off. See [Migration guide](migration-guide.md). |
| `ovos-workshop` | both | The skill base classes: `OVOSCommonPlaybackSkill` for OCP search skills, `OVOSGameSkill` and `ConversationalGameSkill` for game skills. |
| `ovoscope` | both | Test tools: `OCPTest` for OCP skills, `MediaProviderHarness` for providers and `OCPPlayerHarness` for the player. |
| `mediavocab` | both | The `Signals` and `Release` types that the provider contract uses. |
| `hivemind-core`, `hivemind-media-player` | ovos-media | `hivemind-core` connects satellites and puts a namespace before the session ids of non-admin clients. `hivemind-media-player` embeds `ovos-media` and `ovos-audio` (TTS only) in a HiveMind agent, so a device with no full OVOS install is a remote player. See [Sessions](sessions.md). |
| MPRIS players | ovos-media | Desktop players and tools on the D-Bus session bus. `ovos-media` exports itself as `org.mpris.MediaPlayer2.OCP` and can control external players. The code is in `ovos_media/mpris/`. See [MPRIS](mpris.md). |

## Repositories

The entry-point group and the PyPI name come from the `pyproject.toml` of each repository. A package installs with `--prerelease=allow`.

| Repository | Role | Entry-point group | PyPI name |
| :--- | :--- | :--- | :--- |
| [ovos-core](https://github.com/OpenVoiceOS/ovos-core) | Intent service that runs the pipeline | `opm.pipeline` (its own stages) | `ovos-core` |
| [ovos-ocp-pipeline-plugin](https://github.com/OpenVoiceOS/ovos-ocp-pipeline-plugin) | OCP intent match, search and ranking | `opm.pipeline` | `ovos-ocp-pipeline-plugin` |
| [ovos-bus-client](https://github.com/OpenVoiceOS/ovos-bus-client) | `OCPInterface`, which sends the play request | none | `ovos-bus-client` |
| [ovos-utils](https://github.com/OpenVoiceOS/ovos-utils) | `ovos_utils.ocp`: `MediaEntry`, `PluginStream`, the OCP enums, and the call that starts stream extraction | none | `ovos-utils` |
| [ovos-media-classifier](https://github.com/OpenVoiceOS/ovos-media-classifier) | Media-type classifier that the OCP pipeline uses in the intent match | `opm.media.classifier` | `ovos-media-classifier` |
| [ovos-config](https://github.com/OpenVoiceOS/ovos-config) | Reads the `media`, `media_providers` and `Audio` configuration blocks | none | `ovos-config` |
| [ovos-plugin-manager](https://github.com/OpenVoiceOS/ovos-plugin-manager) | Plugin groups, templates and loaders | defines the `opm.*` groups | `ovos-plugin-manager` |
| [ovos-media](https://github.com/OpenVoiceOS/ovos-media) | The media daemon | the `ovos-media` command | `ovos-media` |
| [ovos-media-plugin-vlc](https://github.com/OpenVoiceOS/ovos-media-plugin-vlc) | VLC backend for audio and video | `opm.media.audio`, `opm.media.video`, `mycroft.plugin.audioservice` | `ovos-media-plugin-vlc` |
| [ovos-media-plugin-mpv](https://github.com/OpenVoiceOS/ovos-media-plugin-mpv) | mpv backend for audio and video | `opm.media.audio`, `opm.media.video`, `mycroft.plugin.audioservice` | `ovos-media-plugin-mpv` |
| [ovos-media-plugin-cli](https://github.com/OpenVoiceOS/ovos-media-plugin-cli) | Backend that runs a command-line player | `opm.media.audio`, `mycroft.plugin.audioservice` | `ovos-media-plugin-cli` |
| [ovos-media-plugin-spotify](https://github.com/OpenVoiceOS/ovos-media-plugin-spotify) | Backend that starts playback on Spotify | `opm.media.audio`, `mycroft.plugin.audioservice` | `ovos-media-plugin-spotify` |
| [ovos-media-plugin-chromecast](https://github.com/OpenVoiceOS/ovos-media-plugin-chromecast) | Chromecast backend for audio and video | `opm.media.audio`, `opm.media.video`, `mycroft.plugin.audioservice` | `ovos-media-plugin-chromecast` |
| [ovos-ocp-youtube-plugin](https://github.com/OpenVoiceOS/ovos-ocp-youtube-plugin) | Extractor for YouTube URIs | `opm.ocp.extractor` | `ovos-ocp-youtube-plugin` |
| [ovos-ocp-rss-plugin](https://github.com/OpenVoiceOS/ovos-ocp-rss-plugin) | Extractor for RSS feeds | `opm.ocp.extractor` | `ovos-ocp-rss-plugin` |
| [ovos-ocp-news-plugin](https://github.com/OpenVoiceOS/ovos-ocp-news-plugin) | Extractor for news feeds | `opm.ocp.extractor` | `ovos-ocp-news-plugin` |
| [ovos-ocp-m3u-plugin](https://github.com/OpenVoiceOS/ovos-ocp-m3u-plugin) | Extractor for M3U and PLS playlists | `opm.ocp.extractor` | `ovos-ocp-m3u-plugin` |
| [ovos-ocp-files-plugin](https://github.com/OpenVoiceOS/ovos-ocp-files-plugin) | Extractor for local file metadata | `opm.ocp.extractor` | `ovos-ocp-files-plugin` |
| [ovos-audio](https://github.com/OpenVoiceOS/ovos-audio) | TTS and the legacy audio service | the `ovos-audio` command | `ovos-audio` |
| [ovos-ocp-audio-plugin](https://github.com/OpenVoiceOS/ovos-ocp-audio-plugin) | Legacy OCP player inside `ovos-audio` | `mycroft.plugin.audioservice` | `ovos-plugin-common-play` |
| [ovos-workshop](https://github.com/OpenVoiceOS/ovos-workshop) | OCP search and game skill base classes | none | `ovos-workshop` |
| [ovoscope](https://github.com/OpenVoiceOS/ovoscope) | Test harnesses for skills, providers and the player | `pytest11` | `ovoscope` |
| [mediavocab](https://github.com/TigreGotico/mediavocab) | `Signals` and `Release` types | none | `mediavocab` |
| [HiveMind-core](https://github.com/JarbasHiveMind/HiveMind-core) | Satellite hub and session namespaces | `hivemind.policy` (its own policies) | `hivemind-core` |
| [hivemind-media-player](https://github.com/JarbasHiveMind/hivemind-media-player) | HiveMind agent that embeds `ovos-media` | `hivemind.agent.protocol` | `hivemind-player-protocol` |

[Media providers](media-providers.md#existing-providers) lists the provider repositories. [Backends](backends.md) lists the entry-point names of each backend.

---
[← Glossary](glossary.md) · [Home](index.md) · [Getting started →](getting-started.md)
