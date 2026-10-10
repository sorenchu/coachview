"""QMediaPlayer wrapper: frame-accurate stepping and clip playlist playback."""

from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaMetaData, QMediaPlayer

DEFAULT_FPS = 25.0
SEEK_TOLERANCE_MS = 750  # a jump this far outside the current clip means the user took over


class VideoPlayer(QObject):
    positionChanged = Signal(int)
    durationChanged = Signal(int)
    playbackStateChanged = Signal(object)
    mediaStatusChanged = Signal(object)
    errorOccurred = Signal(str)
    clipStarted = Signal(int)        # index in the current playlist
    playlistFinished = Signal()
    focusChanged = Signal(object)    # (start_ms, end_ms) while showing only one event, else None

    def __init__(self, video_output, parent=None):
        super().__init__(parent)
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(video_output)
        self.fps = DEFAULT_FPS
        self.path = None
        self._clips = []
        self._clip_index = -1
        self._focus = None       # (start_ms, end_ms): playback restricted to one event
        self.loop_focus = False

        self.player.positionChanged.connect(self._on_position)
        self.player.durationChanged.connect(lambda d: self.durationChanged.emit(int(d)))
        self.player.playbackStateChanged.connect(lambda s: self.playbackStateChanged.emit(s))
        self.player.mediaStatusChanged.connect(lambda s: self.mediaStatusChanged.emit(s))
        self.player.metaDataChanged.connect(self._read_fps)
        self.player.errorOccurred.connect(lambda _e, msg: self.errorOccurred.emit(msg))

    # --- media --------------------------------------------------------------

    def open(self, path):
        self.stop_clips()
        self.clear_focus()
        self.fps = DEFAULT_FPS
        self.path = Path(path).resolve()
        self.player.setSource(QUrl.fromLocalFile(str(self.path)))
        self.player.pause()  # show the first frame

    def has_media(self) -> bool:
        return not self.player.source().isEmpty()

    def _read_fps(self):
        fps = self.player.metaData().value(QMediaMetaData.VideoFrameRate)
        try:
            fps = float(fps)
        except (TypeError, ValueError):
            fps = 0.0
        self.fps = fps if fps > 0 else DEFAULT_FPS

    # --- transport ----------------------------------------------------------

    def is_playing(self) -> bool:
        return self.player.playbackState() == QMediaPlayer.PlayingState

    def position(self) -> int:
        return self.player.position()

    def duration(self) -> int:
        return self.player.duration()

    def play(self):
        if not self.has_media():
            return
        if self._focus and self.position() >= self._focus[1] - self.frame_ms:
            self.set_position(self._focus[0])  # at the end of the event: play it again
        self.player.play()

    def pause(self):
        self.player.pause()

    def toggle(self):
        if not self.has_media():
            return
        self.pause() if self.is_playing() else self.play()

    # --- sound ----------------------------------------------------------------

    def set_volume(self, volume: float):
        """0.0 – 1.0"""
        self.audio.setVolume(min(1.0, max(0.0, volume)))

    def volume(self) -> float:
        return self.audio.volume()

    def set_muted(self, muted: bool):
        self.audio.setMuted(muted)

    def is_muted(self) -> bool:
        return self.audio.isMuted()

    def set_rate(self, rate: float):
        self.player.setPlaybackRate(rate)

    def set_position(self, ms: int):
        if self._focus:
            ms = min(max(ms, self._focus[0]), self._focus[1])
        self.player.setPosition(max(0, int(ms)))

    # --- showing only one event ----------------------------------------------

    def focus(self, start_ms: int, end_ms: int):
        """Restrict playback, seeking and frame stepping to [start_ms, end_ms]."""
        self.stop_clips()
        if self.is_playing():
            self.pause()
        self._focus = (int(start_ms), int(max(end_ms, start_ms + self.frame_ms)))
        self.set_position(start_ms)
        self.focusChanged.emit(self._focus)

    def clear_focus(self):
        if self._focus is not None:
            self._focus = None
            self.focusChanged.emit(None)

    def focus_range(self):
        return self._focus

    def seek(self, ms: int, pause=True):
        """User-initiated jump: leaves any playlist."""
        self.stop_clips()
        if pause and self.is_playing():
            self.pause()
        self.set_position(ms)

    # --- frames -------------------------------------------------------------

    @property
    def frame_ms(self) -> float:
        return 1000.0 / self.fps

    def frame_at(self, position_ms: int) -> int:
        return int(position_ms / self.frame_ms + 0.5)

    def frame_time(self, frame: int) -> int:
        return round(frame * self.frame_ms)

    def go_to_frame(self, frame: int):
        self.seek(self.frame_time(frame))

    def step_frames(self, delta: int):
        if not self.has_media():
            return
        self.stop_clips()
        if self.is_playing():
            self.pause()
        target = self.frame_at(self.position()) + delta
        last = self.frame_at(self.duration()) if self.duration() > 0 else target
        self.set_position(self.frame_time(max(0, min(target, last))))

    # --- clip playlists -----------------------------------------------------

    def play_clips(self, clips, start_index=0):
        """Play `clips` [(start_ms, end_ms), ...] back to back."""
        self.clear_focus()
        self._clips = [(int(s), int(e)) for s, e in clips]
        if not self._clips or not self.has_media():
            self._clips = []
            return
        self._start_clip(max(0, min(start_index, len(self._clips) - 1)))

    def stop_clips(self):
        self._clips = []
        self._clip_index = -1

    def current_clip(self) -> int:
        return self._clip_index if self._clips else -1

    def _start_clip(self, index):
        self._clip_index = index
        self.set_position(self._clips[index][0])
        self.play()
        self.clipStarted.emit(index)

    def _on_position(self, position):
        if self._focus and self.is_playing() and position >= self._focus[1]:
            if self.loop_focus:
                self.set_position(self._focus[0])
            else:
                self.pause()
        if self._clips:
            start, end = self._clips[self._clip_index]
            if position < start - SEEK_TOLERANCE_MS or position > end + SEEK_TOLERANCE_MS:
                if self.is_playing():
                    self.stop_clips()  # the user scrubbed elsewhere
            elif position >= end and self.is_playing():
                if self._clip_index + 1 < len(self._clips):
                    self._start_clip(self._clip_index + 1)
                else:
                    self.pause()
                    self.stop_clips()
                    self.playlistFinished.emit()
        self.positionChanged.emit(position)
