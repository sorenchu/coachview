"""Background ffmpeg jobs on the server: turning uploaded videos into files
Safari can play. One job runs at a time — on a Raspberry Pi a second
concurrent encode would only make both slower.
"""

import queue
import shutil
import subprocess
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from ..exporter.ffmpeg_wrapper import find_ffmpeg, probe

# What Safari on iPadOS plays natively.
PLAYABLE_CODECS = {"h264", "hevc"}
PLAYABLE_CONTAINERS = ("mp4", "mov")

REMUX = "remux"          # copy the video stream into an MP4 (fast: disk speed)
TRANSCODE = "transcode"  # re-encode to H.264 (slow on a Pi: roughly real time at 720p)

PENDING, RUNNING, DONE, FAILED = "pending", "running", "done", "failed"


def playback_need(info: dict) -> str | None:
    """None if the iPad can play the file as it is, else the job that fixes it."""
    codec = info.get("codec")
    if codec and codec not in PLAYABLE_CODECS:
        return TRANSCODE
    container = info.get("container", "")
    if container and not any(c in container.split(",") for c in PLAYABLE_CONTAINERS):
        return REMUX
    return None


def convert_command(ffmpeg, src, output, kind, crf=23, preset="veryfast") -> list[str]:
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-y", "-nostats", "-progress", "pipe:1", "-i", str(src),
           "-map", "0:v:0", "-map", "0:a:0?"]
    if kind == REMUX:
        cmd += ["-c:v", "copy"]
    else:
        # Cap at 1080p: bigger frames gain nothing on an iPad and cost a lot on a Pi.
        cmd += ["-vf", "scale=-2:'min(1080,ih)'", "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
                "-pix_fmt", "yuv420p"]
    cmd += ["-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(output)]
    return cmd


@dataclass
class Job:
    video_id: str
    kind: str
    src: Path
    output: Path
    duration_ms: int = 0
    status: str = PENDING
    progress: float = 0.0
    message: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    def to_dict(self) -> dict:
        return {"id": self.id, "video_id": self.video_id, "kind": self.kind, "status": self.status,
                "progress": round(self.progress, 3), "message": self.message}


class JobQueue:
    def __init__(self, ffmpeg_path="", on_done=None):
        self.ffmpeg_path = ffmpeg_path
        self.on_done = on_done  # callback(job), called from the worker thread
        self._jobs: dict[str, Job] = {}
        self._queue: queue.Queue[Job] = queue.Queue()
        self._lock = threading.Lock()
        self._worker = threading.Thread(target=self._run, daemon=True, name="coachview-jobs")
        self._worker.start()

    def submit(self, video_id, kind, src, output, duration_ms=0) -> Job:
        job = Job(video_id, kind, Path(src), Path(output), duration_ms)
        with self._lock:
            self._jobs[job.id] = job
        self._queue.put(job)
        return job

    def jobs(self) -> list[Job]:
        with self._lock:
            return list(self._jobs.values())

    def active_for(self, video_id) -> Job | None:
        return next((j for j in self.jobs() if j.video_id == video_id and j.status in (PENDING, RUNNING)), None)

    def forget_finished(self):
        with self._lock:
            self._jobs = {k: j for k, j in self._jobs.items() if j.status in (PENDING, RUNNING)}

    def _run(self):
        while True:
            job = self._queue.get()
            try:
                self._execute(job)
            except Exception as exc:  # keep the worker alive whatever happens
                job.status, job.message = FAILED, str(exc)
            if self.on_done:
                try:
                    self.on_done(job)
                except Exception as exc:
                    job.status, job.message = FAILED, str(exc)

    def _execute(self, job: Job):
        ffmpeg, ffprobe = find_ffmpeg(self.ffmpeg_path)
        if not ffmpeg:
            job.status, job.message = FAILED, "ffmpeg no está instalado en el servidor"
            return
        if not job.duration_ms and ffprobe:
            job.duration_ms = probe(job.src, ffprobe).get("duration_ms", 0)
        job.status = RUNNING
        tmp = job.output.with_name(job.output.stem + ".part" + job.output.suffix)
        cmd = convert_command(ffmpeg, job.src, tmp, job.kind)
        # Low priority: serving video to the iPads matters more than finishing a conversion sooner.
        if shutil.which("nice"):
            cmd = ["nice", "-n", "10", *cmd]
        process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        errors: list[str] = []
        reader = threading.Thread(target=lambda: errors.extend(process.stderr), daemon=True)
        reader.start()
        total_us = max(1, job.duration_ms * 1000)
        for line in process.stdout:
            key, _, value = line.strip().partition("=")
            if key == "out_time_us" and value.isdigit():
                job.progress = min(1.0, int(value) / total_us)
        process.wait()
        reader.join(timeout=5)
        if process.returncode != 0:
            tmp.unlink(missing_ok=True)
            job.status = FAILED
            job.message = "ffmpeg terminó con error: " + " ".join(errors[-3:]).strip()
            return
        tmp.replace(job.output)
        job.progress, job.status = 1.0, DONE
