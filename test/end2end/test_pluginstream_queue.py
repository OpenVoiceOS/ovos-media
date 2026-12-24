"""A PluginStream in a play request plays through the real player.

The queue converts each PluginStream to a MediaEntry whose uri is
``{extractor_id}//{stream}``; the stream extractor resolves that uri at
play time.
"""
import threading
import unittest

from ovos_bus_client.message import Message
from ovos_utils.ocp import (MediaEntry, PlaybackType, PlayerState,
                             PluginStream)
from ovoscope.media import OCPPlayerHarness

from ovos_media.player.queue import PlayQueue


class FakeExtractor:
    """Resolves ``fake//<id>`` to an http uri; any other uri comes back raw,
    as the real StreamHandler does when no plugin claims it."""

    def extract_stream(self, uri, video=True):
        if uri.startswith("fake//"):
            return {"uri": "http://resolved.example/" + uri[len("fake//"):]}
        return {"uri": uri}


ENTRY = MediaEntry(uri="http://example.com/a.mp3", title="a",
                   playback=PlaybackType.AUDIO)
STREAM = PluginStream(stream="xyz", extractor_id="fake", title="p",
                      playback=PlaybackType.AUDIO)


def _play(h, media, playlist, disambiguation=None):
    data = {"media": media.as_dict, "playlist": playlist}
    if disambiguation is not None:
        data["disambiguation"] = disambiguation
    h.bus.emit(Message("ovos.common_play.play", data))


def _sent(h):
    """The uris that the player sent to the audio service, in order."""
    return [c.args[0] for c in h.player.audio_service.play.call_args_list]


def _harness():
    h = OCPPlayerHarness()
    h.__enter__()
    h.player.now_playing.stream_xtract = FakeExtractor()
    # the harness mocks the catalog; search results need a real PlayQueue
    h.player.media.search_playlist = PlayQueue()
    return h


class TestPluginStreamInQueue(unittest.TestCase):

    def setUp(self):
        self.h = _harness()

    def tearDown(self):
        self.h.__exit__(None, None, None)

    def test_playlist_member_plays_after_first_track(self):
        _play(self.h, ENTRY, [ENTRY.as_dict, STREAM.as_dict])
        self.h.assert_player_state(PlayerState.PLAYING)
        self.h.assert_now_playing_uri("http://example.com/a.mp3")
        self.h.simulate_track_end()
        self.h.assert_now_playing_uri("http://resolved.example/xyz")
        self.assertEqual(self.h.player.now_playing.original_uri, "fake//xyz")
        self.assertEqual(self.h.player.playlist.position, 1)
        self.assertEqual(_sent(self.h), ["http://example.com/a.mp3",
                                         "http://resolved.example/xyz"])

    def test_track_is_the_plugin_stream(self):
        _play(self.h, STREAM, [ENTRY.as_dict, STREAM.as_dict])
        self.h.assert_now_playing_uri("http://resolved.example/xyz")
        self.assertEqual(_sent(self.h), ["http://resolved.example/xyz"])
        self.assertEqual(self.h.player.track_history,
                         {"http://resolved.example/xyz": 1})
        self.assertEqual(self.h.player.playlist.position, 1)
        self.assertEqual([e.uri for e in self.h.player.playlist],
                         ["http://example.com/a.mp3", "fake//xyz"])

    def test_nested_playlist_member(self):
        nested = {"title": "inner", "playlist": [STREAM.as_dict]}
        _play(self.h, ENTRY, [ENTRY.as_dict, nested])
        self.h.simulate_track_end()
        self.h.assert_now_playing_uri("http://resolved.example/xyz")
        self.assertEqual(self.h.player.playlist.position, 1)
        self.assertEqual(_sent(self.h), ["http://example.com/a.mp3",
                                         "http://resolved.example/xyz"])

    def test_search_result_plays_after_the_playlist(self):
        _play(self.h, ENTRY, [ENTRY.as_dict], disambiguation=[STREAM.as_dict])
        self.h.next_track()
        self.h.assert_now_playing_uri("http://resolved.example/xyz")
        self.assertEqual(_sent(self.h), ["http://example.com/a.mp3",
                                         "http://resolved.example/xyz"])

    def _play_missing(self):
        sounds = []
        self.h.bus.on("mycroft.audio.play_sound",
                      lambda m: sounds.append(m.data["uri"]))
        missing = PluginStream(stream="xyz", extractor_id="missing",
                               title="m", playback=PlaybackType.AUDIO)
        _play(self.h, missing, [missing.as_dict, ENTRY.as_dict])
        return sounds

    def _dialogs(self):
        return [c.args[0] for c in self.h.player.media.notify_dialog.call_args_list
                if c.args[0] == "track_failed"]

    def test_missing_extractor_with_autoplay_off_stops(self):
        self.h.player.ocp_config["autoplay"] = False
        sounds = self._play_missing()
        self.assertTrue(self.h.player.dispatcher.settle(timeout=10))
        self.assertEqual(self._dialogs(), ["track_failed"])
        self.h.assert_player_state(PlayerState.STOPPED)
        self.assertEqual(sounds, [])
        self.assertEqual(_sent(self.h), [])
        self.assertEqual(self.h.player.track_history, {})
        self.assertEqual([leaf.failed for leaf in self.h.player.playlist.leaves()],
                         [False, False])
        self.assertEqual(self.h.player.dispatcher.pending, 0)

    def test_missing_extractor_with_autoplay_on_plays_the_next_track(self):
        self.h.player.ocp_config["autoplay"] = True
        self.h.player.invalid_stream_delay = 0.01
        started = threading.Event()
        self.h.player.audio_service.play.side_effect = \
            lambda *a, **k: started.set()
        sounds = self._play_missing()
        self.assertTrue(started.wait(10))
        self.assertTrue(self.h.player.dispatcher.settle(timeout=10))
        self.assertEqual(sounds, ["snd/error.mp3"])
        self.assertEqual(self._dialogs(), ["track_failed"])
        self.assertEqual(_sent(self.h), ["http://example.com/a.mp3"])
        self.assertEqual([leaf.failed for leaf in self.h.player.playlist.leaves()],
                         [True, False])
        self.h.assert_now_playing_uri("http://example.com/a.mp3")

if __name__ == "__main__":
    unittest.main()
