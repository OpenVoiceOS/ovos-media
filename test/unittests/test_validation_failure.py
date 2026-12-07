"""A track that fails validate_stream() takes the backend-failure path:
INVALID_MEDIA on the bus, then handle_player_media_update decides on
track_failed, STOPPED, and the autoplay retry (issue #263)."""
import threading
import unittest
from unittest.mock import MagicMock, patch

from ovos_bus_client.message import Message
from ovos_utils.fakebus import FakeBus
from ovos_utils.ocp import MediaEntry, MediaState, PlaybackType, PlayerState

BAD_A = "nosuchscheme://a"
BAD_B = "nosuchscheme://b"
GOOD = "http://example.com/b.mp3"
OTHER = "http://example.com/c.mp3"
UNCLAIMED = "http://example.com/unclaimed.mp3"


class TestValidationFailure(unittest.TestCase):

    def setUp(self):
        from ovos_media.player import OCPMediaPlayer
        self.bus = FakeBus()
        self.events = []
        for topic in ("ovos.common_play.media.state",
                      "ovos.common_play.player.state",
                      "mycroft.audio.play_sound"):
            self.bus.on(topic, lambda m, t=topic: self.events.append((t, m.data)))
        self.OCPMediaPlayer = OCPMediaPlayer

    def make_player(self, autoplay):
        player = self.OCPMediaPlayer(self.bus, config={"autoplay": autoplay})
        player.invalid_stream_delay = 0.01
        # start from PLAYING so the STOPPED transition is visible
        player.set_player_state(PlayerState.PLAYING)
        self.events.clear()
        self.addCleanup(player.dispatcher.shutdown)
        return player

    def play_queue(self, player, uris):
        tracks = [MediaEntry(uri=u, title=u, playback=PlaybackType.AUDIO)
                  for u in uris]
        with patch.object(player.media, "notify_dialog") as dialog:
            self.bus.emit(Message("ovos.common_play.play", {
                "media": tracks[0].as_dict,
                "playlist": [t.as_dict for t in tracks]}))
            player.dispatcher.settle()
        return dialog

    def count(self, topic, data):
        return sum(1 for t, d in self.events if t == topic and d == data)

    def test_autoplay_off_reports_and_stays(self):
        player = self.make_player(autoplay=False)
        dialog = self.play_queue(player, [BAD_A, GOOD])

        self.assertEqual(self.count("ovos.common_play.media.state",
                                    {"state": MediaState.INVALID_MEDIA}), 1)
        self.assertEqual(player.state, PlayerState.STOPPED)
        self.assertEqual(self.count("ovos.common_play.player.state",
                                    {"state": PlayerState.STOPPED}), 1)
        self.assertEqual([t for t, _ in self.events
                          if t == "mycroft.audio.play_sound"], [])
        self.assertEqual([c.args[0] for c in dialog.call_args_list
                          if c.args[0] == "track_failed"], ["track_failed"])
        self.assertEqual(player.playlist.position, 0)
        self.assertEqual(player.now_playing.uri, BAD_A)
        self.assertEqual(player.dispatcher.pending, 0)

    def test_autoplay_on_retries_next_track(self):
        player = self.make_player(autoplay=True)
        played = threading.Event()
        uris = []

        def fake_play(uri):
            uris.append(uri)
            played.set()

        adapter = MagicMock()
        adapter.play.side_effect = fake_play
        with patch.object(player.roster, "select",
                          side_effect=lambda pt, uri: (adapter, pt)):
            dialog = self.play_queue(player, [BAD_A, GOOD])
            self.assertTrue(played.wait(5))
            player.dispatcher.settle()

        self.assertEqual(uris, [GOOD])
        self.assertEqual(self.count("ovos.common_play.media.state",
                                    {"state": MediaState.INVALID_MEDIA}), 1)
        self.assertEqual(self.count("mycroft.audio.play_sound",
                                    {"uri": "snd/error.mp3"}), 1)
        self.assertEqual([c.args[0] for c in dialog.call_args_list
                          if c.args[0] == "track_failed"], ["track_failed"])
        self.assertEqual(player.playlist.position, 1)
        self.assertEqual(player.now_playing.uri, GOOD)

    def test_autoplay_on_all_invalid_ends(self):
        player = self.make_player(autoplay=True)
        dialogs = []
        finished = threading.Event()

        def notify(dialog, *args, **kwargs):
            dialogs.append(dialog)
            if dialog == "queue_finished":
                finished.set()

        tracks = [MediaEntry(uri=u, title=u, playback=PlaybackType.AUDIO)
                  for u in (BAD_A, BAD_B)]
        with patch.object(player.media, "notify_dialog", side_effect=notify):
            self.bus.emit(Message("ovos.common_play.play", {
                "media": tracks[0].as_dict,
                "playlist": [t.as_dict for t in tracks]}))
            # the retry after the second failure finds no next track
            self.assertTrue(finished.wait(5))
            player.dispatcher.settle()

        self.assertEqual(self.count("ovos.common_play.media.state",
                                    {"state": MediaState.INVALID_MEDIA}), 2)
        self.assertEqual(self.count("mycroft.audio.play_sound",
                                    {"uri": "snd/error.mp3"}), 2)
        self.assertEqual(dialogs.count("track_failed"), 1)
        self.assertEqual(dialogs.count("queue_finished"), 1)
        self.assertEqual(player.dispatcher.pending, 0)
        self.assertEqual(player.state, PlayerState.STOPPED)
        self.assertEqual(player.now_playing.uri, BAD_B)


