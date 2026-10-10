"""Automatic player tracking with OpenCV.

A TrackJob reads the video in a background thread from a given frame and asks
an OpenCV tracker (CSRT by default) where the player is in each next frame.
TrackManager runs those jobs for every open track, feeding the positions back
to the items, and keeps extending a track while playback approaches its last
computed frame — so a highlight follows its player until the user ends it.
"""

import importlib.util
import math

from PySide6.QtCore import QObject, QThread, Signal

from .annotations import ENDED, IDLE, LOST, TRACKING, TrackMixin

TRACK_HEIGHT = 360        # frames are downscaled to this height for speed (players stay ~30 px tall)
CHUNK_FRAMES = 8          # positions sent to the UI in batches
DEFAULT_RUN_S = 10.0      # each job tracks this much video, then the manager extends it
LOOKAHEAD_S = 4.0         # extend when playback gets this close to the last computed frame
ALGORITHMS = {"csrt": "Preciso (CSRT)", "kcf": "Rápido (KCF)"}


def create_tracker(algorithm):
    import cv2
    if algorithm == "kcf" and hasattr(cv2, "TrackerKCF"):
        return cv2.TrackerKCF.create()
    return cv2.TrackerCSRT.create()


def opencv_available() -> bool:
    return importlib.util.find_spec("cv2") is not None


class TrackJob(QThread):
    """Tracks one player from `start_frame` for at most `max_frames` frames."""

    positions = Signal(int, object)        # job id, {frame: (x, y)}
    done = Signal(int, str, str)           # job id, reason ("limit" | "lost" | "end" | "cancelled" | "error"), detail

    def __init__(self, job_id, video_path, frame_ms, start_frame, center, box, max_frames, algorithm, parent=None):
        super().__init__(parent)
        self.job_id = job_id
        self.video_path = str(video_path)
        self.frame_ms = frame_ms
        self.start_frame = start_frame
        self.center = (center.x(), center.y())
        self.box = box
        self.max_frames = max_frames
        self.algorithm = algorithm
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        try:
            reason, detail = self._track()
        except Exception as exc:  # OpenCV/codec failures must not kill the app
            reason, detail = "error", str(exc)
        self.done.emit(self.job_id, reason, detail)

    def _track(self):
        import cv2
        cap = cv2.VideoCapture(self.video_path)
        if not cap.isOpened():
            return "error", "OpenCV no puede abrir el vídeo"
        batch = {}
        try:
            cap.set(cv2.CAP_PROP_POS_MSEC, self.start_frame * self.frame_ms)
            ok, frame = cap.read()
            if not ok:
                return "end", ""
            scale = min(1.0, TRACK_HEIGHT / frame.shape[0])
            small = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else frame
            w, h = max(8.0, self.box[0]), max(8.0, self.box[1])
            cx, cy = self.center
            init = (int((cx - w / 2) * scale), int((cy - h / 2) * scale), max(4, int(w * scale)), max(4, int(h * scale)))
            tracker = create_tracker(self.algorithm)
            tracker.init(small, init)
            last = (cx, cy)
            max_jump = math.hypot(w, h)  # a bigger jump in one frame means the tracker latched onto something else
            for _ in range(self.max_frames):
                if self._stop:
                    return "cancelled", ""
                ok, frame = cap.read()
                if not ok:
                    return "end", ""
                position_ms = cap.get(cv2.CAP_PROP_POS_MSEC)
                index = int(position_ms / self.frame_ms + 0.5)
                if scale < 1:
                    frame = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
                ok, (bx, by, bw, bh) = tracker.update(frame)
                if not ok or bw <= 0 or bh <= 0:
                    return "lost", ""
                x, y = (bx + bw / 2) / scale, (by + bh / 2) / scale
                if math.hypot(x - last[0], y - last[1]) > max_jump:
                    return "lost", ""
                last = (x, y)
                if index > self.start_frame:
                    batch[index] = (x, y)
                if len(batch) >= CHUNK_FRAMES:
                    self.positions.emit(self.job_id, batch)
                    batch = {}
            return "limit", ""
        finally:
            if batch:
                self.positions.emit(self.job_id, batch)
            cap.release()


