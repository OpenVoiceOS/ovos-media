# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#    http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""End-to-end tests for the legacy topic 'ovos.common_play.search.populate',
driven through a real OCPMediaPlayer on a FakeBus (OCPPlayerHarness).

The OCP pipeline plays the best result, then sends every result in a
second message. The harness mocks the catalog, so each test gives it an
empty real Playlist, as a live daemon has.
"""
import unittest

import pytest
from ovos_bus_client.message import Message
from ovos_bus_client.session import Session
from ovos_utils.ocp import MediaEntry, PlaybackType, Playlist

from ovos_plugin_manager.templates.media import AudioPlayerBackend
from ovoscope.media import OCPPlayerHarness

from ovos_media.catalog import MediaCatalog

A = "http://example.com/a.mp3"
B = "http://example.com/b.mp3"
C = "http://example.com/c.mp3"
D = "http://example.com/d.mp3"


class _RecordingBackend(AudioPlayerBackend):
    """A v2 player that records each uri it loads."""

    def __init__(self, bus):
        super().__init__(config={}, bus=bus)
        self.loaded = []

    def supported_uris(self):
        return ["http"]

    def load_track(self, uri, metadata=None):
        self.loaded.append(uri)
        return True

    def play(self):
        pass

    def pause(self):
        pass

    def resume(self):
        pass

    def _stop(self):
        return True


def _entry(uri: str, conf: int) -> dict:
    return MediaEntry(uri=uri, playback=PlaybackType.AUDIO, title=uri,
                      match_confidence=conf).as_dict


def _settle(h: OCPPlayerHarness) -> None:
    assert h.player.dispatcher.settle(), "dispatcher did not settle"


def _emit(h: OCPPlayerHarness, msg_type: str, data: dict,
          context: dict = None) -> None:
    h.bus.emit(Message(msg_type, data, context or {}))
    _settle(h)


def _play(h: OCPPlayerHarness, best: dict, **extra) -> None:
    _emit(h, "ovos.common_play.play",
          {"media": best, "playlist": [best], **extra})


def _populate(h: OCPPlayerHarness, tracks: list, context: dict = None,
              **flags) -> None:
    _emit(h, "ovos.common_play.search.populate",
          {"playlist": tracks, **flags}, context)


def _search_uris(h: OCPPlayerHarness) -> list:
    replies = []
    h.bus.on("ovos.common_play.disambiguation.response", replies.append)
    h.bus.emit(Message("ovos.common_play.disambiguation"))
    assert len(replies) == 1
    return [e["uri"] for e in replies[0].data["entries"]]


def _voice_search(h: OCPPlayerHarness) -> None:
    """The two messages of the OCP pipeline for three results, best first
    in the play message, then all three in confidence-unrelated order."""
    a, b, c = _entry(A, 90), _entry(B, 40), _entry(C, 70)
    _play(h, a, disambiguation=[])
    _populate(h, [a, b, c], replace=True, sort_by_conf=False)


class _Base(unittest.TestCase):
    def setUp(self):
        self.h = OCPPlayerHarness(backend_factory=_RecordingBackend).__enter__()
        self.addCleanup(self.h.__exit__, None, None, None)
        self.h.player.media.search_playlist = Playlist()


class TestVoiceSearch(_Base):

    def test_search_results_reach_the_list_and_next_plays_the_second(self):
        h = self.h
        _voice_search(h)
        self.assertEqual(_search_uris(h), [A, B, C])
        self.assertEqual(h.backend.loaded, [A])
        _emit(h, "ovos.common_play.next", {})
        self.assertEqual(h.backend.loaded, [A, B])

    def test_merge_search_off_next_does_not_reach_the_results(self):
        h = self.h
        h.player.ocp_config["merge_search"] = False
        _voice_search(h)
        _emit(h, "ovos.common_play.next", {})
        self.assertEqual(h.backend.loaded, [A])


class TestPopulateFlags(_Base):

    def test_no_replace_appends_and_sort_orders_by_confidence(self):
        h = self.h
        _populate(h, [_entry(A, 10), _entry(B, 50)], replace=True,
                  sort_by_conf=False)
        _populate(h, [_entry(C, 90), _entry(D, 30)])
        self.assertEqual(_search_uris(h), [C, B, D, A])

    def test_no_replace_no_sort_keeps_order_sent(self):
        h = self.h
        _populate(h, [_entry(A, 10)], replace=True)
        _populate(h, [_entry(C, 90), _entry(B, 50)], sort_by_conf=False)
        self.assertEqual(_search_uris(h), [A, C, B])

    def test_replace_with_empty_playlist_clears(self):
        h = self.h
        _voice_search(h)
        _populate(h, [], replace=True)
        self.assertEqual(_search_uris(h), [])


class TestPopulateGateAndShape(_Base):

    def test_other_session_changes_nothing(self):
        h = self.h
        _voice_search(h)
        satellite = {"session": Session("satellite").serialize()}
        _populate(h, [_entry(D, 99)], context=satellite, replace=True)
        self.assertEqual(_search_uris(h), [A, B, C])

    def test_malformed_payload_changes_nothing(self):
        h = self.h
        _voice_search(h)
        _emit(h, "ovos.common_play.search.populate", {"replace": True})
        _populate(h, "not a list", replace=True)
        _populate(h, {"uri": D}, replace=True)
        self.assertEqual(_search_uris(h), [A, B, C])


class TestEmptyDisambiguation(_Base):

    def test_empty_disambiguation_defaults_to_playlist_then_populate_replaces(self):
        h = self.h
        best = _entry(A, 90)
        _play(h, best, disambiguation=[])
        self.assertEqual(_search_uris(h), [A])
        _populate(h, [_entry(B, 40), _entry(C, 70)], replace=True)
        self.assertEqual(_search_uris(h), [C, B])


class TestPlaylistCandidate(unittest.TestCase):
    """OCP-1 §4.4.2: a candidate that is itself a playlist keeps its nesting
    in the disambiguation answer. `next` plays its tracks in order."""

    def setUp(self):
        self.h = OCPPlayerHarness(backend_factory=_RecordingBackend).__enter__()
        self.addCleanup(self.h.__exit__, None, None, None)
        self.h.player.media.search_playlist = \
            MediaCatalog(self.h.bus, likes=None).search_playlist
        self.album = {"title": "Album", "artist": "Band",
                      "match_confidence": 80,
                      "playlist": [_entry(B, 10), _entry(C, 20)]}
        best = _entry(A, 90)
        _play(self.h, best, disambiguation=[_entry(D, 70), self.album, best])

    @pytest.mark.xfail(strict=True, reason="ovos-media#355")
    def test_answer_keeps_the_playlist_and_its_match_order(self):
        replies = []
        self.h.bus.on("ovos.common_play.disambiguation.response", replies.append)
        self.h.bus.emit(Message("ovos.common_play.disambiguation"))
        entries = replies[0].data["entries"]
        self.assertEqual([e["title"] for e in entries], [A, "Album", D])
        self.assertEqual(entries[1]["artist"], "Band")
        self.assertEqual([e["uri"] for e in entries[1]["playlist"]], [B, C])

    @pytest.mark.xfail(strict=True, reason="ovos-media#355")
    def test_next_plays_the_tracks_of_the_playlist(self):
        for _ in range(3):
            _emit(self.h, "ovos.common_play.next", {})
        self.assertEqual(self.h.backend.loaded, [A, B, C, D])


if __name__ == "__main__":
    unittest.main()
