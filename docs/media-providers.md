# Media providers
<!-- agent-hint
covers: what a MediaProvider plugin is, the search() contract, how the OCP pipeline calls providers, and which providers exist
source: ovos-plugin-manager ovos_plugin_manager/templates/media_provider.py, ovos-plugin-manager ovos_plugin_manager/media_provider.py, ovos-ocp-pipeline-plugin ocp_pipeline/opm.py:_search_providers
generated: no
verify: s=$(gh api 'repos/OpenVoiceOS/ovos-ocp-pipeline-plugin/contents/ocp_pipeline/opm.py?ref=dev' -H 'Accept: application/vnd.github.raw') && for n in _load_media_providers _search_providers max_timeout SERVED_MEDIA supported_media_types; do grep -q "$n" docs/media-providers.md && grep -q "$n" <<<"$s" || exit 1; done
see: ocp-skills.md
-->

A MediaProvider is a catalog and search plugin. It turns a parsed request such as "play Viagra Boys" into a list of playable results. Providers run inside the OCP pipeline ([`ovos-ocp-pipeline-plugin`](https://github.com/OpenVoiceOS/ovos-ocp-pipeline-plugin)) in [`ovos-core`](https://github.com/OpenVoiceOS/ovos-core), not in this daemon. This page states the contract, shows a complete provider, and lists the providers that exist.

## Example

A complete provider over a fixed station list. It returns `Release` objects from [`mediavocab`](https://github.com/TigreGotico/mediavocab):

```python
from typing import ClassVar, List, Optional

from mediavocab import MediaType, Release, Signals, StreamMode, Work
from ovos_plugin_manager.templates.media_provider import MediaProvider

STATIONS = {"Example FM": "https://example.com/stream.mp3"}


class ExampleRadioProvider(MediaProvider):
    """Search a fixed list of radio stations."""

    name: ClassVar[str] = "example_radio"
    SERVED_MEDIA = {MediaType.RADIO}

    def search(self, signals: Signals, lang: str = "en-us", *,
               supported_playback_types: Optional[set] = None,
               blocked_genres: Optional[set] = None,
               region: Optional[str] = None,
               session_id: Optional[str] = None) -> List[Release]:
        title = (signals.title or "").lower()
        return [Release(work=Work(title=name, media_type=MediaType.RADIO),
                        uri=stream,
                        stream_mode=StreamMode.CONTINUOUS,
                        match_confidence=0.9)
                for name, stream in STATIONS.items()
                if title and title in name.lower()]
```

Register it in `pyproject.toml`:

```toml
[project.entry-points."opm.media.provider"]
example_radio = "my_package:ExampleRadioProvider"
```

The entry-point name (`example_radio`) is the registry name, the `skill_id` downstream and the key under `media_providers` in config.

A provider can declare the media types that it serves in `SERVED_MEDIA`, `media_types` or `supported_media_types`. The pipeline then does not ask it about other types.

## The contract

`MediaProvider` has one abstract method. It has no `is_available` and no `matches` method. A provider decides for itself whether it can serve a query, and returns `[]` when it cannot.

```python
def search(self, signals, lang="en-us", *,
           supported_playback_types=None, blocked_genres=None,
           region=None, session_id=None) -> list[Release]: ...
```

| Argument | Meaning |
| :--- | :--- |
| `signals` | A `mediavocab.Signals`. Providers usually read `title`, `artist` (the director for video), `medium` (the classified `MediaType`) and `content_genres`. |
| `lang` | BCP-47 tag of the request. |
| `supported_playback_types` | The playback surfaces that the device can render, as a set of value strings such as `{"audio", "video"}`. `None` or empty means no gate. |
| `blocked_genres` | Genre tags that the content policy blocks. |
| `region` | ISO 3166-1 alpha-2 region of the request. |
| `session_id` | The originating session. |

Return playables, not identities: drop artist and label hits. Return `[]` for the wrong media type, a device that cannot render the result, a blocked genre, a missing key or network, and no match. Each `Release` carries `match_confidence` between 0.0 and 1.0. The pipeline ranks across providers, so a provider scores only within its own results. The optional `shutdown()` releases resources.

### Release fields for playback

| Field | Meaning |
| :--- | :--- |
| `work.title`, `work.media_type`, `work.content_genres` | Title, `MediaType` and genres |
| `uri` | A stream URL or a deferred identifier `{sei}//{uri}` (for example `youtube//https://youtube.com/watch?v=...`) |
| `image` | Cover art URL |
| `match_confidence` | Relevance from 0.0 to 1.0 |

A deferred `uri` resolves at playback through the `opm.ocp.extractor` plugins. Provider code never resolves streams. [Backends](backends.md#how-the-daemon-picks-a-backend) shows where the daemon resolves them.

## How the pipeline calls providers

The OCP pipeline plugin (`ocp_pipeline/opm.py`, `_load_media_providers` and `_search_providers`) loads every installed `opm.media.provider` plugin that config does not disable. A request that names an installed OCP skill goes to the OCP skills only. For each other query it:

1. Builds a `Signals` from the classified media type and the phrase.
2. Builds the context arguments: `supported_playback_types`, `blocked_genres` and `region` from the global configuration (`media.supported_playback_types`, `media_content_filter`, `location`), and `session_id` from the session.
3. Drops providers that the session blacklists. For a query with a specific media type, it also drops providers that declared other types only.
4. Calls `search()` on the remaining providers in a thread pool. A provider that raises adds nothing, and the pipeline logs an error. A provider that runs longer than `max_timeout` (default 15 seconds) adds nothing.
5. Merges the results with those of the OCP skills, ranks them, and sends the winner to `ovos-media` as `ovos.common_play.play`.

## Existing providers

Each provider replaces a legacy OCP search skill. Every release of these packages on PyPI is a prerelease, so install them with `--prerelease=allow`, in the environment of `ovos-core`. The pipeline loads providers from `ovos-ocp-pipeline-plugin` version 1.3.0a1 on. That version is a prerelease, so install the pipeline plugin with `--prerelease=allow` too.

| Provider | Entry point | Serves | Needs | Replaces |
| :--- | :--- | :--- | :--- | :--- |
| [`ovos-media-provider-youtube`](https://github.com/OpenVoiceOS/ovos-media-provider-youtube) | `youtube` | every media type | none | `ovos-skill-youtube` |
| [`ovos-media-provider-youtube-music`](https://github.com/OpenVoiceOS/ovos-media-provider-youtube-music) | `youtube_music` | music, music videos | none | `ovos-skill-youtube-music` |
| [`ovos-media-provider-bandcamp`](https://github.com/OpenVoiceOS/ovos-media-provider-bandcamp) | `bandcamp` | music | none | `ovos-skill-bandcamp` |
| [`ovos-media-provider-soundcloud`](https://github.com/OpenVoiceOS/ovos-media-provider-soundcloud) | `soundcloud` | music | none | `ovos-skill-soundcloud` |
| [`ovos-media-provider-tunein`](https://github.com/OpenVoiceOS/ovos-media-provider-tunein) | `tunein` | radio | none | `ovos-skill-tunein` |
| [`ovos-media-provider-somafm`](https://github.com/OpenVoiceOS/ovos-media-provider-somafm) | `somafm` | radio, music | none | `ovos-skill-somafm` |
| [`ovos-media-provider-pyradios`](https://github.com/OpenVoiceOS/ovos-media-provider-pyradios) | `pyradios` | radio | none | `ovos-skill-pyradios` |
| [`ovos-media-provider-mass`](https://github.com/OpenVoiceOS/ovos-media-provider-mass) | `music_assistant` | music, radio, podcasts, audiobooks | a Music Assistant server | `ovos-skill-music-assistant` |
| [`ovos-media-provider-spotify`](https://github.com/OpenVoiceOS/ovos-media-provider-spotify) | `spotify` | music | Spotify OAuth credentials | `ovos-skill-spotify` |
| [`ovos-media-provider-news`](https://github.com/OpenVoiceOS/ovos-media-provider-news) | `news` | news feeds, as radio | none | `ovos-skill-news` |
| [`ovos-media-provider-local`](https://github.com/OpenVoiceOS/ovos-media-provider-local) | `local` | the local media library | none | `ovos-skill-local-media` |
| [`ovos-media-provider-radio-spain`](https://github.com/TigreGotico/ovos-media-provider-radio-spain) | `radio_spain` | Spanish internet radio | none | `skill-ovos-radio-spain` |
| [`ovos-media-provider-radio-tuga`](https://github.com/TigreGotico/ovos-media-provider-radio-tuga) | `radio_tuga` | Portuguese internet radio | none | `skill-ovos-radio-tuga` |

## Configuration

Per-provider settings sit under the top-level `media_providers` key, keyed by the entry-point name. Every other key goes to the provider as `config`. `"enabled": false` skips a provider.

```json
{
  "media_providers": {
    "bandcamp": {"max_pages": 2},
    "soundcloud": {"enabled": false}
  }
}
```

`ovos-media` does not read this key. See [Configuration](configuration.md#providers).

## Migration from OCP search skills

Providers replace the search half of the old OCP design. Control and playback stay in the pipeline and in this daemon.

| OCP search skill | MediaProvider |
| :--- | :--- |
| Subclass `OVOSCommonPlaybackSkill` | Subclass `MediaProvider` |
| `@ocp_search` method that returns `MediaEntry` or `Playlist` | `search(signals, lang, ...)` that returns `list[Release]` |
| Replies to `ovos.common_play.query` over the bus | Registered under `opm.media.provider` and called in-process |
| Routing follows the vocabulary of the skill and the `media_type` of each result | The provider decides per call and returns `[]` when it cannot serve |
| Match score from 0 to 100 on each `MediaEntry` | `match_confidence` from 0.0 to 1.0 on each `Release` |

The legacy skill path still works. [OCP skills](ocp-skills.md) describes it.

## Test a provider

[`ovoscope`](https://github.com/OpenVoiceOS/ovoscope) has a `MediaProviderHarness` that drives `search()` directly. See `docs/media-provider-testing.md` in the `ovoscope` repository.

---
[← Backend events](backend-events.md) · [Home](index.md) · [OCP skills →](ocp-skills.md)
