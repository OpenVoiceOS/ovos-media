"""A stop in the first second of a track runs when that second ends. Its
END_OF_MEDIA report belongs to the play request of the track that stopped
(OVOS-OCP-1 §5), whatever the player does in the meantime.
"""
import time
from functools import partial

import pytest
from ovos_bus_client.message import Message
from ovos_plugin_manager.templates.media import AudioPlayerBackend, PlaybackEvent
from ovos_utils.fakebus import FakeBus
from ovos_utils.ocp import MediaState, PlaybackType, PlayerState

from ovos_media.player import OCPMediaPlayer


class Backend(AudioPlayerBackend):
    playing = None

    def supported_uris(self):
        return ["http"]

    def load_track(self, uri):
        self.uri = uri
        return True

    def play(self):
        self.playing = self.uri
        self.report(PlaybackEvent.TRACK_START, uri=self.uri)

    def _stop(self):
        self.playing = None
        return True

    pause = resume = lower_volume = restore_volume = lambda self: None
    get_track_length = get_track_position = lambda self: 0
    set_track_position = lambda self, ms: None


class Rig:
    def __init__(self):
        self.bus = FakeBus()
        self.player = OCPMediaPlayer(self.bus, config={"enable_mpris": False, "autoplay": True,
                                                       "history": {"enabled": False}})
        self.audio = self.bind(self.player.audio_service)
        self.video = self.bind(self.player.video_service)
        self.player.web_service.services = []
        self.log = []
        self.bus.on("message", lambda m: self.log.append(Message.deserialize(m)))

    def bind(self, service):
        backend = Backend({}, self.bus)
        backend.name, backend.aliases = service.namespace, [service.namespace]
        service.services = [backend]
        backend.bind_event_reporter(partial(service._handle_backend_event, backend))
        return backend

    def play(self, name, key=None, playback=PlaybackType.AUDIO):
        media = {"uri": f"http://x/{name}", "title": name, "playback": playback}
        self.send("play", {"media": media}, {"key": key} if key else {})

    def send(self, topic, data=None, context=None):
        self.bus.emit(Message(f"ovos.common_play.{topic}", data or {}, context or {}))
        self.player.dispatcher.settle()

    def ends(self):
        """The context keys of the END_OF_MEDIA reports, after the start guard."""
        time.sleep(1.3)
        return [m.context.get("key") for m in self.log
                if m.msg_type == "ovos.common_play.media.state"
                and m.data["state"] == MediaState.END_OF_MEDIA]


@pytest.fixture
def rig():
    rig = Rig()
    yield rig
    rig.player.shutdown()


def test_the_report_keeps_the_play_request(rig):
    rig.play("a", key="k")
    rig.send("stop")
    assert rig.audio.playing  # the stop waits
    assert rig.ends() == ["k"]
    assert rig.audio.playing is None


def test_a_second_stop_keeps_the_play_request(rig):
    rig.play("a", key="k")
    rig.send("stop")
    rig.send("stop")
    assert rig.ends() == ["k"]


@pytest.mark.parametrize("key", ["k1", None])
def test_a_later_play_request_does_not_own_the_report(rig, key):
    """The player stores a play request before the services learn of it."""
    rig.play("a", key=key)
    rig.send("stop")
    rig.player._play_message = Message("ovos.common_play.play", {}, {"key": "k2"})
    assert rig.ends() == [key]


def test_a_new_track_on_another_service_drops_the_report(rig):
    rig.play("a", key="k1")
    rig.send("stop")
    rig.play("b", key="k2", playback=PlaybackType.VIDEO)
    assert rig.ends() == []
    assert rig.audio.playing is None
    assert rig.video.playing == "http://x/b"
    assert rig.player.state == PlayerState.PLAYING


def test_a_new_track_on_the_same_service_cancels_the_stop(rig):
    rig.play("a", key="k1")
    rig.send("stop")
    rig.play("b", key="k2")
    assert rig.ends() == []
    assert rig.audio.playing == "http://x/b"
