"""A satellite controls its own player by voice (OCP-1 §5).

A real intent pipeline and a real MediaService share one bus. The utterance
has a named session and a device name in `source`, as a satellite sends it.
The control request must keep both, because the player of that session can run
on the satellite. The player of the service must not act on it.
"""
import pytest
from ovos_bus_client.message import Message
from ovos_bus_client.session import Session
from ovos_spec_tools import SpecMessage
from ovoscope import DEFAULT_IGNORED, CaptureSession, get_minicroft

from ovos_media.service import MediaService

DEVICE = "sat-7"
SESSION = "abc"

REQUESTS = [
    ("turn on shuffle", "ovos.common_play.shuffle.set", {}, "shuffle_on"),
    ("turn off shuffle", "ovos.common_play.shuffle.unset", {}, "shuffle_off"),
    ("I like this song", "ovos.common_play.like", {}, None),
    ("unlike this track", "ovos.common_play.unlike", {}, None),
    ("turn on repeat", "ovos.common_play.repeat.set", {}, "repeat_on"),
    ("turn off repeat", "ovos.common_play.repeat.unset", {}, "repeat_off"),
    ("repeat this song", "ovos.common_play.repeat.set", {"mode": "track"},
     "repeat_track_on"),
    ("skip forward 30 seconds", SpecMessage.COMMON_PLAY_SEEK.value,
     {"seconds": 30}, None),
    ("skip back 30 seconds", SpecMessage.COMMON_PLAY_SEEK.value,
     {"seconds": -30}, None),
]


@pytest.fixture(scope="module")
def daemon():
    minicroft = get_minicroft([])
    service = MediaService(bus=minicroft.bus)
    minicroft.bus.wait_for_response(Message("mycroft.skills.train"),
                                    "mycroft.skills.trained", timeout=60)
    yield minicroft, service
    service.shutdown()
    minicroft.stop()


def _say(minicroft, utterance):
    """Say *utterance* at the satellite and return the messages it causes."""
    # the mock speech of an earlier utterance ends in the next capture
    capture = CaptureSession(minicroft, ignore_messages=DEFAULT_IGNORED + [
        "recognizer_loop:audio_output_end"])
    capture.capture(Message(
        SpecMessage.UTTERANCE, {"utterances": [utterance], "lang": "en-US"},
        {"source": DEVICE, "destination": "skills",
         "session": Session(SESSION, lang="en-US").serialize()}), timeout=20)
    messages = capture.finish()
    assert not capture.timed_out, [m.msg_type for m in messages]
    return messages


def _lost_context(message):
    source = message.context.get("source")
    destination = message.context.get("destination")
    if message.context.get("session", {}).get("session_id") != SESSION:
        return True
    if message.msg_type in (SpecMessage.SPEAK.value, "speak"):
        return destination != DEVICE
    return DEVICE not in (source, destination)


@pytest.mark.parametrize("utterance,topic,data,dialog", REQUESTS)
def test_control_request_goes_to_the_satellite(
        daemon, utterance, topic, data, dialog):
    minicroft, service = daemon
    player = service.ocp
    before = (player.shuffle, player.loop_state)

    messages = _say(minicroft, utterance)

    requests = [m for m in messages if m.msg_type == topic]
    assert [m.data for m in requests] == [data], [m.msg_type for m in messages]
    assert requests[0].context["destination"] == DEVICE
    spoken = [m.data["meta"]["dialog"] for m in messages
              if m.msg_type in (SpecMessage.SPEAK.value, "speak")]
    assert spoken == ([dialog] if dialog else [])
    assert [m.msg_type for m in messages if _lost_context(m)] == []

    player.dispatcher.settle(timeout=10)
    assert (player.shuffle, player.loop_state) == before
