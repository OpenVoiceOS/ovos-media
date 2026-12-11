"""Shuffle plays each root entry of the queue one time per round (issue #266).

A real OCPMediaPlayer runs through OCPPlayerHarness with a backend that
reports END_OF_MEDIA from its own thread, as a real player does.
"""
import threading
import unittest

from ovos_bus_client.message import Message
from ovos_utils.ocp import PlaybackType, PlayerState

from ovos_plugin_manager.templates.media import AudioPlayerBackend, PlaybackEvent
from ovoscope.media import OCPPlayerHarness

A, B, C, D = ("http://example.com/a.mp3", "http://example.com/b.mp3",
              "http://example.com/c.mp3", "http://example.com/d.mp3")
B1, B2 = "http://example.com/b1.mp3", "http://example.com/b2.mp3"
RUNS = 20


def _track(uri):
    return {"uri": uri, "title": uri, "playback": PlaybackType.AUDIO.value}


class _RecordingBackend(AudioPlayerBackend):
    """Loads one uri at a time and records each load."""

    def __init__(self, bus):
        super().__init__(config={}, bus=bus)
        self.loads = []

    def supported_uris(self):
        return ["http"]

    def load_track(self, uri, metadata=None):
        self.loads.append(uri)
        return True

    def play(self):
        pass

    def pause(self):
        pass

    def resume(self):
        pass

    def _stop(self):
        return True


class _ShuffleRound(unittest.TestCase):

    def _start(self, h, tracks, announce_end=True, repeat=False):
        self.dialogs = []
        notify = h.player.media.notify_dialog

        def record(dialog, *args, **kwargs):
            self.dialogs.append(dialog)
            return notify(dialog, *args, **kwargs)

        h.player.media.notify_dialog = record
        h.bus.emit(Message("ovos.common_play.play", {
            "media": tracks[0], "playlist": tracks,
            "announce_end": announce_end}))
        h.bus.emit(Message("ovos.common_play.shuffle.set"))
        if repeat:
            h.bus.emit(Message("ovos.common_play.repeat.set"))
        h.assert_player_state(PlayerState.PLAYING)

    def _end(self, h):
        """The backend reports the natural end of the loaded track."""
        reporter = threading.Thread(
            target=h.backend.report, args=(PlaybackEvent.END_OF_MEDIA,),
            kwargs={"uri": h.backend.loads[-1]})
        reporter.start()
        reporter.join()
        h.player.dispatcher.settle(timeout=10)

    def _play_round(self, h, n):
        for _ in range(n):
            self._end(h)


