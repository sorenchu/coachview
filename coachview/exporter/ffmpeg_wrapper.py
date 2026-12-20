"""Cut clips out of a video and join them into one file with the FFmpeg CLI.

Each clip is opened as its own input with fast, frame-accurate input seeking
(`-ss` before `-i`), then all of them go through the `concat` filter and are
re-encoded once (H.264 + AAC), so cuts don't depend on keyframe positions.
"""

import json
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path


def find_ffmpeg(custom=""):
    """(ffmpeg, ffprobe) executables; `custom` is a configured ffmpeg path (ffprobe is looked up next to it)."""
    if custom:
        ffmpeg = shutil.which(custom) or (custom if Path(custom).is_file() else None)
        if ffmpeg:
            sibling = Path(ffmpeg).with_name("ffprobe" + Path(ffmpeg).suffix)
            return ffmpeg, str(sibling) if sibling.exists() else shutil.which("ffprobe")
    return shutil.which("ffmpeg"), shutil.which("ffprobe")


def _rate(value) -> float:
    """"30000/1001" -> 29.97; 0 when unknown."""
    try:
        num, _, den = str(value).partition("/")
        return float(num) / float(den or 1)
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


def probe(src, ffprobe="ffprobe") -> dict:
    """{"duration_ms", "width", "height", "fps", "codec", "container"} of a video
    (only the keys ffprobe could tell; empty dict if it fails)."""
    try:
        result = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
             "stream=width,height,codec_name,avg_frame_rate,r_frame_rate:format=duration,format_name",
             "-of", "json", str(src)],
            capture_output=True, text=True, timeout=30)
        data = json.loads(result.stdout or "{}")
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        return {}
    info = {}
    stream = (data.get("streams") or [{}])[0]
    if stream.get("width"):
        info["width"], info["height"] = int(stream["width"]), int(stream["height"])
    fps = _rate(stream.get("avg_frame_rate")) or _rate(stream.get("r_frame_rate"))
    if 0 < fps < 1000:
        info["fps"] = round(fps, 4)
    if stream.get("codec_name"):
        info["codec"] = stream["codec_name"]
    fmt = data.get("format") or {}
    if fmt.get("format_name"):
        info["container"] = fmt["format_name"]
    try:
        info["duration_ms"] = round(float(fmt["duration"]) * 1000)
    except (KeyError, TypeError, ValueError):
        pass
    return info


def make_thumbnail(src, output, ffmpeg="ffmpeg", at_s=2.0, width=192) -> bool:
    try:
        result = subprocess.run(
            [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-y", "-ss", f"{at_s:.2f}",
             "-i", str(src), "-frames:v", "1", "-vf", f"scale={width}:-2", str(output)],
            capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and Path(output).exists()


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


@dataclass
class Segment:
    """One piece of the exported video.

    A plain segment plays the source between `start_ms` and `end_ms`, optionally with
    PNG overlays shown during [from_ms, to_ms) relative to the segment start.
    A freeze segment (`freeze_ms` > 0) holds the frame at `start_ms` for that long,
    with `image` drawn on top and silent audio.
    """
    start_ms: int
    end_ms: int
    overlays: list = field(default_factory=list)   # [(png path, from_ms, to_ms)]
    freeze_ms: int = 0
    image: str | None = None
    # Moving overlay (player tracks): image sequence pattern, its frame rate and
    # its start relative to the segment start.
    sequence: tuple | None = None                  # (pattern, fps, offset_ms)

    @property
    def duration_ms(self) -> int:
        return self.freeze_ms if self.freeze_ms else self.end_ms - self.start_ms


def probe_audio(src, ffprobe="ffprobe"):
    """(sample rate, channel layout) of the first audio stream, or None without audio."""
    try:
        result = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "a:0", "-show_entries",
             "stream=sample_rate,channels,channel_layout", "-of", "json", str(src)],
            capture_output=True, text=True, timeout=30)
        streams = json.loads(result.stdout or "{}").get("streams") or []
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        return None
    if not streams:
        return None
    stream = streams[0]
    layout = stream.get("channel_layout") or ("mono" if stream.get("channels") == 1 else "stereo")
    return int(stream.get("sample_rate") or 48000), layout


