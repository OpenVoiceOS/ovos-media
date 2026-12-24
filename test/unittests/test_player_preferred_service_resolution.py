"""Tests for how a preferred_*_services name selects a loaded backend."""
import unittest
from unittest.mock import MagicMock, patch

from ovos_utils.ocp import PlayerState, MediaState, LoopState, PlaybackType


def _make_player():
    from ovos_media.player import OCPMediaPlayer

    with patch("ovos_media.player.AudioService"), \
         patch("ovos_media.player.VideoService"), \
         patch("ovos_media.player.WebService"), \
         patch("ovos_media.player.OcpMprisExporter"), \
         patch("ovos_media.player.Configuration", return_value={"media": {}}), \
         patch("ovos_media.player.OCPMediaCatalog"):
        p = OCPMediaPlayer.__new__(OCPMediaPlayer)
        p._init_runtime_state()
        p.ocp_config = {}
        p._live_config = False
        p._validate_source_override = True
        p.state = PlayerState.STOPPED
        p.loop_state = LoopState.NONE
        p.media_state = MediaState.NO_MEDIA
        p.shuffle = False
        p.track_history = {}
        p._paused_on_duck = False
        p.now_playing = MagicMock()
        p.now_playing.playback = PlaybackType.AUDIO
        p.playlist = MagicMock()
        p.media = MagicMock()
        p.audio_service = MagicMock()
        p.video_service = MagicMock()
        p.web_service = MagicMock()
        p.current = None
        p.mpris = None
        from ovos_utils.fakebus import FakeBus
        p.bus = FakeBus()
    return p


class _GoodBackend:
    name = "good"
    aliases = []


class TestResolvePreferredServiceNoMatch(unittest.TestCase):

    def test_no_match_returns_none(self):
        p = _make_player()
        media_service = MagicMock()
        media_service.get_preferred_players.return_value = ["nonexistent"]
        media_service.services = [_GoodBackend()]

        result = p._resolve_preferred_service(media_service)

        self.assertIsNone(result)


class TestResolvePreferredServiceNullConfig(unittest.TestCase):

    def test_null_preferred_list_resolves_to_none(self):
        for value in (None, False, 0, []):
            p = _make_player()
            p.ocp_config = {"preferred_audio_services": value}
            media_service = MagicMock()
            media_service.get_preferred_players.return_value = []
            media_service.services = [_GoodBackend()]
            self.assertIsNone(p._resolve_preferred_service(media_service), value)


class _FakePlugin:
    is_remote = False

    def __init__(self, config, bus):
        self.config = config

    def supported_uris(self):
        return ["file", "http"]

    def bind_event_reporter(self, reporter):
        pass


def _load(config, plugins):
    from ovos_media.media_backends.base import BaseMediaService
    from ovos_utils.fakebus import FakeBus
    return BaseMediaService(FakeBus(), "audio", lambda: plugins,
                            config=config)



class TestShortPluginName(unittest.TestCase):

    def test_short_name_selects_autoloaded_plugin(self):
        plugins = {"ovos-media-audio-plugin-cli": _FakePlugin,
                   "ovos-media-audio-plugin-mpv": _FakePlugin}
        svc = _load({"preferred_audio_services": ["mpv"]}, plugins)
        mpv = svc.services[1]
        self.assertEqual(mpv.name, "ovos-media-audio-plugin-mpv")
        self.assertEqual(mpv.aliases, ["ovos-media-audio-plugin-mpv", "mpv"])
        self.assertIs(_make_player()._resolve_preferred_service(svc), mpv)

    def test_configured_entry_without_aliases_gets_short_name_last(self):
        svc = _load({"audio_players": {
            "player": {"module": "ovos-media-audio-plugin-mpv"}}},
            {"ovos-media-audio-plugin-mpv": _FakePlugin})
        self.assertEqual(svc.services[0].aliases,
                         ["player", "ovos-media-audio-plugin-mpv", "mpv"])

    def test_short_name_equal_to_entry_name_is_not_repeated(self):
        svc = _load({"audio_players": {
            "mpv": {"module": "ovos-media-audio-plugin-mpv"}}},
            {"ovos-media-audio-plugin-mpv": _FakePlugin})
        self.assertEqual(svc.services[0].aliases,
                         ["mpv", "ovos-media-audio-plugin-mpv"])

    def test_own_aliases_are_kept_exactly(self):
        svc = _load({"audio_players": {
            "player": {"module": "ovos-media-audio-plugin-mpv",
                       "aliases": ["MPV"]}}},
            {"ovos-media-audio-plugin-mpv": _FakePlugin})
        self.assertEqual(svc.services[0].aliases, ["MPV"])

    def test_entry_name_without_plugin_part_gets_no_extra_alias(self):
        svc = _load({"autoload_backends": True}, {"my-mpv-backend": _FakePlugin})
        self.assertEqual(svc.services[0].aliases, ["my-mpv-backend"])


class TestUnknownPreferredNameWarning(unittest.TestCase):
    plugins = {"ovos-media-audio-plugin-mpv": _FakePlugin}

    def test_unknown_name_warns_once_at_load(self):
        with patch("ovos_media.media_backends.base.LOG") as base_log, \
                patch("ovos_media.player.LOG") as player_log:
            svc = _load({"preferred_audio_services": ["nosuch", "mpv"]},
                        self.plugins)
            p = _make_player()
            for _ in range(3):
                self.assertIs(p._resolve_preferred_service(svc),
                              svc.services[0])
        warnings = [c.args[0] for c in base_log.warning.call_args_list +
                    player_log.warning.call_args_list]
        self.assertEqual(warnings, [
            "preferred_audio_services: 'nosuch' matches no loaded backend - "
            "loaded names and aliases: "
            "['ovos-media-audio-plugin-mpv', 'mpv']"])

    def test_no_preferred_list_gives_no_warning(self):
        with patch("ovos_media.media_backends.base.LOG") as log:
            _load({"autoload_backends": True}, self.plugins)
        log.warning.assert_not_called()

if __name__ == "__main__":
    unittest.main()