class TestRepeatOff(_ShuffleRound):

    def _check_one_round(self, announce_end):
        for run in range(RUNS):
            with self.subTest(run=run), \
                    OCPPlayerHarness(backend_factory=_RecordingBackend) as h:
                self._start(h, [_track(A), _track(B), _track(C)],
                            announce_end=announce_end)
                self._play_round(h, 3)
                self.assertEqual(len(h.backend.loads), 3)
                self.assertEqual(set(h.backend.loads), {A, B, C})
                self.assertEqual(h.player.state, PlayerState.STOPPED)
                self.assertEqual(self.dialogs.count("queue_finished"),
                                 1 if announce_end else 0)
                self._end(h)
                self.assertEqual(len(h.backend.loads), 3)

    def test_each_track_plays_once_then_queue_ends(self):
        self._check_one_round(announce_end=True)

    def test_no_dialog_with_announce_end_false(self):
        self._check_one_round(announce_end=False)

    def test_track_added_during_round_plays_once(self):
        for run in range(RUNS):
            with self.subTest(run=run), \
                    OCPPlayerHarness(backend_factory=_RecordingBackend) as h:
                self._start(h, [_track(A), _track(B), _track(C)])
                self._end(h)
                h.bus.emit(Message("ovos.common_play.playlist.queue",
                                   {"tracks": [_track(D)]}))
                self._play_round(h, 3)
                self.assertEqual(sorted(h.backend.loads), [A, B, C, D])
                self.assertEqual(h.player.state, PlayerState.STOPPED)

    def test_mixed_queue_plays_album_in_order_then_ends(self):
        for run in range(RUNS):
            with self.subTest(run=run), \
                    OCPPlayerHarness(backend_factory=_RecordingBackend) as h:
                self._start(h, [_track(A),
                                {"title": "album",
                                 "playlist": [_track(B1), _track(B2)]},
                                _track(C)])
                self._play_round(h, 4)
                loads = h.backend.loads
                self.assertEqual(sorted(loads), sorted([A, B1, B2, C]))
                self.assertEqual(loads.index(B2), loads.index(B1) + 1)
                self.assertEqual(h.player.state, PlayerState.STOPPED)

    def test_failed_track_is_never_picked_and_round_ends(self):
        for run in range(RUNS):
            with self.subTest(run=run), \
                    OCPPlayerHarness(backend_factory=_RecordingBackend) as h:
                self._start(h, [_track(A), _track(B), _track(C)])
                h.player._queue.mark_failed(C)
                self._play_round(h, 2)
                self.assertEqual(h.backend.loads, [A, B])
                self.assertEqual(h.player.state, PlayerState.STOPPED)

    def test_shuffle_off_and_on_starts_a_new_round(self):
        """Shuffle off and on after the second track starts: the old round
        record is gone, so two more natural ends play two more tracks and
        the four loads hold every uri."""
        for run in range(RUNS):
            with self.subTest(run=run), \
                    OCPPlayerHarness(backend_factory=_RecordingBackend) as h:
                self._start(h, [_track(A), _track(B), _track(C)])
                self._end(h)
                h.bus.emit(Message("ovos.common_play.shuffle.unset"))
                h.bus.emit(Message("ovos.common_play.shuffle.set"))
                self._play_round(h, 2)
                self.assertEqual(len(h.backend.loads), 4)
                self.assertEqual(set(h.backend.loads[1:]), {A, B, C})
                self.assertEqual(h.player.state, PlayerState.PLAYING)

    def _restart_after_end(self, topic):
        """After the queue ends, *topic* starts a new round. The last track
        of the old round is the current track, so it counts as played and
        the new round plays the two other uris."""
        for run in range(RUNS):
            with self.subTest(run=run), \
                    OCPPlayerHarness(backend_factory=_RecordingBackend) as h:
                self._start(h, [_track(A), _track(B), _track(C)])
                self._play_round(h, 3)
                self.assertEqual(h.player.state, PlayerState.STOPPED)
                last = h.backend.loads[-1]
                h.bus.emit(Message(topic))
                self.assertEqual(len(h.backend.loads), 4)
                self.assertEqual(h.player.state, PlayerState.PLAYING)
                self._play_round(h, 2)
                new_round = h.backend.loads[3:]
                self.assertEqual(len(new_round), 2)
                self.assertEqual(set(new_round) | {last}, {A, B, C})
                self.assertEqual(h.player.state, PlayerState.STOPPED)

    def test_next_after_queue_end_starts_a_new_round(self):
        self._restart_after_end("ovos.common_play.next")

    def test_previous_after_queue_end_starts_a_new_round(self):
        self._restart_after_end("ovos.common_play.previous")

    def test_shuffle_set_when_already_on_keeps_the_round(self):
        for run in range(RUNS):
            with self.subTest(run=run), \
                    OCPPlayerHarness(backend_factory=_RecordingBackend) as h:
                self._start(h, [_track(A), _track(B), _track(C)])
                self._end(h)
                h.bus.emit(Message("ovos.common_play.shuffle.set"))
                self._play_round(h, 2)
                self.assertEqual(set(h.backend.loads), {A, B, C})
                self.assertEqual(len(h.backend.loads), 3)
                self.assertEqual(h.player.state, PlayerState.STOPPED)

    def test_reading_can_next_does_not_change_the_round(self):
        for run in range(RUNS):
            with self.subTest(run=run), \
                    OCPPlayerHarness(backend_factory=_RecordingBackend) as h:
                self._start(h, [_track(A), _track(B), _track(C)])
                for _ in range(3):
                    for _ in range(5):
                        h.player.can_next
                    self._end(h)
                self.assertEqual(len(h.backend.loads), 3)
                self.assertEqual(set(h.backend.loads), {A, B, C})
                self.assertEqual(h.player.state, PlayerState.STOPPED)

    def test_can_next_false_at_end_of_round(self):
        with OCPPlayerHarness(backend_factory=_RecordingBackend) as h:
            self._start(h, [_track(A), _track(B), _track(C)])
            self.assertTrue(h.player.can_next)
            self._play_round(h, 2)
            self.assertFalse(h.player.can_next)


class TestRepeatOn(_ShuffleRound):

    def test_new_round_after_three_ends(self):
        for run in range(RUNS):
            with self.subTest(run=run), \
                    OCPPlayerHarness(backend_factory=_RecordingBackend) as h:
                self._start(h, [_track(A), _track(B), _track(C)], repeat=True)
                self._play_round(h, 5)
                loads = h.backend.loads
                self.assertEqual(len(loads), 6)
                self.assertEqual(sorted(loads[:3]), [A, B, C])
                self.assertEqual(sorted(loads[3:]), [A, B, C])
                self.assertNotEqual(loads[3], loads[2])
                self.assertEqual(h.player.state, PlayerState.PLAYING)

    def test_can_next_true_at_end_of_round(self):
        with OCPPlayerHarness(backend_factory=_RecordingBackend) as h:
            self._start(h, [_track(A), _track(B), _track(C)], repeat=True)
            self._play_round(h, 2)
            self.assertTrue(h.player.can_next)


if __name__ == "__main__":
    unittest.main()
