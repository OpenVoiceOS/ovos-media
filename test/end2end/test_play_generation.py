"""A media state report acts only on the playback that it is about.

The reports are handled later, on the dispatcher. The rig has a real player,
service and dispatcher thread, and backends that record what sounds.
"""
import threading
from functools import partial

import pytest
from ovos_bus_client.message import Message
from ovos_plugin_manager.templates.media import AudioPlayerBackend, PlaybackEvent
from ovos_utils.fakebus import FakeBus
from ovos_utils.ocp import MediaState, PlaybackType, PlayerState

from ovos_media.player import OCPMediaPlayer

MEDIA_STATE = "ovos.common_play.media.state"
ERROR_SOUND = "mycroft.audio.play_sound"


class Backend(AudioPlayerBackend):
    """Plays each uri of its scheme, except the ones that hold "bad"."""

    def __init__(self, bus, name, scheme):
        super().__init__({}, bus)
        self.name, self.aliases, self.scheme = name, [name], scheme
        self.playing = None
        self.volume = "normal"
        self.loads = []
        self.on_load = lambda uri: None

    def supported_uris(self):
        return [self.scheme]

    def load_track(self, uri, metadata=None):
        self.loads.append(uri)
        self.on_load(uri)
        self.uri = uri
        return "bad" not in uri

    def play(self):
        self.playing = self.uri
        self.report(PlaybackEvent.TRACK_START, uri=self.uri)

    def _stop(self):
        was, self.playing = self.playing, None
        return was is not None

    def end(self):
        uri, self.playing = self.playing, None
        self.report(PlaybackEvent.END_OF_MEDIA, uri=uri)

    # the Spotify plugin also changes the volume of a playing device only
    def lower_volume(self):
        if self.playing:
            self.volume = "low"

    def restore_volume(self):
        if self.playing:
            self.volume = "normal"

    pause = resume = lambda self: None


class Rig:
    def __init__(self, autoplay):
        self.bus = FakeBus()
        self.player = OCPMediaPlayer(self.bus, config={
            "enable_mpris": False, "autoplay": autoplay,
            "history": {"enabled": False}})
        self.player.invalid_stream_delay = 0.05
        self.service = self.player.audio_service
        self.web, self.file = (Backend(self.bus, "web", "http"),
                               Backend(self.bus, "file", "file"))
        self.service.services = [self.web, self.file]
        self.player.video_service.services = []
        self.player.web_service.services = []
        for backend in self.service.services:
            backend.bind_event_reporter(
                partial(self.service._handle_backend_event, backend))
        self.dialogs, self.sent = [], []
        self.player.media._dialog_listeners.append(
            lambda dialog, data, message: self.dialogs.append(dialog))
        self.bus.on("message",
                    lambda m: self.sent.append(Message.deserialize(m)))

    def settle(self):
        assert self.player.dispatcher.settle()

    def wait_for_retry(self):
        """Pass the delay after a failure."""
        threading.Event().wait(0.3)
        self.settle()

    def send(self, message):
        self.bus.emit(message)
        self.settle()
        self.service.play_start_time -= 5  # pass the one-second start guard

    def held(self, *steps):
        """Run *steps* while the dispatcher is busy, so that each report
        lands behind the command before it."""
        block = threading.Event()
        self.player.dispatcher.submit(lambda: block.wait(5))
        for step in steps:
            step()
        block.set()
        self.settle()

    def assert_silent_and_playing(self, uri):
        assert self.player.now_playing.uri == uri
        assert self.player.state == PlayerState.PLAYING
        assert "track_failed" not in self.dialogs
        assert ERROR_SOUND not in [m.msg_type for m in self.sent]


@pytest.fixture(params=[True])
def rig(request):
    r = Rig(autoplay=request.param)
    yield r
    r.player.shutdown()


@pytest.fixture
def extraction(monkeypatch):
    """An event. A stream extraction waits while it is cleared."""
    validate, release = OCPMediaPlayer.validate_stream, threading.Event()
    release.set()

    def held(self):
        release.wait(5)
        return validate(self)

    monkeypatch.setattr(OCPMediaPlayer, "validate_stream", held)
    yield release
    release.set()


autoplay_on_and_off = pytest.mark.parametrize("rig", [True, False], indirect=True)


def play(*names):
    tracks = [{"uri": n if ":" in n else f"http://x/{n}", "title": n,
               "playback": 2} for n in names]
    return Message("ovos.common_play.play",
                   {"media": tracks[0], "playlist": tracks})


def test_a_failed_load_does_not_stop_a_later_play(rig):
    later = play("good", "other")
    rig.web.on_load = lambda uri: "bad" in uri and rig.bus.emit(later)
    rig.send(play("bad"))
    rig.wait_for_retry()
    assert rig.web.loads == ["http://x/bad", "http://x/good"]
    rig.assert_silent_and_playing("http://x/good")


