import copy
import math
import uuid
from typing import List, Optional, Union

from ovos_bus_client import MessageBusClient
from ovos_config import Configuration
from ovos_media.media_backends import AudioService, VideoService, WebService
from ovos_media.media_backends.base import PLAY_CONTEXT_KEY
from ovos_media.mpris import OcpMprisExporter
from ovos_media.bus.api import OCPBusApi
from ovos_media.catalog import LikedSongsStore, MediaCatalog, PlayHistoryStore
from ovos_media.bus.schemas import decode_seek, validated_entries
from ovos_media.player.events import BackendEventsMixin
from ovos_media.player.handlers import BusHandlersMixin
from ovos_media.player.policy import QueuePolicyMixin
from ovos_media.player.collection_names import COLLECTION_ALIASES  # noqa: F401 public path
from ovos_media.player.queue import AllFailed, PlayQueue, QueueEnd
from ovos_media.player.now_playing import NowPlaying
from ovos_media.player.adapters import OPMBackendAdapter, SkillPlayerAdapter
from ovos_media.player.roster import PlayerRoster
from ovos_media.player.dispatcher import Dispatcher, PlayerSnapshot
from ovos_plugin_manager.ocp import load_stream_extractors
from ovos_utils.log import LOG
from ovos_bus_client.message import Message
from ovos_utils.ocp import Playlist
from ovos_utils.ocp import PlayerState, LoopState, PlaybackType, PlaybackMode, TrackState, MediaState, \
    MediaEntry, PluginStream, dict2entry

# ovoscope's OCPPlayerHarness patches this name to build a player without a
# real catalog.
OCPMediaCatalog = MediaCatalog


