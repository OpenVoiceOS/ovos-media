"""The END_OF_MEDIA that a stop causes must not advance a later play.

A stop emits END_OF_MEDIA. When a play command runs between the stop and
the handler of that message, the play clears the stop flag. The message carries the
mark of its own play, so the handler leaves the new track alone (issue #285).
"""
import threading
import unittest

from ovos_bus_client.message import Message
from ovos_utils.fakebus import FakeBus
from ovos_utils.ocp import MediaEntry, MediaState, PlaybackType, PlayerState

from ovos_media.bus.api import OCPBusApi
from ovos_media.media_backends.base import PLAY_CONTEXT_KEY
from ovos_media.player import OCPMediaPlayer
from ovos_media.player.dispatcher import Dispatcher

MEDIA_STATE = "ovos.common_play.media.state"


def _track(uri, title):
    return MediaEntry(uri=uri, title=title, playback=PlaybackType.AUDIO)


class _StubBackend:
    """v2 backend that loads anything and reports nothing on its own."""

    is_remote = False

    def __init__(self, bus, name="stub"):
        self.bus = bus
        self.name = name
        self.aliases = [name]
        self.loaded = []
        self._playing = False

    def supported_uris(self):
        return ["http", "https", "file"]

    def bind_event_reporter(self, reporter):
        self._reporter = reporter

    def load_track(self, uri, metadata=None):
        self.loaded.append(uri)
        self._playing = True
        return True

    def play(self):
        pass

    def stop(self):
        was = self._playing
        self._playing = False
        return was

    def shutdown(self):
        pass


class _StopEndTest(unittest.TestCase):
    """A real player, media service and bus edge on a real worker thread."""

    def setUp(self):
        self.bus = FakeBus()
        self.player = OCPMediaPlayer(self.bus, config={})
        self.player.now_playing.extract_stream = lambda **kwargs: None
        self.player.dispatcher.shutdown()
        self.player.dispatcher = Dispatcher(immediate=False)
        self.player.dispatcher.post_hook = self.player.publish_snapshot
        self.player.bus_api.shutdown()
        self.player.bus_api = OCPBusApi(self.bus, player=self.player)

        self.backend = _StubBackend(self.bus)
        self.player.audio_service.services = [self.backend]
        self.player.audio_service.current = self.backend

        self.a = _track("http://example.com/a.mp3", "A")
        self.b = _track("http://example.com/b.mp3", "B")
        self.c = _track("http://example.com/c.mp3", "C")

        self.sent = []
        self.bus.on("message", lambda m: self.sent.append(Message.deserialize(m)))
        self.play_next_calls = []
        original = self.player.play_next
        self.player.play_next = \
            lambda *a, **kw: (self.play_next_calls.append(1), original(*a, **kw))[1]

    def tearDown(self):
        self.player.shutdown()

    def drain(self, fn=None):
        self.player.dispatcher.call(fn or (lambda: None), timeout=10)
        self.assertTrue(self.player.dispatcher.settle(timeout=10),
                        "the player never went idle")

    def start(self, entries):
        """Play the first of *entries*, then pass the one-second stop guard."""
        self.bus.emit(Message("ovos.common_play.play",
                              {"media": entries[0].as_dict,
                               "playlist": [e.as_dict for e in entries]}))
        self.drain()
        self.assertEqual(self.backend.loaded, [entries[0].uri])
        self.player.audio_service.play_start_time = 0
        self.sent.clear()

    def stop_then_play(self, media, playlist):
        """Queue a stop and a play back to back while the worker is busy,
        so that the stop's END_OF_MEDIA lands behind the play."""
        block = threading.Event()
        self.player.dispatcher.submit(lambda: block.wait(5))
        self.bus.emit(Message("ovos.common_play.stop"))
        self.bus.emit(Message("ovos.common_play.play",
                              {"media": media.as_dict,
                               "playlist": [e.as_dict for e in playlist]}))
        block.set()
        self.drain()

    def marked(self):
        return [m for m in self.sent if PLAY_CONTEXT_KEY in m.context]


