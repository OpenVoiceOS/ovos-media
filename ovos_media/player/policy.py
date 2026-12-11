"""Queue selection and end-of-queue policy for OCPMediaPlayer."""
from typing import List, Optional

from ovos_utils.log import LOG
from ovos_utils.ocp import LoopState, MediaEntry, PlaybackType

from ovos_media.player.queue import AllFailed, KeepCurrent, QueueEnd
from ovos_media.player.tree import Order, Repeat


class QueuePolicyMixin:
    """The OCPMediaPlayer methods that pick the next or previous track and
    read the shuffle and repeat policy. It holds no state: OCPMediaPlayer
    owns every attribute."""

    @property
    def shuffle(self) -> bool:
        return self._queue.root.order == Order.SHUFFLED

    @shuffle.setter
    def shuffle(self, value: bool):
        if value != self.shuffle:
            self._queue.played.clear()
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
                self.playback_type == PlaybackType.MPRIS:
            return True
        if self.shuffle:
            return not isinstance(
                self._queue.select_shuffle(self._merged_queue(),
                                           current_uri=self.now_playing.uri,
                                           record=False),
                QueueEnd)
        return self._queue.has_next(self._merged_queue(),
                                    uri=self._locator_uri(),
                                    position=self._locator_position())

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
