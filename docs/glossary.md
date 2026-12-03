# Glossary and core concepts
<!-- agent-hint
covers: the terms and the three plugin roles that the other ovos-media pages assume
source: ovos_media/player/__init__.py, ovos_media/utils.py, ovos_media/player/now_playing.py
generated: no
verify: grep -q 'def is_default_session' ovos_media/utils.py && grep -q 'class NowPlaying' ovos_media/player/now_playing.py && grep -q '"validate_source", True' ovos_media/player/__init__.py
see: getting-started.md
-->

This page defines each acronym and separates the plugin roles that people confuse most. Read it once and the other pages follow.

## The mental model

You say "play some jazz". Three kinds of plugin and the daemon cooperate to make sound:

1. A **provider** finds candidate tracks in a catalog.
2. **ovos-media** decides what plays and tracks what is playing.
3. A **backend** plays one track. It hands the URL to VLC, mpv, a Chromecast or a similar player.
4. An **extractor** turns a deferred link, such as `youtube//...`, into a real stream URL when playback starts.

Each role is a separate, swappable plugin. [The media system](ecosystem.md) shows the full path and the repository that owns each step.

## The three plugin roles

| Role | Entry-point group | Question it answers | Examples |
| :--- | :--- | :--- | :--- |
| MediaProvider | `opm.media.provider` | Where can I find this? | youtube, bandcamp, tunein |
| Playback backend | `opm.media.audio`, `opm.media.video`, `opm.media.web` | How do I play this? | vlc, mpv, chromecast |
| Stream extractor | `opm.ocp.extractor` | What is the real URL? | youtube, m3u, rss |

A provider is a search engine: it returns a list of results. A backend is a player: it turns one result into sound or video. YouTube exists as a provider (it searches YouTube). A backend such as VLC plays the result after the YouTube extractor resolves the stream.

## Terms

| Term | Meaning |
| :--- | :--- |
| OCP | OpenVoiceOS Common Play, the framework for voice-driven media. The OCP pipeline ([`ovos-ocp-pipeline-plugin`](https://github.com/OpenVoiceOS/ovos-ocp-pipeline-plugin)) is the [`ovos-core`](https://github.com/OpenVoiceOS/ovos-core) stage that classifies a "play ..." utterance and asks providers to search. |
| ovos-media | This daemon. It owns the queue, the current-track state and the backends. It runs next to [`ovos-audio`](https://github.com/OpenVoiceOS/ovos-audio). |
| ovos-audio | The daemon for TTS and the legacy audio service. |
| OPM | [`ovos-plugin-manager`](https://github.com/OpenVoiceOS/ovos-plugin-manager). It finds plugins through Python entry points. The `opm.*` groups above are OPM groups. |
| Signals | A `Signals` object from [`mediavocab`](https://github.com/TigreGotico/mediavocab): the parsed request that a provider receives (`title`, `artist`, `medium`, `content_genres`). |
| Release | A `mediavocab.Release`: a typed, playable catalog entry that a provider returns. |
| Work | The creative work that a `Release` manifests (`Release.work.title`, `.media_type`). |
| MediaType | The kind of content: music, movie, podcast, radio, audiobook and others (`ovos_utils.ocp.MediaType`). |
| PlaybackType | The surface that renders the media: `SKILL` (0), `VIDEO` (1), `AUDIO` (2), `AUDIO_SERVICE` (3), `MPRIS` (4), `WEBVIEW` (5). The value picks the backend group. |
| PlayerState | The transport state: `STOPPED` (0), `PLAYING` (1), `PAUSED` (2). |
| MediaState | The media lifecycle: `NO_MEDIA`, `LOADING_MEDIA`, `LOADED_MEDIA`, `BUFFERED_MEDIA`, `END_OF_MEDIA`, `INVALID_MEDIA` and others. |
| TrackState | What a backend reports for the track: `PLAYING_AUDIO`, `PLAYING_VIDEO`, `PLAYING_WEBVIEW`, `PLAYING_SKILL`, `PLAYING_MPRIS` and the `QUEUED_*` values. No value means paused. Pause lives in `PlayerState`. |
| PlaybackEvent | What a v2 backend plugin reports to the daemon: `TRACK_START`, `PAUSED`, `RESUMED`, `STOPPED`, `END_OF_MEDIA`, `ERROR`. See [Backend events](backend-events.md). |
| NowPlaying | The one `MediaEntry` that the daemon tracks as the current track. The bus and MPRIS mirror it. |
| PlayTree | The queue model: nested playlists with a cursor. See [Queue](queue.md). |
| SEI | Stream Extractor Identifier: the prefix of a deferred URI (`youtube//...`, `rss//...`) that names the extractor. |
| Deferred URI | A `uri` of the form `{sei}//{realuri}`. An extractor resolves it at playback time, not at search time. |
| MPRIS | The freedesktop D-Bus standard (`org.mpris.MediaPlayer2`) that Linux media apps speak. |
| MessageBus | The OVOS WebSocket event bus. The daemon is observable and drivable through `ovos.common_play.*` messages. |
| Session | A MessageBus conversation scope with a `session_id`. The id `default` means the local device. See [Sessions](sessions.md). |
| validate_source | The `media` flag (default `true`) that limits the daemon to the `default` session. |
| Dispatcher | The single worker thread that runs every command that changes the player. See [Architecture](architecture.md#execution-model). |
| OCP search skill | The legacy way to supply catalog media (`OVOSCommonPlaybackSkill` and `@ocp_search`). Providers replace it. See [OCP skills](ocp-skills.md). |
| OCP game skill | A skill that is the experience, such as a quiz. It stays a skill. |

## Where to go next

| You want to | Read |
| :--- | :--- |
| find the repository for a step | [The media system](ecosystem.md) |
| run the daemon | [Getting started](getting-started.md) |
| tune it | [Configuration](configuration.md) |
| write a search plugin | [Media providers](media-providers.md) |
| write a player plugin | [Backends](backends.md) and [Backend events](backend-events.md) |
| understand the queue | [Queue](queue.md) |
| control it from the desktop | [MPRIS](mpris.md) |
| understand the internals | [Architecture](architecture.md) |

---
[Home](index.md) · [The media system →](ecosystem.md)
