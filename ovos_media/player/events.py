"""Backend event routing and failure handling for OCPMediaPlayer."""
from ovos_bus_client.message import Message
from ovos_plugin_manager.templates.media import PlaybackEvent
from ovos_utils.log import LOG
from ovos_utils.ocp import MediaState, PlaybackType, PlayerState

from ovos_media.bus.schemas import decode_media_state
from ovos_media.media_backends.base import STOP_END_CONTEXT_KEY


# the handler runs later on the dispatcher, and a play, stop or reset in
# between bumps the epoch
PLAY_EPOCH_CONTEXT_KEY = "_ocp_play_epoch"


class BackendEventsMixin:
    """The OCPMediaPlayer methods that react to backend and media-state
    events. It holds no state: OCPMediaPlayer owns every attribute."""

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

    def handle_player_media_update(self, message):
        stop_end = message.context.pop(STOP_END_CONTEXT_KEY, False)
        if stop_end and not self._stop_requested:
            # a later play() replaced the stop that caused this end
            LOG.debug("Ignoring the end of a stop that a later play replaced")
            return
        state = decode_media_state(message.data)
        epoch = message.context.pop(PLAY_EPOCH_CONTEXT_KEY, None)
        if epoch is not None and epoch != self.dispatcher.epoch:
            LOG.debug("Ignoring INVALID_MEDIA of a play that a later command replaced")
            return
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