def test_an_error_does_not_stop_a_later_play(rig):
    rig.send(play("a"))
    rig.held(lambda: rig.bus.emit(play("good", "other")),
             lambda: rig.web.report(PlaybackEvent.ERROR, uri="http://x/a",
                                    error="lost"))
    rig.wait_for_retry()
    assert rig.web.loads == ["http://x/a", "http://x/good"]
    rig.assert_silent_and_playing("http://x/good")


def test_a_natural_end_does_not_advance_past_a_later_play(rig):
    rig.send(play("a"))
    rig.held(lambda: rig.bus.emit(play("good", "other")), rig.web.end)
    assert rig.web.loads == ["http://x/a", "http://x/good"]
    rig.assert_silent_and_playing("http://x/good")


def test_an_end_during_the_extraction_of_the_next_track(rig, monkeypatch):
    rig.send(play("a", "b"))
    extracting, release = threading.Event(), threading.Event()
    validate = OCPMediaPlayer.validate_stream

    def slow(self):
        extracting.set()
        release.wait(5)
        return validate(self)

    monkeypatch.setattr(OCPMediaPlayer, "validate_stream", slow)
    rig.bus.emit(Message("ovos.common_play.next"))
    assert extracting.wait(5)
    rig.web.end()
    rig.player.dispatcher.call(lambda: None)
    release.set()
    rig.settle()
    rig.assert_silent_and_playing("http://x/b")
    assert "queue_finished" not in rig.dialogs


@pytest.mark.parametrize("stop", [
    lambda rig: rig.bus.emit(Message("ovos.common_play.stop")),
    lambda rig: rig.player.dispatcher.submit(rig.player.stop)],
    ids=["bus", "mpris"])
def test_a_failure_after_a_stop_is_silent(rig, stop):
    rig.web.on_load = lambda uri: stop(rig)
    rig.send(play("bad", "other"))
    rig.wait_for_retry()
    assert rig.web.loads == ["http://x/bad"]
    assert rig.player.state == PlayerState.STOPPED
    assert rig.dialogs == []
    assert ERROR_SOUND not in [m.msg_type for m in rig.sent]


def test_a_natural_end_after_a_stop_of_the_same_play(rig):
    rig.send(play("a", "b"))
    rig.held(lambda: rig.player.dispatcher.submit(rig.player.stop), rig.web.end)
    assert rig.player.media_state == MediaState.END_OF_MEDIA
    assert rig.web.loads == ["http://x/a"]


def test_a_stop_in_the_first_second_leaves_no_media(rig):
    rig.bus.emit(play("a"))
    rig.settle()
    rig.bus.emit(Message("ovos.common_play.stop"))
    threading.Event().wait(1.3)  # the backend stops when the second ends
    rig.settle()
    assert rig.web.playing is None
    assert rig.player.media_state == MediaState.NO_MEDIA


@autoplay_on_and_off
@pytest.mark.parametrize("uri", ["nope://x/unknown-scheme", "http://x/bad",
                                 "file:///bad"])
def test_a_play_that_fails_stops_the_old_track(rig, uri):
    rig.send(play("a"))
    assert rig.web.playing == "http://x/a"
    rig.send(play(uri))
    assert rig.web.playing is None
    assert rig.player.state == PlayerState.STOPPED
    assert rig.dialogs.count("track_failed") == 1


def test_a_play_without_a_backend_stops_the_old_track(rig):
    rig.service.services = [rig.web]
    rig.send(play("a"))
    rig.send(play("file:///b"))
    assert rig.web.playing is None
    assert rig.player.state == PlayerState.STOPPED


def test_a_play_on_another_backend_stops_the_old_track(rig):
    rig.send(play("a"))
    rig.send(play("file:///b"))
    assert (rig.web.playing, rig.file.playing) == (None, "file:///b")
    rig.assert_silent_and_playing("file:///b")


def test_an_audio_fallback_stops_the_old_video(rig):
    """No video backend plays the second uri, so its sound plays as audio."""
    screen = Backend(rig.bus, "screen", "http")
    service = rig.player.video_service
    service.services = [screen]
    screen.bind_event_reporter(partial(service._handle_backend_event, screen))
    video = {"title": "t", "playback": PlaybackType.VIDEO}
    rig.send(Message("ovos.common_play.play",
                     {"media": {**video, "uri": "http://x/a"}}))
    assert screen.playing == "http://x/a"

    video_at_load = []
    rig.file.on_load = lambda uri: video_at_load.append(screen.playing)
    rig.send(Message("ovos.common_play.play",
                     {"media": {**video, "uri": "file:///b"}}))
    assert video_at_load == [None]
    assert (screen.playing, rig.file.playing) == (None, "file:///b")
    assert rig.player.now_playing.playback == PlaybackType.AUDIO
    rig.assert_silent_and_playing("file:///b")


