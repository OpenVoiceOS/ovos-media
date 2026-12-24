"""A voice intent asks the player of the session that spoke (OCP-1 §5).

The player of a named session can run on another device. The skill sends the
control request with the context of the intent, and the session in it selects
the player.
"""
import pytest
from ovos_bus_client.message import Message
from ovos_bus_client.session import Session
from ovos_spec_tools import SpecMessage
from ovos_utils.fakebus import FakeBus

from ovos_media.service import MediaService

SATELLITE = "satellite-42"

CONFIRMED = {
    "handle_shuffle_on": "shuffle_on",
    "handle_shuffle_off": "shuffle_off",
    "handle_repeat_on": "repeat_on",
    "handle_repeat_off": "repeat_off",
    "handle_repeat_track": "repeat_track_on",
}

INTENTS = [
    ("handle_shuffle_on", "", "ovos.common_play.shuffle.set", {}),
    ("handle_shuffle_off", "", "ovos.common_play.shuffle.unset", {}),
    ("handle_like", "", "ovos.common_play.like", {}),
    ("handle_unlike", "", "ovos.common_play.unlike", {}),
    ("handle_repeat_on", "", "ovos.common_play.repeat.set", {}),
    ("handle_repeat_off", "", "ovos.common_play.repeat.unset", {}),
    ("handle_repeat_track", "", "ovos.common_play.repeat.set",
     {"mode": "track"}),
    ("handle_seek_forward", "skip forward 30 seconds",
     SpecMessage.COMMON_PLAY_SEEK.value, {"seconds": 30}),
    ("handle_seek_backward", "go back 30 seconds",
     SpecMessage.COMMON_PLAY_SEEK.value, {"seconds": -30}),
]


@pytest.fixture
def start_service():
    services = []

    def start(**kwargs):
        services.append(MediaService(bus=FakeBus(), **kwargs))
        return services[-1]

    yield start
    for service in services:
        service.shutdown()


def _ask(service, handler, utterance, topic, session_id):
    """Run an intent handler and return the requests it sent on *topic*."""
    sent = []
    service.bus.on(topic, sent.append)
    getattr(service.voice_skill, handler)(Message(
        "intent", {"utterance": utterance},
        {"source": "skills", "destination": session_id,
         "session": Session(session_id).serialize()}))
    return sent


@pytest.mark.parametrize("handler,utterance,topic,data", INTENTS)
def test_intent_of_the_default_session_sends_the_request(
        start_service, handler, utterance, topic, data):
    sent = _ask(start_service(), handler, utterance, topic, "default")

    assert [m.data for m in sent] == [data]


@pytest.mark.parametrize("handler,utterance,topic,data", INTENTS)
def test_intent_of_a_named_session_sends_the_request(
        start_service, handler, utterance, topic, data):
    sent = _ask(start_service(), handler, utterance, topic, SATELLITE)

    assert [m.data for m in sent] == [data]
    assert sent[0].context["source"] == "skills"
    assert sent[0].context["destination"] == SATELLITE
    assert sent[0].context["session"]["session_id"] == SATELLITE


@pytest.mark.parametrize("handler,utterance,topic,data", INTENTS)
def test_intent_of_a_named_session_speaks_only_its_confirmation(
        start_service, handler, utterance, topic, data):
    service = start_service()
    spoken = []
    service.bus.on(SpecMessage.SPEAK.value, spoken.append)

    _ask(service, handler, utterance, topic, SATELLITE)

    expected = [CONFIRMED[handler]] if handler in CONFIRMED else []
    assert [m.data["meta"]["dialog"] for m in spoken] == expected
    assert all(m.context["session"]["session_id"] == SATELLITE
               for m in spoken)


def test_only_the_player_of_the_named_session_changes(start_service):
    server = start_service()
    satellite = start_service(validate_source=False)

    for request in _ask(server, "handle_shuffle_on", "",
                        "ovos.common_play.shuffle.set", SATELLITE):
        satellite.bus.emit(request)
    server.ocp.dispatcher.call(lambda: None)
    satellite.ocp.dispatcher.call(lambda: None)

    assert satellite.ocp.shuffle is True
    assert server.ocp.shuffle is False
