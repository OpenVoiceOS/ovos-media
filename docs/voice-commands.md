# Voice commands
<!-- agent-hint
covers: the voice intents of the daemon, what they answer, the seek amount, and the languages
source: ovos_media/skill.py, ovos_media/locale/, ovos_media/catalog/keywords.py, ovos_media/player/handlers.py:handle_like
generated: no
verify: python3 docs/check_examples.py
see: configuration.md
-->

The daemon loads one voice skill, `OCPVoiceSkill` (`ovos_media/skill.py`), with the skill id `ovos.common_play.favorites`. It answers questions about the current track and changes the player. A "play ..." request is not one of its intents: the OCP pipeline handles it.

## Intents

| Intent file | You say (en-US) | Dansk (da-DK) | It answers (en-US) |
| :--- | :--- | :--- | :--- |
| `what_song.intent` | what song is this | hvilken sang er det her | this is {title} by {artist} |
| `what_album.intent` | what album is this | hvilket album er det her | this is from the album {album} |
| `what_artist.intent` | who sings this | hvem synger det her | this is {artist} |
| `what_next.intent` | what's next | hvad er det næste | up next is {title} by {artist} |
| `what_shuffle.intent` | is shuffle on | er bland slået til | yes, shuffle is on |
| `shuffle_on.intent` | turn on shuffle | tænd for bland | shuffle is on |
| `shuffle_off.intent` | turn off shuffle | sluk for bland | shuffle is off |
| `repeat_on.intent` | put it on repeat | sæt den på gentag | repeat is on |
| `repeat_off.intent` | turn off repeat | sluk for gentag | repeat is off |
| `repeat_track.intent` | repeat this song | gentag denne sang | okay, repeating this track |
| `like.intent` | I like this song | jeg kan lide denne sang | |
| `unlike.intent` | unlike this track | synes ikke om dette nummer | |
| `seek_forward.intent` | skip forward 30 seconds | spol 30 sekunder frem | |
| `seek_backward.intent` | skip back 30 seconds | spol 30 sekunder tilbage | |

Each dialog file holds more than one sentence, and the skill speaks one of them. The table shows the first.

The intents with an empty answer say nothing when they succeed. The player plays an acknowledge sound for a like, and for an unlike of a track that is in the liked songs. An unlike of any other track gives no sound and no answer. With no track to like, it speaks `nothing_playing`. It speaks `cannot_seek` when the track is a web view, an external MPRIS player, or a skill that does not declare `can_seek`. For a web view or a skill, it speaks it once per track. For an external MPRIS player, it speaks it once, and a new track of the same player does not make it speak again. When the backend of an audio or video track cannot seek, the request does nothing and the skill says nothing.

The answer depends on the player state. For example, "what song is this" answers `nothing is playing right now` when the player is stopped with no track.

## Sessions

The question intents answer on every session. Each control intent sends its request with the session of the utterance, and the player that accepts that session acts on it. Shuffle and repeat speak their confirmation in every case. Like, unlike and seek speak nothing when they succeed. [Voice intents](sessions.md#voice-intents) has the details and the causes of a confirmation with no effect.

## Seek amount

The seek amount is the first length of time in the utterance, which chronologia reads in the language of the session: "a minute and a half" seeks 90 seconds and "to minutter" seeks 120. A whole number without a unit counts seconds. An utterance without an amount seeks 10 seconds, and so does a length below one second. The intent sets the direction, so "go back minus 30 seconds" moves back. A fraction counts only as part of a length: "half a minute" seeks 30 seconds, and "the second half" seeks the default 10 seconds.

Some requests give a length that the user did not ask for, for example "the next minute" ([#384](https://github.com/OpenVoiceOS/ovos-media/issues/384)).

## Play liked songs and history

The skill also answers the search of the OCP pipeline for the liked songs, for a liked song by its title, and for the play history. The words for the collections are English only ([#246](https://github.com/OpenVoiceOS/ovos-media/issues/246)), for example `liked songs`, `recently played` and `most played`. The match needs the `ner` extra, `ahocorasick_ner`. See [Getting started](getting-started.md#runtime-dependencies).

## Languages

`ls ovos_media/locale` prints the languages of the intents and the dialogs.

| Language | Intents and dialogs |
| :--- | :--- |
| pt-PT | not supported |
| pt-BR | not supported |
| es-CO | not supported |
| fr-FR | not supported |
| it-IT | not supported |
| de-DE | not supported |
| nl-NL | not supported |
| da-DK | supported |
| kab | not supported |
| hi-IN | not supported |
| bn-IN | not supported |
| mwr | not supported |
| en-US | supported |

---
[← Getting started](getting-started.md) · [Home](index.md) · [Configuration →](configuration.md)
