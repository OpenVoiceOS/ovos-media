"""A stop must not wait for stream extraction (OpenVoiceOS/ovos-media#326)."""
import threading
import time
from unittest.mock import MagicMock

import pytest
from ovos_bus_client.message import Message
from ovos_utils.fakebus import FakeBus
from ovos_utils.ocp import MediaEntry, PlaybackType


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="ovos-media#326")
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