class TestPlayAfterStop(_StopEndTest):

    def test_stop_end_does_not_advance_past_a_later_play(self):
        self.start([self.a, self.b, self.c])
        self.stop_then_play(self.b, [self.a, self.b, self.c])

        self.assertEqual(self.player.now_playing.uri, self.b.uri)
        self.assertEqual(self.backend.loaded, [self.a.uri, self.b.uri])
        self.assertEqual(self.play_next_calls, [])
        self.assertEqual(self.player.playlist.position, 1)
        self.assertEqual(self.player.state, PlayerState.PLAYING)

    def test_stop_end_does_not_reset_a_single_later_track(self):
        self.start([self.a])
        self.stop_then_play(self.b, [self.b])

        self.assertEqual(self.player.now_playing.uri, self.b.uri)
        self.assertEqual(self.player.now_playing.title, "B")
        self.assertEqual(self.backend.loaded, [self.a.uri, self.b.uri])
        self.assertEqual(self.play_next_calls, [])
        self.assertEqual(self.player.state, PlayerState.PLAYING)

    def test_marker_does_not_spread_past_the_stop_end(self):
        self.start([self.a, self.b, self.c])
        play_message = self.player._play_message
        first = self.player._play_mark
        self.stop_then_play(self.b, [self.a, self.b, self.c])

        marked = self.marked()
        self.assertEqual({m.msg_type for m in marked}, {MEDIA_STATE})
        ends = [m for m in marked
                if m.data == {"state": MediaState.END_OF_MEDIA}]
        self.assertEqual([m.context[PLAY_CONTEXT_KEY] for m in ends], [first])
        self.assertNotIn(PLAY_CONTEXT_KEY, play_message.context)
        self.assertNotIn(PLAY_CONTEXT_KEY, self.player._play_message.context)


class TestStopAlone(_StopEndTest):

    def test_stop_without_play_stops_and_does_not_advance(self):
        self.start([self.a, self.b, self.c])
        play_message = self.player._play_message
        handled = []
        original = self.player.handle_player_media_update
        self.player.handle_player_media_update = \
            lambda m: (handled.append(m), original(m))[1]
        # rebuild the edge so it calls the wrapped handler
        self.player.bus_api.shutdown()
        self.player.bus_api = OCPBusApi(self.bus, player=self.player)

        self.bus.emit(Message("ovos.common_play.stop"))
        self.drain()

        self.assertEqual(self.player.state, PlayerState.STOPPED)
        self.assertEqual(self.backend.loaded, [self.a.uri])
        self.assertEqual(self.play_next_calls, [])
        marked = self.marked()
        self.assertEqual([(m.msg_type, m.data) for m in marked],
                         [(MEDIA_STATE, {"state": MediaState.END_OF_MEDIA}),
                          (MEDIA_STATE, {"state": MediaState.NO_MEDIA})])
        self.assertNotIn(PLAY_CONTEXT_KEY, play_message.context)
        # the handler pops the key, so a message derived from it is clean
        ends = [m for m in handled
                if m.data.get("state") == MediaState.END_OF_MEDIA]
        self.assertEqual(len(ends), 1)
        self.assertNotIn(PLAY_CONTEXT_KEY, ends[0].context)


class TestUnmarkedEnd(_StopEndTest):

    def test_natural_end_advances(self):
        self.start([self.a, self.b, self.c])
        self.bus.emit(Message(MEDIA_STATE, {"state": MediaState.END_OF_MEDIA}))
        self.drain()

        self.assertEqual(self.player.now_playing.uri, self.b.uri)
        self.assertEqual(self.backend.loaded, [self.a.uri, self.b.uri])
        self.assertEqual(len(self.play_next_calls), 1)

    def test_unmarked_end_with_stop_flag_does_not_advance(self):
        self.start([self.a, self.b, self.c])
        self.drain(self.player._mark_stop_requested)
        self.bus.emit(Message(MEDIA_STATE, {"state": MediaState.END_OF_MEDIA}))
        self.drain()

        self.assertEqual(self.backend.loaded, [self.a.uri])
        self.assertEqual(self.play_next_calls, [])
        self.assertEqual(self.player.media_state, MediaState.END_OF_MEDIA)


if __name__ == "__main__":
    unittest.main()
