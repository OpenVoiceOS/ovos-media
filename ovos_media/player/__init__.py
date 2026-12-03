import math
from typing import List, Optional, Union

from ovos_bus_client import MessageBusClient
from ovos_config import Configuration
from ovos_media.media_backends import AudioService, VideoService, WebService
from ovos_media.mpris import OcpMprisExporter
from ovos_media.bus.api import OCPBusApi
from ovos_media.catalog import LikedSongsStore, MediaCatalog, PlayHistoryStore
from ovos_media.catalog.keywords import (RECENTLY_PLAYED_KEYWORDS,
                                         MOST_PLAYED_KEYWORDS)
from ovos_media.bus.schemas import (decode_media, decode_media_state,
                                    decode_playlist_tracks, decode_seek,
                                    decode_track_position, validated_entries)
from ovos_media.player.queue import (AllFailed, KeepCurrent, PlayQueue,
                                     QueueEnd)
from ovos_media.player.tree import Order, Repeat
from ovos_media.player.now_playing import NowPlaying
from ovos_media.player.adapters import OPMBackendAdapter, SkillPlayerAdapter
from ovos_media.player.roster import PlayerRoster
from ovos_media.player.dispatcher import Dispatcher, PlayerSnapshot
from ovos_plugin_manager.ocp import load_stream_extractors
from ovos_plugin_manager.templates.media import PlaybackEvent
from ovos_utils.log import LOG
from ovos_bus_client.message import Message
from ovos_utils.ocp import Playlist
from ovos_utils.ocp import PlayerState, LoopState, PlaybackType, PlaybackMode, TrackState, MediaState, \
    MediaEntry, PluginStream, dict2entry

# ovoscope's OCPPlayerHarness patches this name to build a player without a
# real catalog.
OCPMediaCatalog = MediaCatalog

# OCP-1 §4.4.3 collections, with the synonyms the keyword matcher is trained
# on. "liked songs" belongs to 'ovos.common_play.likes' (§4.4.2), so it is
# not listed here.
COLLECTION_ALIASES = {
    "recently played": RECENTLY_PLAYED_KEYWORDS,
    "most played": MOST_PLAYED_KEYWORDS,
}


def _resolve_collection_name(name) -> Optional[str]:
    """The canonical collection for *name*, case-insensitive, or None.
    *name* is unvalidated payload and can be any type."""
    if not name or not isinstance(name, str):
        return None
    name = name.strip().lower()
    for canonical, aliases in COLLECTION_ALIASES.items():
        if name == canonical or name in (a.lower() for a in aliases):
            return canonical
    return None