class OCPMediaPlayer(BackendEventsMixin, QueuePolicyMixin, BusHandlersMixin):
    """The OCP virtual media player: the queue, now playing and the
    playback state of every backend it drives."""

    def __init__(self, bus: MessageBusClient, config: Optional[dict] = None,
                 validate_source: Optional[bool] = None, likes=None,
                 history=None) -> None:
        self.bus = bus
        # A falsy config means Configuration(), which _cfg() re-reads for
        # hot keys. Cold keys are read once from self.ocp_config.
        self._live_config = not config
        self.ocp_config = config or Configuration().get("media", {})
        self._validate_source_override: Optional[bool] = validate_source

        self.state: PlayerState = PlayerState.STOPPED
        self.media_state: MediaState = MediaState.NO_MEDIA
        self.track_history: dict = {}  # uri -> play count
        # a disabled history store is never opened, so it never touches disk
        history_cfg = self.ocp_config.get("history", {})
        if history is None and history_cfg.get("enabled", True):
            history = PlayHistoryStore(max_entries=history_cfg.get("max_entries", 500))
        self.media: MediaCatalog = OCPMediaCatalog(
            bus=bus, likes=likes if likes is not None else LikedSongsStore(),
            history=history)
        self._init_runtime_state()
        self.loop_state = LoopState.NONE
        self.shuffle = False
        self.playlist: PlayQueue = self._queue

        self.now_playing: NowPlaying = NowPlaying(bus, player=self)
        # on_stop reports a stop this player did not command (a skill that
        # stops a backend service directly)
        self.audio_service = AudioService(bus, on_stop=self._on_backend_stop,
                                          on_external_event=self._on_backend_external_event,
                                          play_message_provider=lambda: self._play_message)
        self.video_service = VideoService(bus, on_stop=self._on_backend_stop,
                                          on_external_event=self._on_backend_external_event,
                                          play_message_provider=lambda: self._play_message)
        self.web_service = WebService(bus, on_stop=self._on_backend_stop,
                                      on_external_event=self._on_backend_external_event,
                                      play_message_provider=lambda: self._play_message)
        self.mpris: Optional[OcpMprisExporter] = None

        manage_players = self.ocp_config.get("manage_external_players", False)
        if self.ocp_config.get("enable_mpris", True) is False:
            LOG.info("MPRIS integration is disabled")
        else:
            self.mpris = OcpMprisExporter(self, config=self.ocp_config,
                                          manage_players=manage_players)

        self.bus_api = OCPBusApi(bus, player=self)
        self.publish_snapshot()
        self._report_to_core()

    def _cfg(self, key, default=None):
        """A "media" config key: live from Configuration(), or from the
        config dict given to the constructor."""
        if self._live_config:
            return Configuration().get("media", {}).get(key, default)
        return self.ocp_config.get(key, default)

    @property
    def validate_source(self) -> bool:
        """True: playback handlers act only on the default session.

        An explicit value (constructor or assignment) wins over the live
        ``media.validate_source`` config; assigning None returns to config.
        hivemind-media-player sets False in code, and a config file must
        not override that.
        """
        if self._validate_source_override is not None:
            return self._validate_source_override
        return self._cfg("validate_source", True)

    @validate_source.setter
    def validate_source(self, value: bool) -> None:
        self._validate_source_override = value

    def _report_to_core(self) -> None:
        """Broadcast the supported SEIs and the initial status."""
        self.handle_get_SEIs(Message("ovos.common_play.SEI.get"))
        self.handle_status(Message("ovos.common_play.status"))

    def _init_runtime_state(self) -> None:
        """In-memory playback state. Tests call it on a player built
        without __init__."""
        self._paused_on_duck: bool = False
        # the 'ovos.common_play.play' Message of the current playback; the
        # reports and dialogs of that playback carry its session (OCP-1 §4)
        self._play_message: Optional[Message] = None
        # False when the play request set "announce_end": false: its sender
        # speaks the end of the queue itself.
        self._announce_end: bool = True
        # every command that mutates this player runs here, one at a time
        self.dispatcher: Dispatcher = Dispatcher()
        self.dispatcher.post_hook = self.publish_snapshot
        self._snapshot: PlayerSnapshot = PlayerSnapshot()
        # True between a stop and the next play(). OPM backends emit
        # END_OF_MEDIA on stop, and a stop must not advance the queue.
        self._stop_requested: bool = False
        # [origin, generation] of the current playback. Its media.state
        # reports carry it, so that a late one does not act on a later
        # playback. The origin tells two players on one bus apart.
        self._play_mark: list = [uuid.uuid4().hex, 0]
        self._queue: PlayQueue = PlayQueue(title="Search Results")
        # seconds before the retry after an invalid stream
        self.invalid_stream_delay: float = 3.0
        # "track_failed" is spoken once until a track plays or reset()
        self._track_failed_spoken: bool = False
        # "cannot_seek" is spoken once until a track plays or reset(): a seekbar drag sends
        # many seeks
        self._cannot_seek_spoken: bool = False
        # "no_playback_backend" is spoken once per player
        self._no_backend_dialog_spoken: bool = False
        # adapters look up their service on this player at call time, so
        # services assigned after this call still work
        self.roster: PlayerRoster = PlayerRoster([
            OPMBackendAdapter("opm:audio", self, "audio_service"),
            OPMBackendAdapter("opm:video", self, "video_service"),
            OPMBackendAdapter("opm:web", self, "web_service"),
            SkillPlayerAdapter(self),
        ])

    @property
    def _current_entry(self) -> Optional[MediaEntry]:
        return self._queue.current

    @_current_entry.setter
    def _current_entry(self, entry: Optional[MediaEntry]):
        self._queue.current = entry

    @property
    def _failed_uris(self) -> set:
        return self._queue.failed

    def publish_snapshot(self) -> PlayerSnapshot:
        """Called after every dispatched command."""
        self._snapshot = PlayerSnapshot.of(self)
        return self._snapshot

    @property
    def snapshot(self) -> PlayerSnapshot:
        """The view queries answer from. On the dispatcher thread the
        published snapshot is stale, so it reads live state."""
        if self.dispatcher.on_thread():
            return PlayerSnapshot.of(self)
        return self._snapshot

    @property
    def active_skill(self) -> str:
        return self.now_playing.skill_id

    @active_skill.setter
    def active_skill(self, val):
        self.now_playing.skill_id = val

    @property
    def playback_type(self) -> PlaybackType:
        if self.now_playing:
            return self.now_playing.playback

    @playback_type.setter
    def playback_type(self, val):
        assert isinstance(val, PlaybackType)
        if self.now_playing:
            self.now_playing.playback = val

    @property
    def tracks(self) -> List[MediaEntry]:
        if self.playlist:
            return self.playlist.entries
        return []

    @property
    def search_results(self) -> List[MediaEntry]:
        return self.media.search_playlist.entries

    def _notify_dialog(self, dialog: str, data: Optional[dict] = None) -> None:
        """A dialog of the current playback, spoken on its session."""
        self.media.notify_dialog(dialog, data, self._play_message)

    def _play_msg_or_default(self, topic: str, data: Optional[dict] = None) -> Message:
        """A Message on the current playback's session, else on the default
        session (OCP-1 §4)."""
        if self._play_message is not None:
            return self._play_message.forward(topic, data)
        return Message(topic, data)

    def _supersede_playback(self) -> None:
        """Make every media.state report sent so far stale."""
        origin, generation = self._play_mark
        self._play_mark = [origin, generation + 1]

    def _emit_media_state(self, state: MediaState) -> None:
        msg = self._play_msg_or_default("ovos.common_play.media.state",
                                        {"state": state})
        msg.context = {**msg.context, PLAY_CONTEXT_KEY: self._play_mark}
        self.bus.emit(msg)

    def set_media_state(self, state: MediaState):
        if not isinstance(state, MediaState):
            raise TypeError(f"Expected MediaState and got: {state}")
        if state == self.media_state:
            return
        self.media_state = state
        self._emit_media_state(state)

    def set_player_state(self, state: PlayerState):
        if not isinstance(state, PlayerState):
            raise TypeError(f"Expected PlayerState and got: {state}")
        if state == self.state:
            return
        self.state = state
        self.bus.emit(self._play_msg_or_default("ovos.common_play.player.state",
                                                 {"state": state}))
        state2str = {PlayerState.PLAYING: "Playing",
                     PlayerState.PAUSED: "Paused",
                     PlayerState.STOPPED: "Stopped"}
        if self.mpris:
            # MPRIS getters read the snapshot: publish it before the signal,
            # or a client that reads PlaybackStatus on it gets the old state
            self.publish_snapshot()
            can_seek = self._resolve_can_seek(self.playback_type)
            self.mpris.update_props(
                {"CanPause": state == PlayerState.PLAYING,
                 "CanPlay": state == PlayerState.PAUSED,
                 "PlaybackStatus": state2str[state],
                 "CanSeek": bool(self.roster.route("seek", self.playback_type,
                                                    can_seek=can_seek))})
        self.handle_status(self._play_msg_or_default("ovos.common_play.status"))

    def set_now_playing(self, track: Union[dict, MediaEntry, Playlist]):
        """Make *track* now playing and add it to the playlist."""
        album = ""
        if isinstance(track, dict):
            album = track.get("album") or ""  # from_dict drops it
            track = MediaEntry.from_dict(track)
        if not isinstance(track, (MediaEntry, Playlist)):
            raise ValueError(f"Expected MediaEntry, but got: {track}")

        if self.now_playing.playback == PlaybackType.MPRIS and \
                track.playback != PlaybackType.MPRIS:
            self.playlist.clear()

        self.now_playing.reset()
        # identity finds the entry when its uri is duplicated in the queue
        # or cleared by the END_OF_MEDIA reset
        self._current_entry = track if isinstance(track, MediaEntry) else None
        if isinstance(track, MediaEntry):
            self.now_playing.update(track)
            if album:
                self.now_playing.album = album
            if track not in self.playlist:  # compared by uri
                self.playlist.add_entry(track)
        elif isinstance(track, Playlist):
            self.playlist.clear()
            for entry in track:
                self.playlist.add_entry(entry)
            self.now_playing.update(self.playlist[0])
            self._current_entry = self.playlist[0]

        if track.playback == PlaybackType.MPRIS:
            self.playlist.clear()
            self.playlist.add_entry(track)
        else:
            self.playlist.goto_track(self.now_playing)
            if isinstance(track, MediaEntry) and \
                    all(e is not track for e in self.playlist):
                # a request entry that matched a queue leaf by uri: track
                # the leaf, so queue steps know where playback is
                self._current_entry = self.playlist[self.playlist.position]

        if self.mpris:
            can_seek = self._resolve_can_seek(self.now_playing.playback)
            self.mpris.update_props(
                {"Metadata": self.now_playing.mpris_metadata,
                 "CanSeek": bool(self.roster.route(
                     "seek", self.now_playing.playback, can_seek=can_seek))}
            )
        self.handle_status(self._play_msg_or_default("ovos.common_play.status"))

    def set_external_now_playing(self, data: dict):
        """Show the track of an external MPRIS player as now playing,
        without a backend.

        *data* keys: ``external_player`` (or ``skill_id``), the MPRIS bus
        name; ``title``, ``artist``, ``album``, ``image``, ``length`` (ms), optional
        ``skill_icon``; ``state``: "Playing" (default), "Paused" or
        "Stopped".
        """
        player_id = data.get("external_player") or data.get("skill_id")
        if not player_id:
            LOG.warning("external MPRIS now_playing with no player id; ignoring")
            return
        state = data.get("state") or "Playing"

        # stop our own backends when a different external player starts,
        # before active_skill changes to it
        is_new_external = (self.playback_type != PlaybackType.MPRIS or
                           self.active_skill != player_id)
        if state == "Playing" and is_new_external:
            self.handle_MPRIS_takeover()

        self.active_skill = player_id
        self.playback_type = PlaybackType.MPRIS

        data = dict(data)
        data.setdefault("skill_id", player_id)
        # dict2entry refuses an entry without a uri, and some players
        # report none
        data.setdefault("uri", f"mpris://{player_id}")
        data["playback"] = PlaybackType.MPRIS
        data["status"] = TrackState.PLAYING_MPRIS
        data["bg_image"] = (data.get("bg_image") or data.get("image")
                            or data.get("thumbnail"))

        # metadata first, so each state report shows the right track
        self.set_now_playing(data)
        if state == "Paused":
            self.set_player_state(PlayerState.PAUSED)
            self.set_media_state(MediaState.BUFFERED_MEDIA)
        elif state == "Stopped":
            self.set_player_state(PlayerState.STOPPED)
            self.set_media_state(MediaState.END_OF_MEDIA)
        else:  # Playing
            self.set_player_state(PlayerState.PLAYING)
            self.set_media_state(MediaState.BUFFERED_MEDIA)

    def _resolve_preferred_service(self, media_service):
        """The first loaded backend of *media_service* whose name or alias
        is in its preferred list (``preferred_audio_services`` when it has
        none), or None."""
        preferred_names = media_service.get_preferred_players() or \
                          self._cfg("preferred_audio_services", [])
        if not preferred_names:
            return None
        for name in preferred_names:
            for backend in media_service.services:
                if backend.name == name or name in backend.aliases:
                    return backend
        return None

    def _playback_mode(self) -> Optional[PlaybackMode]:
        """``playback_mode`` from config, as a member or its name."""
        mode = self.ocp_config.get("playback_mode")
        if isinstance(mode, str):
            try:
                return PlaybackMode[mode.upper()]
            except KeyError:
                LOG.warning(f"Unknown playback_mode: {mode!r}")
                return None
        if isinstance(mode, PlaybackMode):
            return mode
        return None

    def validate_stream(self) -> bool:
        """True when the now_playing stream can be extracted."""
        if self.playback_type not in [PlaybackType.SKILL,
                                      PlaybackType.UNDEFINED,
                                      PlaybackType.MPRIS]:
            try:
                allowed_schemes = (self.audio_service.claimed_schemes() |
                                   self.video_service.claimed_schemes() |
                                   self.web_service.claimed_schemes())
                self.now_playing.extract_stream(allowed_schemes=allowed_schemes)
            except Exception as e:
                LOG.exception(e)
                return False
            if self._playback_mode() == PlaybackMode.FORCE_AUDIO:
                self.now_playing.playback = PlaybackType.AUDIO

        return True

    def handle_get_SEIs(self, message: Message):
        """Report the StreamExtractorIds, the prefix in "{SEI}//{uri}"
        entries, eg. "youtube//https://youtube.com/watch?v=...". The uri is
        extracted at play time."""
        xtract = load_stream_extractors()  # cached singleton
        self.bus.emit(message.response({"SEI": xtract.supported_seis}))

    def play_media(self, track: Union[dict, MediaEntry],
                   disambiguation: List[Union[dict, MediaEntry]] = None,
                   playlist: List[Union[dict, MediaEntry]] = None,
                   message: Optional[Message] = None):
        """Replace the current playback with *track*.

        @param disambiguation: the search results
        @param playlist: the new queue
        @param message: the 'ovos.common_play.play' Message, or None. It is
            always stored, so a play without one does not inherit the
            session of an earlier play.
        """
        self._play_message = message
        self._announce_end = message is None or \
            message.data.get("announce_end", True) is not False
        if isinstance(track, dict):
            # dict2entry, because the bus also sends playlist and
            # extractor_id dicts, which from_dict reads wrong
            try:
                track = dict2entry(track)
            except Exception as e:
                LOG.warning(f"Ignoring play request, track can not be "
                            f"represented as a valid media entry: {e}")
                # only an in-process caller gets here: the bus edge rejects
                # these payloads first
                return
            LOG.debug(f"deserialized: {track}")

        if isinstance(track, Playlist):
            playlist = track
            track = track[0]
        elif not isinstance(track, (MediaEntry, PluginStream)):
            LOG.warning(f"Ignoring play request, track can not be "
                        f"represented as a valid media entry: {track!r}")
            return
        if isinstance(track, PluginStream):
            # the queue takes MediaEntry; extract_stream() resolves the uri
            track = track.as_media_entry

        if self.mpris:
            self.mpris.stop()

        if not self._no_backend_dialog_spoken and not (
                self.audio_service.services or self.video_service.services or
                self.web_service.services):
            self._no_backend_dialog_spoken = True
            self.media.notify_dialog("no_playback_backend")

        if disambiguation:
            valid_disambiguation = validated_entries(disambiguation)
            if valid_disambiguation:
                # the payload is the complete candidate set
                self.media.search_playlist.replace(valid_disambiguation)
                self.media.search_playlist.sort_by_conf()
        if playlist:
            valid_playlist = validated_entries(playlist)
            if valid_playlist:
                self.playlist.replace(valid_playlist)
        if track in self.playlist:
            self.playlist.goto_track(track)
        self.set_now_playing(track)
        self.play()

    def play(self):
        """Start playback of now_playing."""
        if self.mpris and not self.mpris.stop_event.is_set():
            self.mpris.stop()

        # handle_player_media_update drops a repeated state: without this
        # reset a second INVALID_MEDIA in a row is lost and the skip chain
        # stops
        self.media_state = MediaState.LOADING_MEDIA
        self._stop_requested = False
        self._supersede_playback()
        epoch = self.dispatcher.bump_epoch()  # drop a pending invalid-stream retry

        # a stale BaseMediaService.current would let a later LOADED_MEDIA
        # revive the old backend next to the new one
        self.roster.deactivate_others(self.playback_type)

        self.media.likes.increment_play_count(self.now_playing.uri)

        if self.dispatcher.immediate or self.playback_type in [
                PlaybackType.SKILL, PlaybackType.UNDEFINED, PlaybackType.MPRIS]:
            # Direct callers and playback types without stream extraction
            # keep the synchronous contract.
            self._play_validated(epoch, self.validate_stream(), None)
            return

        # Capture on the command thread: a later play must not change the
        # track that this extraction resolves.
        player = copy.copy(self)
        player.now_playing = copy.copy(self.now_playing)
        self.dispatcher.submit_background(
            player._validate_stream_off_thread,
            lambda result: self._play_validated(epoch, *result))

    def _validate_stream_off_thread(self):
        """Validate the track captured by play(), off the command thread."""
        try:
            valid = self.validate_stream()
        except Exception as e:
            LOG.exception(e)
            valid = False
        return valid, self.now_playing

    def _play_validated(self, epoch: int, valid: bool,
                        extracted: Optional[NowPlaying]) -> None:
        """Commit an extraction result only while its play is current."""
        if epoch != self.dispatcher.epoch:
            LOG.debug("Dropping a stream result from a superseded play")
            return
        if not valid:
            LOG.warning("Stream Validation Failed")
            # handle_player_media_update speaks track_failed, stops, and
            # retries only with autoplay on
            self._emit_media_state(MediaState.INVALID_MEDIA)
            return

        if extracted is not None:
            self.now_playing.update(extracted.as_dict)
            self.now_playing.original_uri = extracted.original_uri

        # only a valid track goes into the history
        if self.ocp_config.get("history", {}).get("enabled", True):
            self.media.history.record_play(self.now_playing.as_dict)

        uri = self.now_playing.uri
        self.track_history[uri] = self.track_history.get(uri, 0) + 1

        LOG.debug(f"Requesting playback: {self.playback_type}")
        adapter, playback_type = self.roster.select(self.playback_type,
                                                    self.now_playing.uri)
        if playback_type != self.playback_type:
            # demoted to audio because no video/web backend claimed the uri
            self.now_playing.playback = playback_type
        if adapter is None:
            self._emit_media_state(MediaState.INVALID_MEDIA)
        else:
            adapter.play(self.now_playing.uri)

        if self.mpris:
            self.mpris.update_props({"CanGoNext": self.can_next})
            self.mpris.update_props({"CanGoPrevious": self.can_prev})
            can_seek = self._resolve_can_seek(playback_type)
            self.mpris.update_props(
                {"CanSeek": bool(self.roster.route("seek", playback_type,
                                                    can_seek=can_seek))})

        if self.media_state != MediaState.INVALID_MEDIA:
            # a synchronous emit above can already have set INVALID_MEDIA
            # and STOPPED; do not overwrite that
            self.set_player_state(PlayerState.PLAYING)

    def play_next(self, finished_uri: str = None):
        """Play the next track of the merged queue.

        @param finished_uri: uri of the track that ended, captured before
            the end-of-media reset; a locator fallback only.
        """
        if self.playback_type == PlaybackType.MPRIS:
            if self.mpris and self.mpris.manage_players:
                self.mpris.play_next()
            else:
                LOG.warning("MPRIS external player control is disabled; install ovos-media-plugin-mpris to enable it")
            return
        elif self.playback_type == PlaybackType.SKILL:
            LOG.debug("Defer playing next track to skill")
            self.roster.get("skill").next()
            return

        if self.loop_state == LoopState.REPEAT_TRACK:
            uri = self.now_playing.uri if self.now_playing else None
            uri = uri or finished_uri or \
                  (self._current_entry.uri if self._current_entry else None)
            if uri and uri in self._failed_uris:
                LOG.warning("Repeat-track requested, but the track has failed "
                            "to load — stopping instead of retrying forever")
                self.set_player_state(PlayerState.STOPPED)
                self.media.notify_dialog("playback_failed")
                return
            LOG.debug("Repeating single track")
            if not self.now_playing.uri and self._current_entry:
                # the end-of-media reset emptied now_playing
                self.set_now_playing(self._current_entry)
            self.play()
            return

        if self.shuffle:
            LOG.debug("Shuffling")
            queue = self._merged_queue()
            if self._all_tracks_failed(queue):
                LOG.warning("Shuffle requested, but every track in the "
                            "queue failed to load — stopping instead of "
                            "shuffling forever")
                self.set_player_state(PlayerState.STOPPED)
                self.media.notify_dialog("playback_failed")
                return
            if self.play_shuffle(finished_uri):
                self.play()
            else:
                LOG.info("Requested next (shuffle), but there are no more "
                         "tracks in the queue")
                self._queue.played.clear()
                self.set_player_state(PlayerState.STOPPED)
                if self._announce_end:
                    self._notify_dialog("queue_finished")
                # cleared after the notify, which needs the session
                self._play_message = None
                self._announce_end = True
            return

        queue = self._merged_queue()
        selection = self._queue.select_next(
            queue, uri=self._locator_uri(finished_uri),
            position=self._locator_position())

        if isinstance(selection, AllFailed):
            LOG.warning("End of queue with repeat == True, but every track "
                        "failed to load — stopping instead of looping")
            self.set_player_state(PlayerState.STOPPED)
            self.media.notify_dialog("playback_failed")
            return
        elif not isinstance(selection, QueueEnd):
            idx = self._queue_index(queue, uri=finished_uri)
            if idx >= 0 and idx + 1 < len(queue):
                LOG.info(f"Next track: {selection.title!r} "
                         f"(queue index {idx + 1}/{len(queue) - 1})")
            else:
                LOG.info("End of queue, repeat == True — restarting from beginning")
            self.set_now_playing(selection)
        else:
            LOG.info("Requested next, but there are no more tracks in the queue")
            self.set_player_state(PlayerState.STOPPED)
            if self._announce_end:
                self._notify_dialog("queue_finished")
            self._play_message = None
            self._announce_end = True
            return
        self.play()

    def pause(self):
        LOG.debug(f"Pausing playback: {self.playback_type}")
        if self.playback_type == PlaybackType.MPRIS:
            if self.mpris and self.mpris.manage_players:
                self.mpris.pause()
        else:
            for adapter in self.roster.route("pause", self.playback_type):
                adapter.pause()
        self.set_player_state(PlayerState.PAUSED)
        self._paused_on_duck = False

    def resume(self):
        LOG.debug(f"Resuming playback: {self.playback_type}")
        if self.playback_type == PlaybackType.MPRIS:
            if self.mpris and self.mpris.manage_players:
                self.mpris.resume()
        else:
            for adapter in self.roster.route("resume", self.playback_type):
                adapter.resume()

        self.set_player_state(PlayerState.PLAYING)

    def _resolve_can_seek(self, playback_type: PlaybackType) -> bool:
        """SKILL playback seeks only when the skill declared ``can_seek``
        (OCP-1 §4.3.1); the roster decides for the other types."""
        if playback_type != PlaybackType.SKILL:
            return True
        return self.media.can_seek(self.now_playing.skill_id)

    @staticmethod
    def _milliseconds(value, source: str,
                      zero_is_unknown: bool = False) -> Optional[int]:
        """*value* as int milliseconds, or None when it says nothing.

        Plugins report floats (mpv: seconds * 1000). A bool, a non-number,
        inf, NaN or a negative value is dropped with a warning. A position
        of 0 is the start of the track; a length of 0 is unknown
        (MediaEntry.length defaults to 0), hence *zero_is_unknown*.

        @param source: what reported the value, named in the warning
        """
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)) \
                or not math.isfinite(value) or value < 0:
            LOG.warning(f"{source} reported {value!r}, which is not "
                        f"milliseconds; ignoring it")
            return None
        if zero_is_unknown and value == 0:
            return None
        return int(value)

    def _roster_milliseconds(self, verb: str, reading: str,
                             fallback: Optional[int],
                             zero_is_unknown: bool = False) -> Optional[int]:
        """The last usable *reading* ("position" or "length") of the
        players routed for *verb*, else *fallback*."""
        value = fallback
        for adapter in self.roster.route(verb, self.playback_type):
            reported = self._milliseconds(getattr(adapter, reading)(),
                                          f"{adapter.id}.{reading}()",
                                          zero_is_unknown)
            if reported is None:
                continue
            value = reported
        return value

    def seek(self, position: int):
        """Seek to *position* milliseconds. MPRIS playback, and SKILL
        playback without ``can_seek``, cannot seek."""
        for adapter in self._seek_adapters():
            adapter.seek(position)

    def _seek_adapters(self) -> list:
        """The players a seek reaches. With none, tell the user once per
        track."""
        # no lock: a skill that detaches after this check can only drop the
        # seek; SkillPlayerAdapter.seek() checks again
        can_seek = self._resolve_can_seek(self.playback_type)
        adapters = self.roster.route("seek", self.playback_type,
                                      can_seek=can_seek)
        if not adapters:
            LOG.warning(f"seek() is not supported for playback_type "
                        f"{self.playback_type}, ignoring")
            if not self._cannot_seek_spoken:
                self._cannot_seek_spoken = True
                self.media.notify_dialog("cannot_seek")
        return adapters

    def stop(self, message: Optional[Message] = None):
        """Stop playback and any search. *message* is the bus message that
        asked for it, if any."""
        # before the backends stop: they emit END_OF_MEDIA
        self._mark_stop_requested()
        self.bus.emit(Message("ovos.common_play.search.stop"))

        LOG.debug("Stopping playback")
        if self.playback_type == PlaybackType.MPRIS:
            if self.mpris:
                self.mpris.pause()
        else:
            for adapter in self.roster.route("stop", self.playback_type):
                try:
                    adapter.stop(message)
                except Exception:
                    LOG.exception(f"Failed to stop player {adapter.id}")
            if self.media_state == MediaState.LOADING_MEDIA \
                    and self.playback_type != PlaybackType.SKILL:
                # the stop dropped the stream in extraction, so no backend
                # reports on it. A skill never reports a media state.
                self.now_playing.on_end_of_media()
                self.set_media_state(MediaState.NO_MEDIA)
        self.set_player_state(PlayerState.STOPPED)
        if self._paused_on_duck:
            # restore_volume() does nothing when the volume is not low
            self.roster.get("opm:video").restore_volume()
            self.roster.get("opm:audio").restore_volume()
        self._paused_on_duck = False

    def stop_skill(self):
        self.roster.get("skill").stop()

    def reset(self):
        """Clear the media, the queue and the settings."""
        self._supersede_playback()
        self.now_playing.reset()
        self._current_entry = None
        self._failed_uris.clear()
        self._track_failed_spoken = False
        self._cannot_seek_spoken = False
        self.dispatcher.bump_epoch()
        self.playlist.clear()
        self.media.clear()
        if self.playback_type != PlaybackType.MPRIS:
            self.set_media_state(MediaState.NO_MEDIA)
        self.shuffle = False
        self.loop_state = LoopState.NONE
        self.set_player_state(PlayerState.STOPPED)
        # last: the emissions above carry the session of this playback
        self._play_message = None
        self._announce_end = True

    def shutdown(self):
        self.stop()
        if self.mpris:
            self.mpris.shutdown()
        self.media.shutdown()
        self.audio_service.shutdown()
        self.video_service.shutdown()
        self.web_service.shutdown()
        self.bus_api.shutdown()
        # last: no command may outlive the objects it drives
        self.dispatcher.shutdown()

    def handle_seek_request(self, message):
        seek = decode_seek(message.data)
        if seek is None:
            return
        if "seekValue" in seek:
            # absolute, from the GUI seekbar; can be negative or fractional
            self.seek(int(max(0, seek["seekValue"])))
            return
        # relative offset, from the bus api
        position = self._roster_milliseconds(
            "position_offset", "position",
            self._milliseconds(self.now_playing.position,
                               "now_playing.position"))
        if position is None:
            if self.playback_type == PlaybackType.SKILL:
                # only the skill can resolve the offset (OCP-1 §4.2.2, §4.3.1)
                for adapter in self._seek_adapters():
                    adapter.seek_relative(seek["seconds"])
                return
            LOG.debug("no track position is known, ignoring the relative seek")
            return
        self.seek(int(max(0, position + seek["seconds"] * 1000)))