@pytest.mark.parametrize("uri", [
    "nope://x/unknown-scheme", "http://x/bad", "file:///bad", "file:///b"])
def test_a_play_that_ends_a_track_restores_its_volume(rig, uri):
    rig.send(play("a"))
    rig.service.lower_volume()
    assert rig.web.volume == "low"
    rig.send(play(uri))
    assert rig.web.playing is None
    assert rig.web.volume == "normal"


def test_an_mpris_takeover_keeps_the_external_track(rig):
    rig.send(play("a", "b"))
    rig.send(Message("ovos.common_play.mpris.now_playing",
                     {"external_player": "org.mpris.MediaPlayer2.x",
                      "title": "external"}))
    assert rig.web.playing is None
    assert rig.web.loads == ["http://x/a"]
    assert rig.player.now_playing.title == "external"
    assert rig.player.state == PlayerState.PLAYING


@pytest.mark.parametrize("name", ["good", "nope://x/unknown-scheme"])
def test_an_mpris_takeover_ends_a_running_extraction(rig, extraction, name):
    extraction.clear()
    rig.bus.emit(play(name, "other"))
    rig.bus.emit(Message("ovos.common_play.mpris.now_playing",
                         {"external_player": "org.mpris.MediaPlayer2.x",
                          "title": "external"}))
    extraction.set()
    rig.settle()
    rig.wait_for_retry()
    assert rig.web.loads == []
    assert rig.dialogs == []
    assert rig.player.now_playing.title == "external"
    assert rig.player.state == PlayerState.PLAYING


@pytest.mark.parametrize("old_track", [True, False])
def test_an_mpris_stop_during_an_extraction_leaves_no_media(rig, extraction,
                                                            old_track):
    if old_track:
        rig.send(play("a"))
    extraction.clear()
    rig.bus.emit(play("b"))
    rig.player.dispatcher.submit(rig.player.stop)  # as the MPRIS Stop does
    rig.player.dispatcher.call(lambda: None)
    assert rig.player.media_state == MediaState.NO_MEDIA
    extraction.set()
    rig.settle()
    assert rig.web.playing is None
    assert "http://x/b" not in rig.web.loads
    assert rig.player.now_playing.title != "b"
    assert (rig.player.state, rig.player.media_state) \
        == (PlayerState.STOPPED, MediaState.NO_MEDIA)


def test_a_report_of_another_player_is_handled(rig):
    """Only the mark of this player can be stale."""
    rig.send(play("a", "b"))
    rig.send(Message(MEDIA_STATE, {"state": MediaState.END_OF_MEDIA},
                     {"_ocp_play": ["another player", 99]}))
    assert rig.web.loads == ["http://x/a", "http://x/b"]


def test_the_mark_is_only_on_media_states(rig):
    rig.send(play("a", "b"))
    rig.web.end()
    rig.settle()
    rig.send(Message("ovos.common_play.stop"))
    marked = {m.msg_type for m in rig.sent if "_ocp_play" in m.context}
    assert marked == {MEDIA_STATE}


def stop_in_the_first_second(rig):
    rig.bus.emit(play("a"))
    rig.settle()
    rig.bus.emit(Message("ovos.common_play.stop", {}, {"source": "client-b"}))
    rig.settle()
    assert rig.web.playing == "http://x/a"  # the stop waits
    return rig.service._deferred_stop_timer


def stop_acknowledgements(rig):
    return [m.context.get("destination") for m in rig.sent
            if m.msg_type == "mycroft.stop.handled"]


def test_a_late_stop_does_not_stop_a_later_play(rig):
    """The timer of the stop can run when the new play cancels it."""
    timer = stop_in_the_first_second(rig)
    rig.send(play("good", "other"))
    timer.function(*timer.args)
    rig.settle()
    assert rig.web.playing == "http://x/good"
    rig.assert_silent_and_playing("http://x/good")
    assert stop_acknowledgements(rig) == []


def test_a_late_stop_during_the_extraction_of_a_later_play(rig, extraction):
    """It stops the old track, answers its own request, and the new track
    plays."""
    timer = stop_in_the_first_second(rig)
    extraction.clear()
    rig.bus.emit(play("good", "other"))
    timer.join(3)
    assert rig.web.playing is None
    assert stop_acknowledgements(rig) == ["client-b"]
    extraction.set()
    rig.settle()
    assert rig.web.playing == "http://x/good"
    rig.assert_silent_and_playing("http://x/good")
    assert stop_acknowledgements(rig) == ["client-b"]
