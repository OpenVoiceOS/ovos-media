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
from ovos_utils.ocp import (LoopState, MediaState, PlaybackType, PlayerState,
                             Playlist)

from test_end_of_track_handling import _make_player, _load, _track

A = "http://example.com/a.mp3"
B = "http://example.com/b.mp3"
C = "http://example.com/c.mp3"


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


class TestNestedShuffle(unittest.TestCase):
    """Shuffle over a queue that holds a nested playlist (an album)."""

    def _start(self, loop, media=A, queue=None):
        player = _make_player()
        self.addCleanup(player.shutdown)
        album = Playlist(title="album")
        for u in (A, B, C):
            album.add_entry(_track(u, u[-5]))
        player.shuffle = True
        player.loop_state = loop
        loaded, dialogs = [], []

        def play():
            loaded.append(player.now_playing.uri)
            player.set_player_state(PlayerState.PLAYING)
            player.media_state = MediaState.BUFFERED_MEDIA

        player.play = play
        player._notify_dialog = lambda d, data=None: dialogs.append(d)
        if queue is None:
            player.bus.emit(Message("ovos.common_play.play", {
                "media": _track(media, media[-5]).as_dict,
                "playlist": [album.as_dict]}))
            _wait(lambda: loaded)
        else:
            queue(player, album)
        return player, loaded, dialogs

    def _advance(self, player, loaded, voice, steps):
        for _ in range(steps):
            if player.state != PlayerState.PLAYING:
                break
            n = len(loaded)
            if voice:
                player.bus.emit(Message("ovos.common_play.next"))
            else:
                player.bus.emit(Message("ovos.common_play.media.state",
                                        {"state": MediaState.END_OF_MEDIA}))
            _wait(lambda: len(loaded) > n or
                  player.state == PlayerState.STOPPED)

    def _no_repeat(self, voice):
        player, loaded, dialogs = self._start(LoopState.NONE)
        self._advance(player, loaded, voice, 5)
        self.assertEqual(loaded, [A, B, C])
        self.assertEqual(player.state, PlayerState.STOPPED)
        self.assertEqual(dialogs, ["queue_finished"])

    def test_no_repeat_natural_end_plays_each_leaf_once(self):
        self._no_repeat(voice=False)

    def test_no_repeat_voice_next_plays_each_leaf_once(self):
        self._no_repeat(voice=True)

    def _repeat(self, voice):
        player, loaded, _ = self._start(LoopState.REPEAT)
        self._advance(player, loaded, voice, 6)
        self.assertEqual(loaded[:3], [A, B, C])
        self.assertEqual(len(loaded), 7)
        self.assertEqual(player.state, PlayerState.PLAYING)
        for prev, cur in zip(loaded, loaded[1:]):
            self.assertNotEqual(prev, cur, loaded)

    def test_repeat_natural_end_continues_without_back_to_back(self):
        self._repeat(voice=False)

    def test_repeat_voice_next_continues_without_back_to_back(self):
        self._repeat(voice=True)

    def _last_leaf(self, voice):
        def queue(player, album):
            player.playlist.clear()
            player.playlist.add_entry(album)
            player.set_now_playing(player.playlist[2])
            player.play()

        player, loaded, _ = self._start(LoopState.REPEAT, queue=queue)
        self._advance(player, loaded, voice, 1)
        self.assertEqual(loaded, [C, A])

    def test_last_leaf_repeat_natural_end_wraps_into_album(self):
        self._last_leaf(voice=False)

    def test_last_leaf_repeat_voice_next_wraps_into_album(self):
        self._last_leaf(voice=True)


if __name__ == "__main__":
    unittest.main()
