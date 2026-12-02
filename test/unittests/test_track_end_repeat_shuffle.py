"""Repeat-track and shuffle after a NATURAL end of media.

Every test reports END_OF_MEDIA on the bus, as a backend does in production,
and records which track play() is asked to load. The end-of-media reset empties
now_playing before the advance runs, so the advance must use the entry captured
before the reset.
"""
import random
import time
import unittest
from unittest.mock import patch

from ovos_bus_client.message import Message
from ovos_utils.ocp import LoopState, MediaState, PlaybackType, PlayerState

from test_end_of_track_handling import _make_player, _load, _track

A = "http://example.com/a.mp3"
B = "http://example.com/b.mp3"


def _wait(cond, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end and not cond():
        time.sleep(0.01)
    time.sleep(0.05)


class TestTrackEnd(unittest.TestCase):

    def _setup(self, uris=(A, B), shuffle=False, loop=LoopState.NONE):
        player = _make_player()
        self.addCleanup(player.shutdown)
        tracks = [_track(u, u[-5]) for u in uris]
        _load(player, tracks)
        player.shuffle = shuffle
        player.loop_state = loop
        player.set_player_state(PlayerState.PLAYING)
        player.media_state = MediaState.BUFFERED_MEDIA
        loaded = []
        player.play = lambda: loaded.append(player.now_playing.uri)
        return player, loaded

    def _end(self, player, loaded):
        player.bus.emit(Message("ovos.common_play.media.state",
                                {"state": MediaState.END_OF_MEDIA}))
        _wait(lambda: loaded or player.state == PlayerState.STOPPED)

    def test_repeat_track_natural_end_replays(self):
        player, loaded = self._setup(loop=LoopState.REPEAT_TRACK)
        self._end(player, loaded)
        self.assertEqual(loaded, [A])
        self.assertEqual(player.now_playing.uri, A)

    def test_repeat_track_voice_next_replays(self):
        player, loaded = self._setup(loop=LoopState.REPEAT_TRACK)
        player.bus.emit(Message("ovos.common_play.next"))
        _wait(lambda: loaded)
        self.assertEqual(loaded, [A])

    def test_repeat_track_failed_track_stops(self):
        player, loaded = self._setup(loop=LoopState.REPEAT_TRACK)
        player._failed_uris.add(A)
        self._end(player, loaded)
        self.assertEqual(loaded, [])
        self.assertEqual(player.state, PlayerState.STOPPED)

    def test_shuffle_natural_end_never_replays_finished_track(self):
        for seed in range(30):
            random.seed(seed)
            player, loaded = self._setup(shuffle=True)
            self._end(player, loaded)
            self.assertEqual(loaded, [B], f"seed {seed}")
            player.shutdown()

    def test_shuffle_repeat_single_track_replays(self):
        player, loaded = self._setup(uris=(A,), shuffle=True,
                                     loop=LoopState.REPEAT)
        self._end(player, loaded)
        self.assertEqual(loaded, [A])

    def test_shuffle_no_repeat_single_track_stops(self):
        player, loaded = self._setup(uris=(A,), shuffle=True)
        self._end(player, loaded)
        self.assertEqual(loaded, [])
        self.assertEqual(player.state, PlayerState.STOPPED)


if __name__ == "__main__":
    unittest.main()