class OCPMediaPlayer:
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
    def shuffle(self) -> bool:
        return self._queue.root.order == Order.SHUFFLED

    @shuffle.setter
    def shuffle(self, value: bool):
        self._queue.root.order = Order.SHUFFLED if value else Order.SEQUENTIAL

    @property
    def loop_state(self) -> LoopState:
        """REPEAT is the root node's repeat policy; REPEAT_TRACK replays the
        current leaf and is no node policy."""
        if self._queue.repeat_track:
            return LoopState.REPEAT_TRACK
        if self._queue.root.repeat == Repeat.REPEAT:
            return LoopState.REPEAT
        return LoopState.NONE

    @loop_state.setter
    def loop_state(self, state: LoopState):
        self._queue.repeat_track = state == LoopState.REPEAT_TRACK
        self._queue.root.repeat = Repeat.REPEAT if state == LoopState.REPEAT \
            else Repeat.NONE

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

    def handle_status(self, message):
        self.bus.emit(message.response(self.snapshot.as_status_dict))

    def handle_disambiguation_query(self, message):
        """OCP-1 §4.4.2: the search candidates, best match first."""
        self.bus.emit(message.response(self.snapshot.as_disambiguation_dict))

    def handle_likes_query(self, message):
        """OCP-1 §4.4.2. The store has its own lock, so this reads it live."""
        entries = [e.as_dict for e in self.media.likes.as_entries()]
        self.bus.emit(message.response({"entries": entries}))

    def handle_collection_query(self, message):
        """OCP-1 §4.4.3. An unknown name or a disabled history store gives
        an empty list."""
        name = message.data.get("name", "")
        canonical = _resolve_collection_name(name)
        history = self.media.history
        entries = []
        if history is not None:
            if canonical == "recently played":
                entries = [e.as_dict for e in history.recent()]
            elif canonical == "most played":
                entries = [e.as_dict for e in history.most_played()]
        self.bus.emit(message.response({"name": name, "entries": entries}))

    def handle_like(self, message):
        uri = message.data.get("uri") or self.now_playing.original_uri
        if not uri:
            # an empty key would make an entry that unlike cannot remove
            LOG.warning("Cannot like: nothing is playing and no uri was given")
            self.media.notify_dialog("nothing_playing")
            return
        title = message.data.get("title") or self.now_playing.title
        image = message.data.get("image") or message.data.get("thumbnail") or self.now_playing.image
        artist = message.data.get("artist") or self.now_playing.artist
        self.media.likes.like(uri, title=title, artist=artist, image=image)
        self.media.notify_likes_changed()
        self.bus.emit(message.forward("mycroft.audio.play_sound",
                                      {"uri": "snd/acknowledge.mp3"}))

    def handle_unlike(self, message):
        uri = message.data.get("uri") or self.now_playing.original_uri
        if not uri:
            LOG.warning("Cannot unlike: nothing is playing and no uri was given")
            self.media.notify_dialog("nothing_playing")
            return
        if self.media.likes.unlike(uri):
            self.media.notify_likes_changed()
            self.bus.emit(message.forward("mycroft.audio.play_sound",
                                          {"uri": "snd/acknowledge.mp3"}))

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

    def _merged_queue(self) -> List[MediaEntry]:
        """The user queue, then the search results unless ``merge_search``
        is off, without duplicates."""
        return self._queue.merged(self.search_results,
                                  self.ocp_config.get("merge_search", True),
                                  user_entries=self.tracks)

    @property
    def next_track_preview(self):
        """What play_next() would select, as ``(entry, hint)``, without a
        change to the queue. The hint is "external" for MPRIS and SKILL
        playback and "shuffle" when shuffle is on, because the pick is
        random."""
        if self.playback_type in (PlaybackType.MPRIS, PlaybackType.SKILL):
            return None, "external"
        if not self._current_entry and not self.now_playing.uri:
            # nothing has loaded
            return None, None
        if self.loop_state == LoopState.REPEAT_TRACK:
            return (self._current_entry or self.now_playing.as_entry()), None
        if self.shuffle:
            return None, "shuffle"
        queue = self._merged_queue()
        selection = self._queue.select_next(
            queue, uri=self._locator_uri(), position=self._locator_position())
        if isinstance(selection, (QueueEnd, AllFailed)):
            return None, None
        return selection, None

    def _mark_stop_requested(self):
        """Flag a stop before the backends emit END_OF_MEDIA for it, and
        cancel a pending invalid-stream retry."""
        self._stop_requested = True
        self.dispatcher.bump_epoch()

    def _on_backend_stop(self):
        """A backend service stopped. A stop that stop() commanded arrives
        on the dispatcher and is already recorded; a second write would
        land after the next command and cancel a later play."""
        if self.dispatcher.in_command():
            return

        def _handle():
            self._mark_stop_requested()
            self.set_player_state(PlayerState.STOPPED)

        self.dispatcher.submit(_handle)

    def _on_backend_external_event(self, event) -> None:
        """A PAUSED, RESUMED or STOPPED event that this player did not
        request, for example from a hardware remote."""
        if event == PlaybackEvent.PAUSED:
            self.dispatcher.submit(lambda: self.set_player_state(PlayerState.PAUSED))
        elif event == PlaybackEvent.RESUMED:
            self.dispatcher.submit(lambda: self.set_player_state(PlayerState.PLAYING))
        elif event == PlaybackEvent.STOPPED:
            self._on_backend_stop()

    def _locator_uri(self, uri: str = None) -> Optional[str]:
        """The uri that finds the current track in the queue when entry
        identity does not. For a '{sei}//...' entry the queue holds
        original_uri, not the extracted stream."""
        if uri:
            return uri
        if not self.now_playing:
            return None
        return self.now_playing.original_uri or self.now_playing.uri

    def _locator_position(self) -> Optional[int]:
        return getattr(self.playlist, "position", None)

    def _queue_index(self, queue: List[MediaEntry], uri: str = None) -> int:
        """Index of the current track in *queue*, or -1."""
        return self._queue.index(queue, uri=self._locator_uri(uri),
                                 position=self._locator_position())

    @property
    def can_prev(self) -> bool:
        if self.playback_type == PlaybackType.MPRIS:
            return True
        return self._queue.has_prev(self._merged_queue(),
                                    uri=self._locator_uri(),
                                    position=self._locator_position())

    @property
    def can_next(self) -> bool:
        if self.loop_state != LoopState.NONE or \
                self.shuffle or \
                self.playback_type == PlaybackType.MPRIS:
            return True
        return self._queue.has_next(self._merged_queue(),
                                    uri=self._locator_uri(),
                                    position=self._locator_position())

    def _notify_dialog(self, dialog: str, data: Optional[dict] = None) -> None:
        """A dialog of the current playback, spoken on its session."""
        self.media.notify_dialog(dialog, data, self._play_message)

    def _play_msg_or_default(self, topic: str, data: Optional[dict] = None) -> Message:
        """A Message on the current playback's session, else on the default
        session (OCP-1 §4)."""
        if self._play_message is not None:
            return self._play_message.forward(topic, data)
        return Message(topic, data)

    def set_media_state(self, state: MediaState):
        if not isinstance(state, MediaState):
            raise TypeError(f"Expected MediaState and got: {state}")
        if state == self.media_state:
            return
        self.media_state = state
        self.bus.emit(self._play_msg_or_default("ovos.common_play.media.state",
                                                 {"state": state}))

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
        if isinstance(track, dict):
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
        name; ``title``, ``artist``, ``image``, ``length`` (ms), optional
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

    def handle_mpris_now_playing(self, message: Message):
        """Bus entry for ``ovos-media-plugin-mpris``."""
        self.set_external_now_playing(dict(message.data))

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
                try:
                    if backend.name == name or name in getattr(backend, "aliases", []):
                        return backend
                except Exception as e:
                    LOG.exception(f"Failed to check backend {backend} against "
                                  f"preferred name {name!r}: {e}")
                    continue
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

    def on_invalid_stream(self):
        """Play the error sound, mark the track failed, and retry the next
        track after a delay."""
        self.bus.emit(Message("mycroft.audio.play_sound", {"uri": "snd/error.mp3"}))
        LOG.warning(f"Failed to play: {self.now_playing}")
        # so that REPEAT does not restart a queue where all tracks failed
        self._queue.mark_failed(self.now_playing.uri if self.now_playing else None)
        self._schedule_play_next()

    def _schedule_play_next(self):
        """A later play(), stop() or reset() bumps the epoch and drops
        this retry."""
        self.dispatcher.call_later(self.invalid_stream_delay, self.play_next,
                                   self.dispatcher.epoch)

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
        self.dispatcher.bump_epoch()  # drop a pending invalid-stream retry

        # a stale BaseMediaService.current would let a later LOADED_MEDIA
        # revive the old backend next to the new one
        self.roster.deactivate_others(self.playback_type)

        self.media.likes.increment_play_count(self.now_playing.uri)

        if not self.validate_stream():
            LOG.warning("Stream Validation Failed")
            self.on_invalid_stream()
            return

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
            self.bus.emit(self._play_msg_or_default("ovos.common_play.media.state",
                                                     {"state": MediaState.INVALID_MEDIA}))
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

    def play_shuffle(self, finished_uri: str = None) -> bool:
        """Set a random unfailed track of the merged queue as now_playing,
        without play().

        @return: True when a track is selected or the current one stays.
            False when no unfailed track remains: the end of the queue.
        """
        pick = self._queue.select_shuffle(
            self._merged_queue(),
            current_uri=self.now_playing.uri or finished_uri)
        if isinstance(pick, QueueEnd):
            return False
        if isinstance(pick, KeepCurrent):
            if not self.now_playing.uri and self._current_entry:
                # the end-of-media reset emptied now_playing
                self.set_now_playing(self._current_entry)
            return True
        self.set_now_playing(pick)
        return True

    def _all_tracks_failed(self, queue: List[MediaEntry]) -> bool:
        return self._queue.all_failed(queue)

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

    def play_prev(self):
        """Play the previous track of the merged queue, if there is one."""
        if self.playback_type == PlaybackType.MPRIS:
            if self.mpris and self.mpris.manage_players:
                self.mpris.play_prev()
            else:
                LOG.warning("MPRIS external player control is disabled; install ovos-media-plugin-mpris to enable it")
            return
        elif self.playback_type == PlaybackType.SKILL:
            self.roster.get("skill").prev()
            return

        if self.shuffle:
            self.play_shuffle()
            self.play()
            return

        selection = self._queue.select_prev(
            self._merged_queue(), uri=self._locator_uri(),
            position=self._locator_position())

        if isinstance(selection, QueueEnd):
            LOG.debug("Requested previous, but already at the first track")
        else:
            self.set_now_playing(selection)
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
        for adapter in adapters:
            adapter.seek(position)

    def stop(self):
        """Stop playback and any search."""
        # before the backends stop: they emit END_OF_MEDIA
        self._mark_stop_requested()
        self.bus.emit(Message("ovos.common_play.search.stop"))

        LOG.debug("Stopping playback")
        if self.playback_type == PlaybackType.MPRIS:
            if self.mpris:
                self.mpris.pause()
        else:
            for adapter in self.roster.route("stop", self.playback_type):
                adapter.stop()
        self.set_player_state(PlayerState.STOPPED)
        if self._paused_on_duck:
            # restore_volume() does nothing when the volume is not low
            self.roster.get("opm:video").restore_volume()
            self.roster.get("opm:audio").restore_volume()
        self._paused_on_duck = False

    def handle_MPRIS_takeover(self):
        """An external MPRIS player became active."""
        # owned only: the external player that takes over is in the roster too
        for adapter in self.roster.owned:
            adapter.stop()
        self.now_playing.original_uri = ""
        self._play_message = None

    def stop_skill(self):
        self.roster.get("skill").stop()

    def reset(self):
        """Clear the media, the queue and the settings."""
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

    def handle_player_media_update(self, message):
        state = decode_media_state(message.data)
        # a second END_OF_MEDIA stops here, so the queue advances once
        if state == self.media_state:
            return
        LOG.info(f"MediaState changed: {repr(self.media_state)} -> {repr(state)}")
        self.media_state = state
        ended = state == MediaState.END_OF_MEDIA
        invalid = state == MediaState.INVALID_MEDIA
        playback_type = playback_uri = None
        stop_requested = False
        # the failure guards reset on TrackState.PLAYING_* in NowPlaying,
        # not on LOADED_MEDIA: a track can load and then fail to play
        if ended:
            # captured before the reset clears them
            playback_type = self.now_playing.playback
            playback_uri = self.now_playing.original_uri or self.now_playing.uri
            stop_requested = self._stop_requested
            self.now_playing.on_end_of_media()

        if ended:
            self.handle_playback_ended(message, playback_type=playback_type,
                                       playback_uri=playback_uri,
                                       stop_requested=stop_requested)
        elif invalid:
            self.handle_invalid_media(message)
            # wire: player.state STOPPED goes with INVALID_MEDIA, as OCP v1 backends sent it
            self.set_player_state(PlayerState.STOPPED)
            if self._cfg("autoplay", True):
                # delayed: an inline play_next() spins on a backend that
                # always fails
                self.on_invalid_stream()

    def handle_invalid_media(self, message=None):
        if not self._track_failed_spoken:
            self._track_failed_spoken = True
            self._notify_dialog("track_failed")

    def handle_playback_ended(self, message, playback_type: PlaybackType = None,
                              playback_uri: str = None,
                              stop_requested: bool = None):
        """Advance the queue at the end of a track, unless a stop caused
        it. The arguments are captured before the end-of-media reset; None
        reads the live value."""
        if playback_type is None:
            playback_type = self.playback_type
        if stop_requested is None:
            stop_requested = self._stop_requested

        if stop_requested:
            LOG.debug("Playback ended by an explicit stop request; not advancing")
            return

        if len(self.playlist) and self._cfg("autoplay", True) and \
                playback_type not in [PlaybackType.MPRIS, PlaybackType.UNDEFINED]:
            # UNDEFINED: no media loaded. MPRIS: we cannot load media there.
            LOG.debug("Playing next track")
            self.play_next(finished_uri=playback_uri)
            return

        LOG.info("Playback ended")
        # not "queue_finished": play_next() alone detects the end of the
        # queue. An MPRIS player reports its own state.
        # wire: an end that does not advance reports STOPPED, as OCP v1 backends did
        if playback_type != PlaybackType.MPRIS:
            self.set_player_state(PlayerState.STOPPED)

    def handle_play_request(self, message):
        LOG.debug("Received OCP playback request")
        media = decode_media(message.data)
        if media is None:
            # only a direct caller gets here: OCPBusApi rejects it first
            return

        repeat = message.data.get("repeat", False)
        if repeat:
            self.loop_state = LoopState.REPEAT

        playlist = message.data.get("playlist") or [media]
        disambiguation = message.data.get("disambiguation") or playlist

        self.play_media(media, disambiguation, playlist, message=message)

    def handle_pause_request(self, message):
        self.pause()

    def handle_stop_request(self, message):
        self.stop()
        self.reset()

    def handle_resume_request(self, message):
        self.resume()

    def handle_pause_toggle_request(self, message):
        if self.state == PlayerState.PAUSED:
            self.handle_resume_request(message)
        else:
            self.handle_pause_request(message)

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
            LOG.debug("no track position is known, ignoring the relative seek")
            return
        self.seek(int(max(0, position + seek["seconds"] * 1000)))

    def handle_next_request(self, message):
        self.play_next()

    def handle_prev_request(self, message):
        self.play_prev()

    def handle_set_shuffle(self, message):
        self.shuffle = True

    def handle_unset_shuffle(self, message):
        self.shuffle = False

    def handle_set_repeat(self, message):
        # OCP-1 §4.4.1: only "track" repeats the track; any other mode,
        # or none, repeats the queue
        mode = message.data.get("mode")
        if mode == "track":
            self.loop_state = LoopState.REPEAT_TRACK
        else:
            self.loop_state = LoopState.REPEAT

    def handle_unset_repeat(self, message):
        self.loop_state = LoopState.NONE

    def handle_repeat_toggle_request(self, message):
        if self.loop_state == LoopState.REPEAT_TRACK:
            self.loop_state = LoopState.NONE
        elif self.loop_state == LoopState.REPEAT:
            self.loop_state = LoopState.REPEAT_TRACK
        elif self.loop_state == LoopState.NONE:
            self.loop_state = LoopState.REPEAT
        LOG.info(f"Repeat: {self.loop_state}")
        if self.mpris and self.playback_type == PlaybackType.MPRIS:
            self.mpris.toggle_repeat()

    def handle_shuffle_toggle_request(self, message):
        self.shuffle = not self.shuffle
        LOG.info(f"Shuffle: {self.shuffle}")
        if self.mpris and self.playback_type == PlaybackType.MPRIS:
            self.mpris.toggle_shuffle()

    def handle_playlist_set_request(self, message):
        # decode first: a bad payload keeps the old playlist
        tracks = decode_playlist_tracks(message.data)
        if tracks is None:
            return
        entries = validated_entries(tracks)
        self.playlist.clear()
        for track in entries:
            self.playlist.add_entry(track)

    def handle_playlist_queue_request(self, message):
        for track in validated_entries(decode_playlist_tracks(message.data) or []):
            self.playlist.add_entry(track)

    def handle_playlist_clear_request(self, message):
        self.playlist.clear()

    # cork pauses, duck lowers the volume; both set _paused_on_duck
    def handle_cork_request(self, message):
        if self.state == PlayerState.PLAYING:
            self.pause()
            self._paused_on_duck = True

    def handle_uncork_request(self, message):
        if self.state == PlayerState.PAUSED and self._paused_on_duck:
            self.resume()
            self._paused_on_duck = False

    def handle_duck_request(self, message):
        if self.state == PlayerState.PLAYING:
            for adapter in self.roster.route("volume", self.playback_type):
                adapter.lower_volume()
            self._paused_on_duck = True

    def handle_unduck_request(self, message):
        """Restore the volume after a duck or a cork, in any state."""
        if self._paused_on_duck:
            for adapter in self.roster.route("volume", self.playback_type):
                adapter.restore_volume()
            self._paused_on_duck = False

    def handle_record_end(self, message):
        """Uncork when no 'speak' follows within 8 s, as ovos-audio does."""
        if not self._paused_on_duck:
            return
        # runs at the bus edge: an 8 s wait on the dispatcher stalls it
        speak_detected = self.bus.wait_for_message('speak', timeout=8.0)
        if not speak_detected:
            self.dispatcher.submit(lambda: self.handle_uncork_request(message))

    def handle_utterance_handled(self, message):
        """Uncork or unduck after the utterance, as ovos-audio does."""
        if self._paused_on_duck and self.state == PlayerState.PAUSED:
            self.handle_uncork_request(message)
        elif self._paused_on_duck:
            self.handle_unduck_request(message)

    def handle_mycroft_stop(self, message):
        if self.state != PlayerState.STOPPED:
            self.stop()
            self.reset()
            self.bus.emit(message.forward("mycroft.stop.handled",
                                          {"by": "ovos-media"}))

    def handle_track_length_request(self, message):
        # answered off the dispatcher: a queued read would be stale
        length = self._milliseconds(self.snapshot.track_info.get("length"),
                                    "snapshot length", zero_is_unknown=True)
        if length is None:
            length = self._milliseconds(self.now_playing.length,
                                        "now_playing.length",
                                        zero_is_unknown=True)
        length = self._roster_milliseconds("position", "length", length,
                                           zero_is_unknown=True)
        # an unknown length is 0 on the wire
        data = {"length": length if length is not None else 0}
        self.bus.emit(message.response(data))

    def handle_track_position_request(self, message):
        # live read, see handle_track_length_request
        pos = self._milliseconds(self.snapshot.track_info.get("position"),
                                 "snapshot position")
        if pos is None:
            pos = self._milliseconds(self.now_playing.position,
                                     "now_playing.position")
        data = {"position": self._roster_milliseconds("position", "position",
                                                      pos)}
        self.bus.emit(message.response(data))

    def handle_set_track_position_request(self, message):
        miliseconds = decode_track_position(message.data)
        if miliseconds is not None:
            self.seek(miliseconds)

    def handle_track_info_request(self, message):
        self.bus.emit(message.response(dict(self.snapshot.track_info)))

    def handle_list_backends_request(self, message):
        data = self.audio_service.available_backends()
        self.bus.emit(message.response(data))
