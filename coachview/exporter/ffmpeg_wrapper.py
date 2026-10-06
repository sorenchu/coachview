"""Cut clips out of a video and join them into one file with the FFmpeg CLI.

Each clip is opened as its own input with fast, frame-accurate input seeking
(`-ss` before `-i`), then all of them go through the `concat` filter and are
re-encoded once (H.264 + AAC), so cuts don't depend on keyframe positions.
"""

import shutil
import subprocess

from PySide6.QtCore import QObject, QProcess, Signal


def find_ffmpeg():
    return shutil.which("ffmpeg"), shutil.which("ffprobe")


def has_audio(src, ffprobe="ffprobe") -> bool:
    try:
        result = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
             "-of", "csv=p=0", str(src)],
            capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return bool(result.stdout.strip())


def merge_overlaps(clips):
    """Sort clips and merge the ones that overlap or touch."""
    merged = []
    for start, end in sorted(clips):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def build_command(src, clips, output, audio: bool, ffmpeg="ffmpeg") -> list[str]:
    """`clips`: [(start_ms, end_ms)] with end > start."""
    if not clips:
        raise ValueError("no hay clips para exportar")
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-y", "-nostats", "-progress", "pipe:1"]
    for start, end in clips:
        cmd += ["-ss", f"{start / 1000:.3f}", "-t", f"{(end - start) / 1000:.3f}", "-i", str(src)]
    streams = "".join(f"[{i}:v:0]" + (f"[{i}:a:0]" if audio else "") for i in range(len(clips)))
    graph = f"{streams}concat=n={len(clips)}:v=1:a={1 if audio else 0}[v]" + ("[a]" if audio else "")
    cmd += ["-filter_complex", graph, "-map", "[v]"]
    if audio:
        cmd += ["-map", "[a]", "-c:a", "aac", "-b:a", "160k"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", str(output)]
    return cmd


class ClipExporter(QObject):
    """Runs the export in the background and reports progress (0..1)."""

    progress = Signal(float)
    finished = Signal(bool, str)  # success, message

    def __init__(self, parent=None):
        super().__init__(parent)
        self.process = None
        self._total_us = 1
        self._log = []
        self._cancelled = False

    def start(self, src, clips, output):
        ffmpeg, ffprobe = find_ffmpeg()
        if not ffmpeg:
            self.finished.emit(False, "No se encontró ffmpeg. Instálalo (p. ej. «sudo apt install ffmpeg»).")
            return
        clips = [(s, e) for s, e in clips if e > s]
        if not clips:
            self.finished.emit(False, "Los clips seleccionados no tienen duración.")
            return
        audio = has_audio(src, ffprobe) if ffprobe else False
        cmd = build_command(src, clips, output, audio, ffmpeg)
        self._total_us = max(1, sum(e - s for s, e in clips) * 1000)
        self._output = output
        self._log = []
        self._cancelled = False
        self.process = QProcess(self)
        self.process.readyReadStandardOutput.connect(self._read_progress)
        self.process.readyReadStandardError.connect(self._read_errors)
        self.process.finished.connect(self._on_finished)
        self.process.errorOccurred.connect(self._on_error)
        self.process.start(cmd[0], cmd[1:])

    def cancel(self):
        if self.process and self.process.state() != QProcess.NotRunning:
            self._cancelled = True
            self.process.kill()

    def _read_progress(self):
        text = bytes(self.process.readAllStandardOutput()).decode(errors="replace")
        for line in text.splitlines():
            key, _, value = line.partition("=")
            if key == "out_time_us" and value.strip().isdigit():
                self.progress.emit(min(1.0, int(value) / self._total_us))

    def _read_errors(self):
        text = bytes(self.process.readAllStandardError()).decode(errors="replace")
        self._log = (self._log + text.splitlines())[-30:]

    def _on_error(self, error):
        if error == QProcess.FailedToStart:
            self.finished.emit(False, "No se pudo iniciar ffmpeg.")

    def _on_finished(self, code, status):
        if self._cancelled:
            self.finished.emit(False, "Exportación cancelada.")
        elif code == 0 and status == QProcess.NormalExit:
            self.progress.emit(1.0)
            self.finished.emit(True, f"Vídeo exportado en {self._output}")
        else:
            details = "\n".join(self._log[-8:])
            self.finished.emit(False, f"ffmpeg terminó con error ({code}).\n\n{details}")
