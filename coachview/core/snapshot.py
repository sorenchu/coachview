"""Still images of the video with (or without) the drawings, saved as PNG."""

import subprocess

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter

from ..exporter.ffmpeg_wrapper import find_ffmpeg


def video_frame(src, time_ms, ffmpeg_path="") -> QImage | None:
    """Exact frame at `time_ms`, decoded with FFmpeg at the video's full resolution."""
    ffmpeg, _ = find_ffmpeg(ffmpeg_path)
    if not ffmpeg:
        return None
    try:
        result = subprocess.run(
            [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-ss", f"{time_ms / 1000:.3f}",
             "-i", str(src), "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "-"],
            capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    image = QImage.fromData(result.stdout, "PNG")
    return None if image.isNull() else image


def compose(frame: QImage, overlay: QImage) -> QImage:
    """Draw `overlay` (same size as the video) on top of `frame`."""
    result = frame.convertToFormat(QImage.Format_ARGB32_Premultiplied)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    painter.drawImage(result.rect(), overlay.scaled(result.size(), Qt.IgnoreAspectRatio, Qt.SmoothTransformation))
    painter.end()
    return result.convertToFormat(QImage.Format_RGB32)  # opaque photo: no alpha channel
