# The queue (PlayTree)
<!-- agent-hint
covers: how the player stores and walks its queue: nodes, shuffle, repeat, next-track selection, preview and known limits
source: ovos_media/player/tree.py, ovos_media/player/queue.py, ovos_media/player/__init__.py:play_next, ovos_media/player/policy.py:next_track_preview
generated: no
verify: grep -nE '^class (PlayTree|PlayNode|TreeEnd|Repeat|Order)|def (graft|flatten|step|expand|needs_expansion_ahead)|DEFAULT_MAX_DEPTH =' ovos_media/player/tree.py
see: architecture.md
-->

The queue holds the tracks that the player plays and the order in which it plays them. This page describes the tree, the shuffle and repeat rules, how the player picks the next track, and the preview that answers "what is next".

## Example

`PlayTree` is a plain data structure with no bus. This script builds a queue with one nested playlist and walks it:

```python
from ovos_media.player.tree import PlayTree, Repeat, TreeEnd

tree = PlayTree()
tree.graft([
    {"title": "A", "uri": "file:///a.mp3"},
    {"title": "Album", "playlist": [
        {"title": "B1", "uri": "file:///b1.mp3"},
        {"title": "B2", "uri": "file:///b2.mp3"}]},
    {"title": "C", "uri": "file:///c.mp3"},
])
tree.cursor = tree.flatten()[0]
print([leaf.entry["title"] for leaf in tree.flatten()], tree.position(), tree.size())
for _ in range(4):
    nxt = tree.step()
    print("end" if isinstance(nxt, TreeEnd) else nxt.entry["title"])
tree.root.repeat = Repeat.REPEAT
print(tree.step().entry["title"])
```

The nested playlist `Album` is an internal node. Its two tracks appear in the flat list in place, so the list is `A`, `B1`, `B2`, `C` and the cursor starts at position 0. After `C`, a step returns the end marker. With repeat on at the root, the next step wraps to `A`.

## Structure

A `PlayNode` is a leaf or an internal node. A leaf holds one entry: a `MediaEntry` in the player queue, and any dict in a bare `PlayTree`. When a `PluginStream` enters the player queue, also inside a nested playlist, the queue changes it to a `MediaEntry` with the uri `{extractor_id}//{stream}`. The stream extractor resolves that uri when the track plays. The search results are a second `PlayQueue`, so the same change applies there. An internal node holds an ordered list of children and no entry. A dict with a non-empty `playlist` list becomes an internal node. `PlayTree` adds a cursor that points at the active leaf. `PlayQueue` (`ovos_media/player/queue.py`) wraps one tree for the player.

| Concept | Meaning |
| :--- | :--- |
| Flat view | `len`, iteration, indexing and `position` of the queue read the leaves in traversal order. `position` is the index of the tree cursor; the first entry added to an empty queue becomes that cursor. A queue with no nested playlist behaves like a list. |
| `playlist_position`, `playlist_size` | The index of the current leaf and the number of leaves, as the status reply reports them. |
| Depth limit | A playlist nested deeper than 8 levels is dropped with a warning. Its siblings stay. A member that is not a dict is skipped. |
| Copy on add | The tree copies each playlist into its own nodes. A later change to the caller's list does not reach the queue. |
| Empty playlist | It becomes a leaf with no URI. It is not playable and is matched by its title. |
| Failed leaf | A leaf whose URI failed to load. The tree can skip failed leaves. |

A play request or `ovos.common_play.playlist.set` replaces the queue. `ovos.common_play.playlist.queue` appends the entries from `tracks`. `ovos.common_play.playlist.clear` empties the user queue only. The search results of the last request and the current track stay, so `next` can still play a search result.

### The merged queue

`MediaCatalog.search_playlist` holds the search results. `PlayQueue.sort_by_conf` orders them by `match_confidence`, highest first. A playlist among them moves as one unit.

