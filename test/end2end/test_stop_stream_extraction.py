"""A stop must not wait for stream extraction (OpenVoiceOS/ovos-media#326)."""
import threading
import time
from unittest.mock import MagicMock

from ovos_bus_client.message import Message
from ovos_utils.fakebus import FakeBus
from ovos_utils.ocp import MediaEntry, PlaybackType


def test_stop_drops_the_result_of_a_pending_stream_extraction(monkeypatch):
    from ovos_media.player import OCPMediaPlayer
    from ovos_media.player.now_playing import NowPlaying

    player = OCPMediaPlayer(
        FakeBus(),
        config={"enable_mpris": False, "history": {"enabled": False}},
        likes=MagicMock(),
        history=MagicMock(),
    )
    started = threading.Event()
    release = threading.Event()
    adapter = MagicMock()
    player.roster.select = MagicMock(
        return_value=(adapter, PlaybackType.AUDIO)
    )

    def slow_extract(self, allowed_schemes=None):
        started.set()
        release.wait(10)
        self.uri = "http://example.com/extracted.mp3"
        self.original_uri = "slow//track"

    monkeypatch.setattr(NowPlaying, "extract_stream", slow_extract)
    track = MediaEntry(
        uri="slow//track", title="Track", playback=PlaybackType.AUDIO
    ).as_dict
    try:
        player.bus.emit(Message("ovos.common_play.play", {"media": track}))
        assert started.wait(5), "stream extraction did not start"
        player.bus.emit(Message("ovos.common_play.stop"))
        deadline = time.monotonic() + 2
        while len(player.playlist) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert len(player.playlist) == 0, "the stop still waits"
    finally:
        release.set()
        player.dispatcher.settle(timeout=10)
        player.shutdown()

    adapter.play.assert_not_called()


def test_a_later_play_drops_the_result_of_a_pending_stream_extraction(monkeypatch):
    from ovos_media.player import OCPMediaPlayer
    from ovos_media.player.now_playing import NowPlaying

    player = OCPMediaPlayer(
        FakeBus(),
        config={"enable_mpris": False, "history": {"enabled": False}},
        likes=MagicMock(),
        history=MagicMock(),
    )
    first_started = threading.Event()
    release_first = threading.Event()
    second_requested = threading.Event()
    first_adapter = MagicMock()
    second_adapter = MagicMock()

    def select(playback_type, uri):
        adapter = first_adapter if "first" in uri else second_adapter
        return adapter, PlaybackType.AUDIO

    player.roster.select = MagicMock(side_effect=select)
    set_now_playing = player.set_now_playing

    def observe_now_playing(track):
        if track.uri == "slow//second":
            second_requested.set()
        return set_now_playing(track)

    player.set_now_playing = observe_now_playing

    def extract(self, allowed_schemes=None):
        requested_uri = self.uri
        if requested_uri == "slow//first":
            first_started.set()
            release_first.wait(10)
        self.uri = "http://example.com/" + requested_uri.split("//")[1] + ".mp3"
        self.original_uri = requested_uri

    monkeypatch.setattr(NowPlaying, "extract_stream", extract)

    def play(uri):
        track = MediaEntry(
            uri=uri, title=uri, playback=PlaybackType.AUDIO
        ).as_dict
        player.bus.emit(Message("ovos.common_play.play", {"media": track}))

    try:
        play("slow//first")
        assert first_started.wait(5), "the first extraction did not start"
        play("slow//second")
        second_started = second_requested.wait(2)
        release_first.set()
        assert player.dispatcher.settle(timeout=10)
        assert second_started, "the later play waited for the first extraction"
        first_adapter.play.assert_not_called()
        second_adapter.play.assert_called_once()
    finally:
        release_first.set()
        player.dispatcher.settle(timeout=10)
        player.shutdown()


def test_extraction_uses_the_track_of_its_own_play(monkeypatch):
    from ovos_media.player import OCPMediaPlayer
    from ovos_media.player.now_playing import NowPlaying

    player = OCPMediaPlayer(
        FakeBus(),
        config={"enable_mpris": False, "history": {"enabled": False}},
        likes=MagicMock(),
        history=MagicMock(),
    )
    gate_started = threading.Event()
    release_gate = threading.Event()
    second_requested = threading.Event()
    extracted = []
    first_adapter = MagicMock()
    second_adapter = MagicMock()

    def select(playback_type, uri):
        adapter = first_adapter if "first" in uri else second_adapter
        return adapter, PlaybackType.AUDIO

    player.roster.select = MagicMock(side_effect=select)
    set_now_playing = player.set_now_playing

    def observe_now_playing(track):
        if track.uri == "slow//second":
            second_requested.set()
        return set_now_playing(track)

    player.set_now_playing = observe_now_playing

    def extract(self, allowed_schemes=None):
        requested_uri = self.uri
        extracted.append(requested_uri)
        self.uri = "http://example.com/" + requested_uri.split("//")[1] + ".mp3"
        self.original_uri = requested_uri

    monkeypatch.setattr(NowPlaying, "extract_stream", extract)

    def play(uri):
        track = MediaEntry(
            uri=uri, title=uri, playback=PlaybackType.AUDIO
        ).as_dict
        player.bus.emit(Message("ovos.common_play.play", {"media": track}))

    # Hold the single extraction worker until both play commands have run.
    # Each extraction must still resolve the track captured by its own play.
    player.dispatcher.submit_background(
        lambda: (gate_started.set(), release_gate.wait(5)), lambda _: None
    )
    assert gate_started.wait(5)
    try:
        play("slow//first")
        play("slow//second")
        assert second_requested.wait(2)
        release_gate.set()
        assert player.dispatcher.settle(timeout=10)
    finally:
        release_gate.set()
        player.dispatcher.settle(timeout=10)
        player.shutdown()

    assert extracted == ["slow//first", "slow//second"]
    first_adapter.play.assert_not_called()
    second_adapter.play.assert_called_once_with(
        "http://example.com/second.mp3"
    )
