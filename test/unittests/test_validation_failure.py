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


if __name__ == "__main__":
    unittest.main()
