"""The search results are a PlayQueue: the tracks of a playlist candidate
play, and the candidate itself keeps its nesting on the wire."""
import json
import subprocess
import sys
import unittest
from unittest.mock import patch

from ovos_utils.fakebus import FakeBus
from ovos_utils.ocp import MediaEntry, PlaybackType, Playlist, PluginStream

from ovos_media.catalog import MediaCatalog
from ovos_media.player import queue
from ovos_media.player.tree import PlayNode


def _entry(uri, conf=0) -> MediaEntry:
    return MediaEntry(uri=uri, title=uri, playback=PlaybackType.AUDIO,
                      match_confidence=conf)


def _buffer(*entries):
    search = MediaCatalog(FakeBus(), likes=None).search_playlist
    search.replace(entries)
    return search


class TestCandidates(unittest.TestCase):

    def test_flat_results_keep_the_media_entry_shape(self):
        a, b = _entry("a"), _entry("b")
        self.assertEqual(_buffer(a, b).candidates, [a.as_dict, b.as_dict])

    def test_nesting_is_kept_at_every_level(self):
        search = _buffer({"title": "Box", "playlist": [
            _entry("a").as_dict,
            {"title": "Disc", "playlist": [_entry("b").as_dict]}]})
        box, = search.candidates
        self.assertEqual(box["title"], "Box")
        self.assertNotIn("uri", box)
        self.assertEqual(box["playlist"][0]["uri"], "a")
        self.assertEqual(box["playlist"][1]["title"], "Disc")
        self.assertEqual(box["playlist"][1]["playlist"][0]["uri"], "b")

    def test_playlist_fields_reach_the_wire(self):
        fields = {"title": "T", "artist": "Band", "image": "i.png",
                  "match_confidence": 80, "skill_id": "a.skill",
                  "skill_icon": "s.png"}
        candidate, = _buffer({**fields, "playlist": [_entry("a").as_dict]}).candidates
        self.assertEqual({k: candidate[k] for k in fields}, fields)
        self.assertEqual(json.loads(json.dumps(candidate)), candidate)

    def test_plugin_stream_in_a_playlist_is_a_media_entry(self):
        stream = PluginStream(stream="xyz", extractor_id="fake", title="p",
                              playback=PlaybackType.AUDIO)
        album = Playlist(title="Album")
        album.append(stream)
        search = _buffer(stream, album)
        self.assertEqual(search.candidates[0]["uri"], "fake//xyz")
        self.assertEqual(search.candidates[1]["playlist"][0]["uri"], "fake//xyz")
        self.assertEqual([e.uri for e in search.entries], ["fake//xyz"] * 2)

    def test_empty_playlist_is_no_candidate(self):
        self.assertEqual(_buffer(Playlist(title="empty")).candidates, [])


class TestSortByConf(unittest.TestCase):

    def test_playlist_moves_as_one_unit_and_keeps_its_order(self):
        search = _buffer(
            _entry("low", 10),
            {"title": "Album", "match_confidence": 50, "playlist": [
                _entry("a1", 1).as_dict, _entry("a2", 99).as_dict]},
            _entry("high", 90))
        # the flat view is read, thus cached, before the sort
        self.assertEqual([e.uri for e in search], ["low", "a1", "a2", "high"])
        search.sort_by_conf()
        self.assertEqual([e.uri for e in search], ["high", "a1", "a2", "low"])
        self.assertEqual([c["title"] for c in search.candidates],
                         ["high", "Album", "low"])

    def test_equal_confidence_keeps_the_order_sent(self):
        search = _buffer(_entry("a", 5), _entry("b", 5), _entry("c", 9))
        search.sort_by_conf()
        self.assertEqual([e.uri for e in search], ["c", "a", "b"])


class TestChangeDuringRead(unittest.TestCase):
    """MPRIS getters read the flat view outside the dispatcher thread. A
    change in the middle of a read must not leave the old view cached."""

    def test_replace_during_the_walk(self):
        search = _buffer(_entry("old"))
        search.root.changed()  # the next read walks the tree
        walk, pending = queue._walk, ["new"]

        def replace_after_walk(node, out):
            walk(node, out)
            if pending:
                search.replace([_entry(pending.pop())])

        with patch.object(queue, "_walk", replace_after_walk):
            search.leaves()
        self.assertEqual([e.uri for e in search], ["new"])

    def test_read_when_a_new_version_is_announced(self):
        search = _buffer(_entry("a"))
        changed = PlayNode.changed

        def read_after_change(node):
            changed(node)
            search.leaves()

        with patch.object(PlayNode, "changed", read_after_change):
            search.add_entry(_entry("b"))
        self.assertEqual([e.uri for e in search], ["a", "b"])


class TestImport(unittest.TestCase):

    def test_catalog_imports_before_the_player(self):
        """The catalog uses PlayQueue and the player imports the catalog."""
        subprocess.run([sys.executable, "-c", "import ovos_media.catalog"],
                       check=True, timeout=60)


if __name__ == "__main__":
    unittest.main()
