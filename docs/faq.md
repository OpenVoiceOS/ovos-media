# FAQ
<!-- agent-hint
covers: short answers to common questions about ovos-media, each linked to the page that holds the detail
source: docs/*.md, pyproject.toml
generated: no
verify: grep -nE 'ovos-media = |^extras|^ner|^test' pyproject.toml
see: index.md
-->

This page gives short answers to common questions. Most answers link the page that holds the detail.

## What is ovos-media?

The OCP-native daemon that plays audio, video and web media for OpenVoiceOS. [`ovos-audio`](https://github.com/OpenVoiceOS/ovos-audio) keeps TTS. See [Architecture](architecture.md).

## What is OCP?

OCP means OVOS Common Playback, the voice-driven media flow. The [OCP pipeline](https://github.com/OpenVoiceOS/ovos-ocp-pipeline-plugin) classifies an utterance such as "play jazz", queries providers and ranks the results. `ovos-media` plays the winner. See [Architecture](architecture.md#the-media-flow-end-to-end) and [OCP skills](ocp-skills.md).

## How do I install it?

```bash
uv pip install --prerelease=allow ovos-media ovos-media-plugin-vlc
```

Every release on PyPI is a prerelease, so the command needs `--prerelease=allow`. [Getting started](getting-started.md) has the full steps.

## How do I move from the legacy audio service?

Set `"enable_old_audioservice": false`, install `ovos-media` and a backend, and start the daemon. See the [Migration guide](migration-guide.md).

## Where is the configuration?

In `~/.config/mycroft/mycroft.conf`, under the `"media"` key. See [Configuration](configuration.md).

## How do I choose a backend?

List names in `preferred_audio_services`, `preferred_video_services` or `preferred_web_services`. A name is the key of a `*_players` entry or one of its aliases. For an entry with no aliases of its own, and for a plugin with no entry, the entry-point name and the short name after `-plugin-` (`mpv`) also match. The player tries the plugin of the first name in the list that matches a loaded plugin. A name that matches no loaded backend gives a warning at start. When it cannot play the URI, the daemon tries the backend that plays the track, then the first backend that can. See [Backends](backends.md#how-the-daemon-picks-a-backend).

## Which backends exist?

The backends are `opm.media.audio`, `.video` and `.web` plugins. [Backends](backends.md#plugin-names) lists the package names.

## How do I write a backend?

Subclass the OPM v2 media backend, implement `supported_uris`, `load_track`, `play`, `_stop`, `pause` and `resume`, and report events. See [Backends](backends.md) and [Backend events](backend-events.md).

## How does a GUI stay in sync?

The daemon has no GUI. A client subscribes to the state topics and asks for `ovos.common_play.status`. See [Bus API](bus-api.md).

## How do I enable MPRIS?

It is on by default. Set `enable_mpris` to `false` to turn it off. See [MPRIS](mpris.md).

## How do I stop OCP when another player starts?

Set `manage_external_players` to `true`. See [MPRIS](mpris.md#role-b-external-player-management).

## How do I ignore an MPRIS player?

Add its D-Bus name to `ignored_players`. See [MPRIS](mpris.md#configuration).

## Why does the player ignore a command from a satellite?

The session gate acts only on the `default` session. See [Sessions](sessions.md).

## How does the queue work?

See [Queue](queue.md). Its known limits link the open issues.

## How do I write an OCP skill or a provider?

See [OCP skills](ocp-skills.md) and [Media providers](media-providers.md).

## How do I run the tests?

In a clone, with a virtual environment:

```bash
uv pip install --prerelease=allow -e ".[test]"
uv run --no-sync pytest test/unittests
uv run --no-sync pytest test/end2end
```

## How do I report a bug or contribute?

Open an issue at <https://github.com/OpenVoiceOS/ovos-media/issues>. Branch from `dev`, add tests under `test/unittests/` or `test/end2end/`, and open a pull request against `dev`.

## What differs between ovos-media and ovos-audio?

| Responsibility | ovos-audio | ovos-media |
| :--- | :--- | :--- |
| TTS synthesis and playback | Yes | No |
| OCP media playback | Legacy plugin only | Yes |
| `mycroft.audio.service.*` bus API | Yes | No |
| Volume ducking during TTS | Yes | Yes |
| MPRIS | Legacy plugin only | Yes |
| Shuffle, repeat | Legacy plugin only | Yes |
| Liked songs | No | Yes |

See the [Migration guide](migration-guide.md).

---
[← Plugin migration](plugin-migration.md) · [Home](index.md)
