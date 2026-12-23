"""The album of the current track, from its sources to the spoken answer.

Two sources know the album: a stream extractor (ovos-ocp-files-plugin reads it
from the file tags) and an external MPRIS player (``xesam:album``). A real
OCPMediaPlayer and the real voice skill share one bus here, so each test
covers the way from the source to the 'ovos.common_play.track_info' reply and
to the dialog.
"""
import unittest
from unittest.mock import MagicMock, patch

from ovos_bus_client.message import Message
from ovos_utils.fakebus import FakeBus
from ovos_utils.ocp import MediaEntry, PlaybackType, PlayerState

from ovos_media.catalog import LikedSongsStore
from ovos_media.player import NowPlaying
from ovos_media.skill import OCPVoiceSkill

from player_fixture import make_player

FILE_URI = "file:///music/song.mp3"


class _FakeStore(dict):
    def store(self):
        pass


def _now_playing(bus=None):
    with patch("ovos_media.player.now_playing.load_stream_extractors"):
        return NowPlaying(bus or FakeBus())


class _AlbumCase(unittest.TestCase):

    def setUp(self):
        self.player = make_player(PlaybackType.AUDIO)
        self.bus = self.player.bus
        self.player.now_playing = _now_playing(self.bus)
        self.bus.on("ovos.common_play.status", self.player.handle_status)
        self.bus.on("ovos.common_play.track_info",
                    self.player.handle_track_info_request)
        self.skill = OCPVoiceSkill(bus=self.bus,
                                   skill_id="ovos.common_play.favorites",
                                   likes=LikedSongsStore(_FakeStore()))
        self.spoken = []
        self.bus.on("speak", lambda m: self.spoken.append(m.data))

    def play_file(self, tags):
        """Load a file whose extractor returns *tags*."""
        self.player.set_now_playing(
            MediaEntry(uri=FILE_URI, title="Song", playback=PlaybackType.AUDIO))
        xtract = self.player.now_playing.stream_xtract = MagicMock()
        xtract.extract_stream.return_value = {"uri": FILE_URI, **tags}
        self.assertTrue(self.player.validate_stream())
        self.player.state = PlayerState.PLAYING
        self.player.publish_snapshot()

    def track_info(self):
        replies = []
        self.bus.on("ovos.common_play.track_info.response",
                    lambda m: replies.append(m.data))
        self.bus.emit(Message("ovos.common_play.track_info"))
        self.assertEqual(len(replies), 1)
        return replies[0]

    def ask(self):
        self.skill.handle_what_album(Message("what_album"))
        self.assertEqual(len(self.spoken), 1)
        return self.spoken[0]["meta"]["dialog"], self.spoken[0]["utterance"]


class TestAlbumFromFileTags(_AlbumCase):

    def test_tagged_file_reports_and_speaks_the_album(self):
        self.play_file({"album": "A Night at the Opera"})
        self.assertEqual(self.track_info()["album"], "A Night at the Opera")
        dialog, utterance = self.ask()
        self.assertEqual(dialog, "now_playing_album")
        self.assertIn("A Night at the Opera", utterance)

    def test_untagged_file_reports_an_empty_album_and_says_so(self):
        self.play_file({})
        self.assertEqual(self.track_info()["album"], "")
        self.assertEqual(self.ask()[0], "no_album_info")

    def test_the_next_track_does_not_keep_the_album(self):
        self.play_file({"album": "A Night at the Opera"})
        self.play_file({})
        self.assertEqual(self.track_info()["album"], "")


class TestAlbumFromExternalPlayer(_AlbumCase):

    def reflect(self, **data):
        self.player.handle_mpris_now_playing(Message(
            "ovos.common_play.mpris.now_playing",
            {"external_player": "org.mpris.MediaPlayer2.spotify",
             "state": "Playing", **data}))
        self.player.publish_snapshot()

    def test_album_is_reported_and_spoken(self):
        self.reflect(title="Song", artist="Band", album="LP")
        self.assertEqual(self.track_info()["album"], "LP")
        dialog, utterance = self.ask()
        self.assertEqual(dialog, "now_playing_album")
        self.assertIn("LP", utterance)

    def test_untitled_track_with_an_album_speaks_the_album(self):
        self.reflect(album="LP")
        self.assertEqual(self.ask()[0], "now_playing_album")

    def test_next_track_without_an_album_clears_it(self):
        self.reflect(title="Song", album="LP")
        self.reflect(title="Podcast")
        self.assertEqual(self.track_info()["album"], "")
        self.assertEqual(self.ask()[0], "no_album_info")


class TestNowPlayingAlbum(unittest.TestCase):

    def test_reset_clears_it(self):
        np = _now_playing()
        np.album = "LP"
        np.reset()
        self.assertEqual(np.album, "")

    def test_an_entry_replaces_the_album_of_the_track_before(self):
        np = _now_playing()
        np.album = "LP"
        np.update(MediaEntry(uri="http://x/b.mp3", title="B"))
        self.assertEqual(np.album, "")

    def test_as_entry_works_while_an_album_is_set(self):
        np = _now_playing()
        np.update({"uri": "http://x/a.mp3", "title": "A", "album": "LP"})
        entry = np.as_entry()
        self.assertIsInstance(entry, MediaEntry)
        self.assertEqual((entry.uri, entry.title), ("http://x/a.mp3", "A"))


if __name__ == "__main__":
    unittest.main()
