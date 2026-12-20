"""Background clip export for the desktop app (runs ffmpeg through QProcess)."""

from PySide6.QtCore import QObject, QProcess, Signal

from .ffmpeg_wrapper import Segment, build_segments_command, find_ffmpeg, probe_audio


class ClipExporter(QObject):
    """Runs the export in the background and reports progress (0..1)."""

    progress = Signal(float)
    finished = Signal(bool, str)  # success, message

    def __init__(self, parent=None, ffmpeg_path="", crf=20, preset="veryfast"):
        super().__init__(parent)
        self.ffmpeg_path = ffmpeg_path
        self.crf = crf
        self.preset = preset
        self.process = None
        self._total_us = 1
        self._log = []
        self._cancelled = False

    def start(self, src, clips, output):
        """Join plain clips [(start_ms, end_ms)]."""
        self.start_segments(src, [Segment(s, e) for s, e in clips if e > s], output)

    def start_segments(self, src, segments, output):
        ffmpeg, ffprobe = find_ffmpeg(self.ffmpeg_path)
        if not ffmpeg:
            self.finished.emit(False, "No se encontró ffmpeg. Instálalo (p. ej. «sudo apt install ffmpeg») "
                                      "o indica su ruta en Preferencias → Exportación.")
            return
        segments = [seg for seg in segments if seg.duration_ms > 0]
        if not segments:
            self.finished.emit(False, "Los clips seleccionados no tienen duración.")
            return
        audio = probe_audio(src, ffprobe) if ffprobe else None
        cmd = build_segments_command(src, segments, output, audio, ffmpeg, self.crf, self.preset)
        self._total_us = max(1, sum(seg.duration_ms for seg in segments) * 1000)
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