The player does not walk the user queue alone. `OCPMediaPlayer._merged_queue` joins the user queue with the search results of the last play request (the `disambiguation` list). User entries come first. A search result whose URI already appears in the user entries is dropped. A search result that is a playlist, for example an album, joins with its tracks in order. With shuffle on, each of those tracks is a separate pick. When a search result plays, the player adds it to the end of the user queue. With `merge_search` set to `false`, only the user queue counts. [Configuration](configuration.md#playback-behaviour) lists the key.

## Shuffle and repeat

The player flags are policies of the root node.

| Player state | Root node | Effect |
| :--- | :--- | :--- |
| `shuffle` on | `Order.SHUFFLED` | The next track is a random pick. The flat view keeps its order. |
| `LoopState.NONE` | `Repeat.NONE` | The queue ends after the last track, or with shuffle on, after one shuffle round. |
| `LoopState.REPEAT` | `Repeat.REPEAT` | The queue restarts after the last track. |
| `LoopState.REPEAT_TRACK` | none | The player replays the current track. This is a cursor behaviour, not a node policy. |

Bus commands set these flags: `ovos.common_play.shuffle.set`, `.unset` and `.toggle`, and `ovos.common_play.repeat.set`, `.unset` and `.toggle`. `repeat.set` with `{"mode": "track"}` selects `REPEAT_TRACK`. Any other mode, or none, selects `REPEAT`. `repeat.toggle` cycles `NONE`, `REPEAT`, `REPEAT_TRACK` and back to `NONE`. A play request with `"repeat": true` sets `REPEAT`. A reset clears shuffle and repeat.

A random pick (`PlayQueue.select_shuffle`) excludes the current track, every failed URI, and every track that is not the first leaf of a nested playlist in the user queue. The player enters such a playlist at its first leaf and plays it through before the next pick. A shuffle round plays each top-level entry of the queue one time. The queue records each top-level entry that a random pick selects, and the track that plays when the round starts. A random pick excludes the recorded entries. A track that you add during a round plays in that round. The round restarts when the queue is replaced, when shuffle changes, and when the queue ends. When the round is complete and repeat is on, a new round starts. When no candidate remains and repeat is on, the player keeps the current track, or enters the nested playlist of the current track again at its first leaf. When no candidate remains and repeat is off, the queue ends, and `can_next` is false. `previous` with shuffle on also picks at random from the round. At the end of a round it starts the current track again. After the queue ended, `next` or `previous` starts a new round. The track that ended the queue counts as played in that round.

The tree can give each nested node its own order and repeat policy. The bus has no field for it, so nested playlists that arrive over the bus play in order and do not repeat.

## Next-track selection

`play_next` runs on a `next` request and when a track ends with `autoplay` on. The MPRIS and SKILL branches apply to a `next` request only. At a track end the player has already reset the playback type, so a skill track advances through the queue and sends no skill `next`, and an external MPRIS track never advances.

```mermaid
flowchart TD
    A["next request or track end"] --> B{"playback type, next request only"}
    B -->|MPRIS| C["external player manager, or a warning"]
    B -->|SKILL| D["skill next verb"]
    B -->|other| E{"loop state"}
    E -->|REPEAT_TRACK| F{"uri failed before?"}
    F -->|no| G["play the same track again"]
    F -->|yes| H["stop, speak playback_failed"]
    E -->|NONE or REPEAT| I{"shuffle"}
    I -->|on| J{"every track failed?"}
    J -->|yes| H
    J -->|no| K["random pick"]
    K -->|track| L["play the pick"]
    K -->|keep current| G
    K -->|none left| M["stop, speak queue_finished"]
    I -->|off| N["select_next on the merged queue"]
    N -->|track| L
    N -->|all failed with repeat on| H
    N -->|end with repeat off| M
```

With repeat on, `select_next` returns the first track after the last one, unless every track failed since the last successful load. At the end of a queue the player sets `PlayerState.STOPPED` and speaks `queue_finished`. A play request with `"announce_end": false` mutes that dialog.

## Queue states

```mermaid
stateDiagram-v2
    [*] --> Empty
    Empty --> Selected: play request
    Selected --> Selected: next, previous, track end with a next track
    Selected --> Selected: playlist.set, playlist.queue, shuffle, repeat
    Selected --> Exhausted: track end or next with no next track, or every track failed
    Exhausted --> Selected: play request, previous with an earlier track, next with repeat on, previous or next with shuffle on
    Empty --> Empty: playlist.set, playlist.queue
    Selected --> Empty: stop
    Exhausted --> Empty: stop
    Selected --> Empty: mycroft.stop while playing or paused
```

`Exhausted` keeps the tracks and the player stopped. A `previous` request starts playback again when an earlier track exists. A `next` request starts playback again when repeat is on. With shuffle on, `previous` or `next` can start a track again. `playlist.set` and `playlist.queue` on an empty queue fill the user queue and select no track. `stop` runs `reset()`, which clears the queue, the shuffle flag and the repeat flag. `mycroft.stop` does the same only while the player is not stopped, so it does nothing in the `Exhausted` state. `playlist.clear` empties the user queue only (see above).

## Preview

`OCPMediaPlayer.next_track_preview` answers "what plays next" without a change to the queue and without a random draw. The status reply carries the result as `next_track` (one entry or `null`) and `next_track_hint`.

| Condition | `next_track` | `next_track_hint` |
| :--- | :--- | :--- |
| Playback type is `MPRIS` or `SKILL` | `null` | `"external"` |
| Nothing has loaded | `null` | `null` |
| Loop state is `REPEAT_TRACK` | the current track | `null` |
| Shuffle is on | `null` | `"shuffle"` |
| Otherwise | the next merged entry, or the first with repeat on and the current entry last | `null` |
| The queue has ended | `null` | `null` |

The voice intent "what's next" reads these two fields. The player republishes the status snapshot after every command, so a status query never waits behind a playback command.

## Known limits

- The player does not load the next track before the current one ends. The tree has the query `needs_expansion_ahead` and the method `PlayNode.expand`, but no player code calls them, and no wire shape carries a lazy handle. [Issue 253](https://github.com/OpenVoiceOS/ovos-media/issues/253) tracks the preload window and the lazy expansion.
- Collection names match English synonyms only. [Issue 246](https://github.com/OpenVoiceOS/ovos-media/issues/246) tracks this.
- `next` on the last track reports `STOPPED`, but the track keeps playing ([#333](https://github.com/OpenVoiceOS/ovos-media/issues/333)).
- `next` plays the current track again when repeat-track is on ([#346](https://github.com/OpenVoiceOS/ovos-media/issues/346)).
- A queue that `playlist.set` puts in place during a track does not play after that track ([#347](https://github.com/OpenVoiceOS/ovos-media/issues/347)).
- A play request that starts with an album drops the tracks after the album ([#325](https://github.com/OpenVoiceOS/ovos-media/issues/325)).
- When one URI is in the queue two times, `playlist_position` reports the first copy ([#329](https://github.com/OpenVoiceOS/ovos-media/issues/329)). A play of a queued URI with other metadata adds a second entry ([#308](https://github.com/OpenVoiceOS/ovos-media/issues/308)).

---
[← OCP skills](ocp-skills.md) · [Home](index.md) · [Architecture →](architecture.md)
