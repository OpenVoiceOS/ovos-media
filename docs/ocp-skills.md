# OCP skills
<!-- agent-hint
covers: which OCP skills stay supported (game skills) and which are superseded (search skills), with the legacy query flow
source: ovos_media/player/adapters.py:SkillPlayerAdapter, ovos_media/catalog/catalog.py, ovos-workshop ovos_workshop/skills/game_skill.py, ovos-workshop ovos_workshop/skills/common_play.py
generated: no
verify: grep -nE 'class SkillPlayerAdapter|PLAYING_SKILL|ovos.common_play.announce' ovos_media/player/adapters.py ovos_media/bus/api.py
see: queue.md
-->

OCP skills are the older way to give OVOS media. Two kinds exist, and only one is superseded. This page shows the legacy search-skill flow and the supported game-skill path.

| Kind | Base class | Status |
| :--- | :--- | :--- |
| Search skill: returns catalog results for "play X" | `OVOSCommonPlaybackSkill` ([`ovos-workshop`](https://github.com/OpenVoiceOS/ovos-workshop)) with `@ocp_search` | Superseded. Write a [MediaProvider](media-providers.md). The skill path still works. |
| Game or interactive skill: is the experience (game, quiz, story) | `OVOSGameSkill` or `ConversationalGameSkill` | Supported. A game stays a skill. |

A search skill is a catalog. An in-process provider does that job without a bus round trip and returns typed `Release` results. A game skill owns an interactive session, so no catalog exists to extract.

## The legacy query flow

```mermaid
sequenceDiagram
    participant U as User
    participant O as OCP pipeline
    participant K as OCP skills
    participant M as ovos-media
    U->>O: recognizer_loop:utterance "play jazz"
    O->>K: ovos.common_play.query
    K-->>O: ovos.common_play.query.response (MediaEntry list)
    O->>M: ovos.common_play.play (winning entry)
    M->>M: set_now_playing, play
```

The pipeline classifies the utterance, emits `ovos.common_play.search.start`, asks every announced skill, picks the best result by `match_confidence` (0 to 100), and emits `ovos.common_play.play`. `OCPMediaPlayer.set_now_playing` then stores the entry, adds it to the queue and refreshes MPRIS metadata. A skill announces itself with `ovos.common_play.announce` when it loads. The player keeps the announced skills in `MediaCatalog` (`ovos_media/catalog/catalog.py`) and forgets a skill on `ovos.common_play.skills.detach`.

### MediaEntry fields

`MediaEntry` is defined in `ovos_utils.ocp`.

| Field | Type | Meaning |
| :--- | :--- | :--- |
| `uri` | `str` | Stream URL, deferred identifier or file path |
| `title`, `artist` | `str` | Metadata |
| `image` | `str` | Cover URL |
| `media_type` | `MediaType` | `MUSIC`, `VIDEO`, `AUDIOBOOK`, `PODCAST`, `RADIO` and others |
| `playback` | `PlaybackType` | `AUDIO`, `VIDEO`, `WEBVIEW`, `SKILL`, `MPRIS` |
| `skill_id` | `str` | The skill that supplied the entry |
| `match_confidence` | `int` | From 0 to 100 |
| `length` | `int` | Milliseconds. `-1` means unknown or live. |

`NowPlaying` is a `MediaEntry` subclass that tracks live state. Its `as_dict` is a property, not a method. It reads the seek position from `ovos.common_play.playback_time`, and MPRIS shows it as `Position`.

## Write a search skill

To add media, write a [MediaProvider](media-providers.md). The skill path stays for compatibility.

```python
from ovos_workshop.skills.common_play import OVOSCommonPlaybackSkill, MediaType, PlaybackType
from ovos_workshop.decorators.ocp import ocp_search
from ovos_utils.ocp import MediaEntry


class MyMusicSkill(OVOSCommonPlaybackSkill):
    @ocp_search()
    def search(self, phrase: str, media_type: MediaType):
        if media_type not in (MediaType.MUSIC, MediaType.GENERIC):
            return
        for item in self._my_search(phrase):
            yield MediaEntry(uri=item["stream_url"], title=item["title"],
                             artist=item["artist"], image=item["thumbnail"],
                             media_type=MediaType.MUSIC,
                             playback=PlaybackType.AUDIO,
                             skill_id=self.skill_id,
                             match_confidence=item["score"])
```

## Game and interactive skills

A game skill subclasses `OVOSGameSkill`, or `ConversationalGameSkill` for turn-by-turn voice games (`ovos_workshop.skills.game_skill`). OCP routes the session to the skill with `PlaybackType.SKILL`. The daemon then hands control to the skill and streams no URI through a backend.

`SkillPlayerAdapter` (`ovos_media/player/adapters.py`) drives the skill with `ovos.common_play.<skill_id>.<verb>` messages: `play`, `pause`, `resume`, `stop`, `next`, `previous` and `seek`. It emits `ovos.common_play.track.state` with `PLAYING_SKILL` after `play`. The skill can report its position and length with `ovos.common_play.playback_time`. `NowPlaying` holds them, and the position is `None` until the first report.

The player routes a seek to a skill only when the last `ovos.common_play.announce` message of the skill had `can_seek: true`. Otherwise it drops the seek, and speaks `cannot_seek` once per track. `OVOSCommonPlaybackSkill` does not send `can_seek`, so a skill that can seek sends its own announce message with it. The `seek` message carries `seekValue`, an absolute position in milliseconds. When the player gets a relative seek and the position is unknown, the message carries `seconds` instead, and the skill applies the offset itself.

`ConversationalGameSkill` adds converse support. It gives an utterance that no intent of the skill matches to `on_game_command`, and it ends the game after inactivity. Every OVOS skill has intent layers, sets of intents that the skill enables and disables as the game advances. The constructor requires `skill_voc_filename`.

```python
from ovos_workshop.skills.game_skill import ConversationalGameSkill
from ovos_workshop.decorators import layer_intent


class MyGameSkill(ConversationalGameSkill):
    def __init__(self, *args, **kwargs):
        super().__init__(skill_voc_filename="MyGameKeyword", *args, **kwargs)

    def on_play_game(self):
        self.speak_dialog("intro")
        self.intent_layers.activate_layer("main")

    def on_stop_game(self):
        ...

    def on_game_command(self, utterance: str, lang: str):
        ...

    @layer_intent("guess.intent", layer_name="main")
    def handle_guess(self, message):
        ...
```

`ConversationalGameSkill` requires `on_play_game`, `on_stop_game` and `on_game_command`. Game skills register under the `opm.skill` entry-point group, not under an `opm.media.*` group.

## Limits

- The player does not play the featured media of a skill ([#379](https://github.com/OpenVoiceOS/ovos-media/issues/379)).
- While a skill renders a track, the media state stays `LOADING_MEDIA` ([#313](https://github.com/OpenVoiceOS/ovos-media/issues/313)).
- A play of an audio track does not stop a skill that renders its own playback ([#310](https://github.com/OpenVoiceOS/ovos-media/issues/310)).
- A track that a skill renders cannot be liked ([#331](https://github.com/OpenVoiceOS/ovos-media/issues/331)).
- An MPRIS `Seek` on a `can_seek` skill that reports no position jumps to the offset ([#320](https://github.com/OpenVoiceOS/ovos-media/issues/320)).

## Test a skill

[`ovoscope`](https://github.com/OpenVoiceOS/ovoscope) tests OCP skills. `OCPTest` fires an utterance on a `FakeBus` and checks that the `media_list` of the query response holds the expected entries. See `docs/ocp.md` in the `ovoscope` repository. `OCPPlayerHarness` in `ovoscope.media` drives the player state machine. For a provider, use `MediaProviderHarness`.

```python
from ovoscope.ocp import OCPTest

OCPTest(skill_ids=["my-music-skill.openvoiceos"],
        utterance="play jazz",
        expected_media=[{"title": "Jazz Radio"}]).execute()
```

`OCPTest` does not check playback. Test the playback of a `PlaybackType.SKILL` skill with `FakeBus` unit tests.

---
[← Media providers](media-providers.md) · [Home](index.md) · [Queue →](queue.md)