class TrackManager(QObject):
    """Runs tracking jobs for the view's tracks and extends open tracks during playback."""

    message = Signal(str)
    activityChanged = Signal()

    def __init__(self, view, player, settings, parent=None):
        super().__init__(parent)
        self.view = view
        self.player = player
        self.settings = settings
        self._jobs: dict[int, tuple[TrackJob, TrackMixin]] = {}
        self._next_job = 1
        self._finished = []   # keep finished threads alive until Qt is done with them
        view.trackCreated.connect(lambda item: self.start(item))
        view.trackCorrected.connect(lambda item, frame: self.start(item, frame))
        view.trackStateChanged.connect(self._on_state_changed)
        view.trackRemoved.connect(self.stop)

    # --- jobs ---------------------------------------------------------------

    def active(self) -> list:
        return [item for _job, item in self._jobs.values()]

    def start(self, item, from_frame=None):
        """Track `item` forward from `from_frame` (default: its last computed frame)."""
        if self.player.path is None or not opencv_available():
            if not opencv_available():
                self.message.emit("El seguimiento automático necesita OpenCV (pip install opencv-contrib-python-headless)")
            return
        self.stop(item)
        frame = item.last_known_frame() if from_frame is None else from_frame
        if item.end_frame is not None and frame >= item.end_frame:
            return
        center = item.position_at(frame) or item.positions[item.last_known_frame()]
        frame_ms = self.player.frame_ms
        run_frames = max(1, int(self.settings.get("tracking_run_s") * 1000 / frame_ms))
        if item.end_frame is not None:
            run_frames = min(run_frames, item.end_frame - frame)
        job_id = self._next_job
        self._next_job += 1
        item.job_id = job_id
        item.status = TRACKING
        job = TrackJob(job_id, self.player.path, frame_ms, frame, center, item.tracking_box(), run_frames,
                       self.settings.get("tracking_algorithm"))
        job.positions.connect(self._on_positions)
        job.done.connect(self._on_done)
        self._jobs[job_id] = (job, item)
        job.start()
        self.activityChanged.emit()

    def stop(self, item):
        for job_id, (job, tracked) in list(self._jobs.items()):
            if tracked is item:
                job.stop()
                self._jobs.pop(job_id)
                self._finished.append(job)
                job.finished.connect(lambda j=job: j in self._finished and self._finished.remove(j))
        if item.status == TRACKING:
            item.status = IDLE
        self.activityChanged.emit()

    def stop_all(self):
        for _job, item in list(self._jobs.values()):
            self.stop(item)

    def wait_all(self, timeout_ms=5000):
        for job, _item in list(self._jobs.values()):
            job.wait(timeout_ms)

    def _on_positions(self, job_id, positions):
        entry = self._jobs.get(job_id)
        if entry is None or entry[1].job_id != job_id:
            return  # stale job (the track was corrected, ended or deleted)
        item = entry[1]
        item.add_positions(positions)
        self.view.track_positions_changed(item)
        self.activityChanged.emit()

    def _on_done(self, job_id, reason, detail):
        entry = self._jobs.pop(job_id, None)
        if entry is None:
            return
        job, item = entry
        self._finished.append(job)
        job.finished.connect(lambda j=job: j in self._finished and self._finished.remove(j))
        if item.job_id != job_id:
            return
        if reason == "lost":
            item.status = LOST
            from ..models.event import format_time
            when = format_time(self.player.frame_time(item.last_known_frame()))
            self.message.emit(f"Se ha perdido al jugador en {when}: arrastra el círculo a su posición "
                              "en un fotograma posterior para seguir.")
        elif reason == "end":
            item.status = ENDED
        elif reason == "error":
            item.status = LOST
            self.message.emit(f"Error en el seguimiento: {detail}")
        else:
            item.status = IDLE
        self.view.track_positions_changed(item)
        self.activityChanged.emit()

    # --- playback -----------------------------------------------------------

    def on_frame(self, frame):
        """Keep open tracks computed a few seconds ahead of playback."""
        lookahead = int(LOOKAHEAD_S * 1000 / self.player.frame_ms)
        for item in self.view.tracks():
            if (item.status == IDLE and item.end_frame is None and item.start_frame <= frame
                    and item.last_known_frame() - frame < lookahead):
                self.start(item)

    def _on_state_changed(self, item):
        """A track was edited (undo/redo, end, correction): any running job is obsolete."""
        self.stop(item)