def build_command(src, clips, output, audio, ffmpeg="ffmpeg", crf=20, preset="veryfast") -> list[str]:
    """Join plain clips [(start_ms, end_ms)]; `audio` is truthy when the source has sound."""
    return build_segments_command(src, [Segment(s, e) for s, e in clips], output,
                                  audio if isinstance(audio, tuple) else ((48000, "stereo") if audio else None),
                                  ffmpeg, crf, preset)


def build_segments_command(src, segments, output, audio, ffmpeg="ffmpeg", crf=20, preset="veryfast") -> list[str]:
    """`audio`: (sample rate, channel layout) of the source, or None if it has no sound."""
    if not segments:
        raise ValueError("no hay clips para exportar")
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-y", "-nostats", "-progress", "pipe:1"]
    inputs = 0

    def add_input(*args):
        nonlocal inputs
        cmd.extend([*args])
        inputs += 1
        return inputs - 1

    graph, outputs = [], []
    for i, seg in enumerate(segments):
        if seg.freeze_ms:
            # A short read is enough: only the first frame is used and then held.
            k = add_input("-ss", f"{seg.start_ms / 1000:.3f}", "-t", "0.5", "-i", str(src))
            video = (f"[{k}:v:0]trim=end_frame=1,setpts=PTS-STARTPTS,"
                     f"tpad=stop_mode=clone:stop_duration={seg.freeze_ms / 1000:.3f}[f{i}]")
            graph.append(video)
            current = f"f{i}"
            if seg.image:
                m = add_input("-i", str(seg.image))
                graph.append(f"[{current}][{m}:v]overlay=0:0:eof_action=repeat[o{i}]")
                current = f"o{i}"
            if audio:
                rate, layout = audio
                graph.append(f"anullsrc=r={rate}:cl={layout},atrim=duration={seg.freeze_ms / 1000:.3f}[a{i}]")
        else:
            k = add_input("-ss", f"{seg.start_ms / 1000:.3f}", "-t", f"{seg.duration_ms / 1000:.3f}",
                          "-i", str(src))
            graph.append(f"[{k}:v:0]setpts=PTS-STARTPTS[f{i}]")
            current = f"f{i}"
            if seg.sequence:
                pattern, fps, offset_ms = seg.sequence
                m = add_input("-framerate", f"{fps:.6f}", "-start_number", "0", "-i", str(pattern))
                graph.append(f"[{m}:v]setpts=PTS-STARTPTS+{offset_ms / 1000:.3f}/TB[s{i}]")
                graph.append(f"[{current}][s{i}]overlay=0:0:eof_action=pass[q{i}]")
                current = f"q{i}"
            for n, (png, from_ms, to_ms) in enumerate(seg.overlays):
                m = add_input("-i", str(png))
                graph.append(f"[{current}][{m}:v]overlay=0:0:eof_action=repeat:"
                             f"enable='between(t,{from_ms / 1000:.3f},{to_ms / 1000:.3f})'[o{i}_{n}]")
                current = f"o{i}_{n}"
            if audio:
                graph.append(f"[{k}:a:0]asetpts=PTS-STARTPTS[a{i}]")
        graph.append(f"[{current}]format=yuv420p,setsar=1[v{i}]")
        outputs.append(f"[v{i}]" + (f"[a{i}]" if audio else ""))
    graph.append("".join(outputs) + f"concat=n={len(segments)}:v=1:a={1 if audio else 0}[v]" + ("[a]" if audio else ""))
    cmd += ["-filter_complex", ";".join(graph), "-map", "[v]"]
    if audio:
        cmd += ["-map", "[a]", "-c:a", "aac", "-b:a", "160k"]
    cmd += ["-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", str(output)]
    return cmd
