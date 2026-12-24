"""The acknowledgement of a stop is a reply to the stop request.

A bridge delivers by ``destination`` and by session, so a client gets the
acknowledgement only when both come from its own request.
"""
import time
from functools import partial

import pytest
from ovos_bus_client.message import Message
from ovos_bus_client.session import Session
from ovos_plugin_manager.templates.media import AudioPlayerBackend
from ovos_utils.fakebus import FakeBus

from ovos_media.player import OCPMediaPlayer


class Backend(AudioPlayerBackend):
    def supported_uris(self):
        return ["http"]

    def load_track(self, uri, metadata=None):
        return True

    def _stop(self):
        return True

    play = pause = resume = lower_volume = restore_volume = lambda self: None
    get_track_length = get_track_position = lambda self: 0
    set_track_position = lambda self, ms: None


def context(client):
    return {"source": client, "destination": "ovos",
            "session": Session(session_id=f"session-of-{client}").serialize()}


@pytest.fixture
def playing():
    """A player with a track that client-a started, and the
    acknowledgements of the backend service."""
    bus = FakeBus()
    player = OCPMediaPlayer(bus, config={"enable_mpris": False,
                                         "validate_source": False,
                                         "history": {"enabled": False}})
    backend = Backend({}, bus)
    backend.name, backend.aliases = "fake", ["fake"]
    service = player.audio_service
    service.services = [backend]
    player.video_service.services = player.web_service.services = []
    backend.bind_event_reporter(partial(service._handle_backend_event, backend))
    acks = []
    bus.on("mycroft.stop.handled",
           lambda m: acks.append(m) if m.data["by"] == "OCP" else None)
    bus.emit(Message("ovos.common_play.play",
                     {"media": {"uri": "http://x/a", "title": "a", "playback": 2}},
                     context("client-a")))
    player.dispatcher.settle()
    assert service.current is backend
    yield player, acks
    player.shutdown()


@pytest.mark.parametrize("deferred", [False, True])
@pytest.mark.parametrize("topic", ["ovos.common_play.stop", "mycroft.stop"])
def test_acknowledgement_replies_to_the_stop_request(playing, topic, deferred):
    player, acks = playing
    if not deferred:
        # a stop in the first second of a track runs when that second ends
        player.audio_service.play_start_time -= 5

    player.bus.emit(Message(topic, {}, context("client-b")))
    player.dispatcher.settle()
    deadline = time.monotonic() + 5
    while not acks and time.monotonic() < deadline:
        time.sleep(0.02)

    assert [(m.context.get("source"), m.context.get("destination"),
             m.context["session"]["session_id"]) for m in acks] \
        == [("ovos", "client-b", "session-of-client-b")]


def test_two_stops_in_the_first_second_acknowledge_the_first(playing):
    player, acks = playing
    for client in ("client-b", "client-c"):
        player.bus.emit(Message("ovos.common_play.stop", {}, context(client)))
        player.dispatcher.settle()
    time.sleep(1.3)  # the stop runs when the first second of the track ends

    assert [m.context["destination"] for m in acks] == ["client-b"]


def test_a_stop_that_no_message_asked_for_is_acknowledged(playing):
    player, acks = playing
    player.audio_service.play_start_time -= 5

    player.stop()

    assert len(acks) == 1
    assert "destination" not in acks[0].context
