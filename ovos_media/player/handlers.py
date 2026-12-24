"""MessageBus request handlers for OCPMediaPlayer."""
from ovos_bus_client.message import Message
from ovos_utils.log import LOG
from ovos_utils.ocp import LoopState, PlaybackType, PlayerState

from ovos_media.bus.schemas import (decode_media, decode_playlist_tracks,
                                    decode_search_playlist,
                                    decode_track_position, validated_entries)
from ovos_media.player.collection_names import _resolve_collection_name


class BusHandlersMixin:
    """The OCPMediaPlayer methods that answer bus requests and queries. It
    holds no state: OCPMediaPlayer owns every attribute."""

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

    def handle_mpris_now_playing(self, message: Message):
        """Bus entry for ``ovos-media-plugin-mpris``."""
        self.set_external_now_playing(dict(message.data))

    def handle_MPRIS_takeover(self):
        """An external MPRIS player became active."""
        self._supersede_playback()
        self.dispatcher.bump_epoch()  # drop a stream that is in extraction
        # owned only: the external player that takes over is in the roster too
        for adapter in self.roster.owned:
            adapter.stop()
        self.now_playing.original_uri = ""
        self._play_message = None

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

    def handle_search_populate(self, message):
        tracks = decode_search_playlist(message.data)
        if tracks is None:
            # only a direct caller gets here: OCPBusApi rejects it first
            return
        entries = validated_entries(tracks)
        search = self.media.search_playlist
        if message.data.get("replace", False):
            search.replace(entries)
        else:
            for entry in entries:
                search.add_entry(entry)
        if message.data.get("sort_by_conf", True):
            search.sort_by_conf()

    def handle_pause_request(self, message):
        self.pause()

    def handle_stop_request(self, message):
        self.stop(message)
        self.reset()

    def handle_resume_request(self, message):
        self.resume()

    def handle_pause_toggle_request(self, message):
        if self.state == PlayerState.PAUSED:
            self.handle_resume_request(message)
        else:
            self.handle_pause_request(message)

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
            self.stop(message)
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
        pos = self._roster_milliseconds("position", "position", pos)
        # an unknown position is 0 on the wire
        data = {"position": pos if pos is not None else 0}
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