class TestStaleInvalidMedia(unittest.TestCase):
    """The INVALID_MEDIA that play() emits is handled later on the
    dispatcher. A play or stop queued in between makes it stale."""

    def setUp(self):
        from ovos_media.bus.api import OCPBusApi
        from ovos_media.player import OCPMediaPlayer
        from ovos_media.player.dispatcher import Dispatcher
        self.bus = FakeBus()
        self.player = OCPMediaPlayer(self.bus, config={"autoplay": True})
        self.player.invalid_stream_delay = 0.01
        self.player.dispatcher.shutdown()
        self.player.dispatcher = Dispatcher(immediate=False)
        self.player.dispatcher.post_hook = self.player.publish_snapshot
        self.player.bus_api.shutdown()
        self.player.bus_api = OCPBusApi(self.bus, player=self.player)
        self.addCleanup(self.player.shutdown)

        self.loaded = []
        adapter = MagicMock()
        adapter.play.side_effect = self.loaded.append
        self.select = patch.object(
            self.player.roster, "select",
            side_effect=lambda pt, uri: (None if "unclaimed" in uri else adapter, pt))
        self.select.start()
        self.addCleanup(self.select.stop)
        self.dialogs = []
        dialog = patch.object(self.player.media, "notify_dialog",
                              side_effect=lambda d, *a, **k: self.dialogs.append(d))
        dialog.start()
        self.addCleanup(dialog.stop)
        self.sent = []
        self.bus.on("message", lambda m: self.sent.append(Message.deserialize(m)))

    def play_msg(self, uris):
        tracks = [MediaEntry(uri=u, title=u, playback=PlaybackType.AUDIO)
                  for u in uris]
        return Message("ovos.common_play.play", {
            "media": tracks[0].as_dict,
            "playlist": [t.as_dict for t in tracks]})

    def queued(self, *messages):
        """Emit *messages* while the worker is busy, so that each handler
        of an INVALID_MEDIA lands behind the next command."""
        block = threading.Event()
        self.player.dispatcher.submit(lambda: block.wait(5))
        for m in messages:
            self.bus.emit(m)
        block.set()
        self.player.dispatcher.call(lambda: None, timeout=10)
        self.assertTrue(self.player.dispatcher.settle(timeout=10))

    def sent_topics(self, topic, data):
        return [m for m in self.sent if m.msg_type == topic and m.data == data]

    def assert_good_plays(self):
        self.assertEqual(self.loaded, [GOOD])
        self.assertEqual(self.player.now_playing.uri, GOOD)
        self.assertEqual(self.player.state, PlayerState.PLAYING)
        self.assertNotIn(GOOD, self.player._failed_uris)
        self.assertEqual(self.player.dispatcher.pending, 0)
        self.assertEqual(self.sent_topics("mycroft.audio.play_sound",
                                          {"uri": "snd/error.mp3"}), [])

    def test_invalid_then_play_keeps_the_new_track(self):
        self.queued(self.play_msg([BAD_A]), self.play_msg([GOOD, OTHER]))
        self.assert_good_plays()

    def test_unclaimed_then_play_keeps_the_new_track(self):
        self.queued(self.play_msg([UNCLAIMED]), self.play_msg([GOOD, OTHER]))
        self.assert_good_plays()

    def test_invalid_then_stop_does_nothing(self):
        self.queued(self.play_msg([BAD_A, GOOD]),
                    Message("ovos.common_play.stop"))
        self.assertEqual(self.player.state, PlayerState.STOPPED)
        self.assertEqual(self.sent_topics("mycroft.audio.play_sound",
                                          {"uri": "snd/error.mp3"}), [])
        self.assertEqual(self.player.dispatcher.pending, 0)
        self.assertEqual(self.loaded, [])
        self.assertNotIn("track_failed", self.dialogs)

    def test_epoch_key_stays_on_the_invalid_media_of_play(self):
        from ovos_media.player.events import PLAY_EPOCH_CONTEXT_KEY
        self.queued(self.play_msg([BAD_A]), self.play_msg([GOOD, OTHER]))
        keyed = [m for m in self.sent if PLAY_EPOCH_CONTEXT_KEY in m.context]
        self.assertEqual([(m.msg_type, m.data) for m in keyed],
                         [("ovos.common_play.media.state",
                           {"state": MediaState.INVALID_MEDIA})])
        self.assertNotIn(PLAY_EPOCH_CONTEXT_KEY,
                         self.player._play_message.context)
        later = self.sent[self.sent.index(keyed[0]) + 1:]
        self.assertTrue(later)
        self.assertFalse([m for m in later
                          if PLAY_EPOCH_CONTEXT_KEY in m.context])

    def test_two_queued_invalid_plays_handle_the_second(self):
        finished = threading.Event()
        self.player.media.notify_dialog.side_effect = \
            lambda d, *a, **k: (self.dialogs.append(d),
                                d == "queue_finished" and finished.set())
        self.queued(self.play_msg([BAD_A]), self.play_msg([BAD_B]))
        self.assertTrue(finished.wait(5))
        self.assertTrue(self.player.dispatcher.settle(timeout=10))

        self.assertEqual(len(self.sent_topics(
            "ovos.common_play.media.state",
            {"state": MediaState.INVALID_MEDIA})), 2)
        self.assertEqual(self.dialogs.count("track_failed"), 1)
        self.assertEqual(len(self.sent_topics(
            "mycroft.audio.play_sound", {"uri": "snd/error.mp3"})), 1)
        self.assertIn(BAD_B, self.player._failed_uris)
        self.assertNotIn(BAD_A, self.player._failed_uris)
        self.assertEqual(self.player.now_playing.uri, BAD_B)
        self.assertEqual(self.player.state, PlayerState.STOPPED)


if __name__ == "__main__":
    unittest.main()
