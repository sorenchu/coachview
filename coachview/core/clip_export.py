"""Plan an MP4 export of clips, optionally with the drawings burned in."""

from ..exporter.ffmpeg_wrapper import Segment

NONE = "none"
FREEZE = "freeze"     # hold the annotated frame with the drawing, then continue
OVERLAY = "overlay"   # show the drawing on top of the running video for a while
MODES = {FREEZE: "Congelar la imagen con el dibujo", OVERLAY: "Superponer el dibujo sobre el vídeo"}

MIN_SEGMENT_MS = 40  # shorter pieces (about one frame) are dropped


def drawings_in(clips, drawing_times):
    """Timestamps from `drawing_times` that fall inside any clip."""
    return sorted({t for t in drawing_times if any(s <= t <= e for s, e in clips)})


def plan(clips, drawings, mode=FREEZE, hold_ms=3000) -> list[Segment]:
    """`clips`: [(start_ms, end_ms)]; `drawings`: [(timestamp_ms, png path)]."""
    segments = []
    drawings = sorted(drawings)
    for start, end in clips:
        inside = [(t, png) for t, png in drawings if start <= t <= end] if mode != NONE else []
        if not inside:
            segments.append(Segment(start, end))
        elif mode == OVERLAY:
            overlays = [(png, t - start, min(end - start, t - start + hold_ms)) for t, png in inside]
            segments.append(Segment(start, end, overlays=overlays))
        else:
            cursor = start
            for t, png in inside:
                if t - cursor >= MIN_SEGMENT_MS:
                    segments.append(Segment(cursor, t))
                segments.append(Segment(t, t, freeze_ms=hold_ms, image=png))
                cursor = t
            if end - cursor >= MIN_SEGMENT_MS:
                segments.append(Segment(cursor, end))
    return [seg for seg in segments if seg.duration_ms >= MIN_SEGMENT_MS]
