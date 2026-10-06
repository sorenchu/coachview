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

        self.player.positionChanged.connect(self._on_position)
        self.player.durationChanged.connect(lambda d: self.durationChanged.emit(int(d)))
        self.player.playbackStateChanged.connect(lambda s: self.playbackStateChanged.emit(s))
        self.player.mediaStatusChanged.connect(lambda s: self.mediaStatusChanged.emit(s))
        self.player.metaDataChanged.connect(self._read_fps)
        self.player.errorOccurred.connect(lambda _e, msg: self.errorOccurred.emit(msg))

    # --- media --------------------------------------------------------------

    def open(self, path):
        self.stop_clips()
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
        if self.has_media():
            self.player.play()

    def pause(self):
        self.player.pause()

    def toggle(self):
        if not self.has_media():
            return
        self.pause() if self.is_playing() else self.play()

    def set_rate(self, rate: float):
        self.player.setPlaybackRate(rate)

    def set_position(self, ms: int):
        self.player.setPosition(max(0, int(ms)))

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
