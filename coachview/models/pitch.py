"""Playing-field geometry, shared by the Qt widgets and the matplotlib charts.

Coordinates are in meters with the origin at the top-left corner of the whole
drawn area (for rugby that is the corner of the left in-goal, i.e. the
dead-ball line). Event locations are stored normalized (0..1) over that area.
"""

from dataclasses import dataclass

RUGBY = "rugby"
FOOTBALL = "football"
SPORTS = {RUGBY: "Rugby", FOOTBALL: "Fútbol"}

# Default dimensions per sport: (length between goal/try lines, width, in-goal depth).
DEFAULTS = {RUGBY: (100.0, 70.0, 10.0), FOOTBALL: (105.0, 68.0, 0.0)}


@dataclass(frozen=True)
class PitchSpec:
    sport: str = RUGBY
    length_m: float = 100.0   # field of play: try line to try line (goal line to goal line)
    width_m: float = 70.0
    in_goal_m: float = 10.0   # rugby only

    @property
    def total_length(self) -> float:
        return self.length_m + 2 * self.in_goal

    @property
    def in_goal(self) -> float:
        return self.in_goal_m if self.sport == RUGBY else 0.0

    def to_meters(self, location):
        """Normalized location -> (x, y) in meters, x measured from the left try/goal line."""
        x, y = location
        return x * self.total_length - self.in_goal, y * self.width_m


# Primitives: ("rect", x, y, w, h, style) / ("line", x1, y1, x2, y2, style) /
# ("circle", cx, cy, r, style) / ("dot", x, y, style); style is "solid", "dashed", "fill" or "post".

def primitives(spec: PitchSpec):
    if spec.sport == FOOTBALL:
        return _football(spec)
    return _rugby(spec)


def _rugby(spec):
    g, L, W = spec.in_goal, spec.length_m, spec.width_m
    T = spec.total_length
    left_try, right_try = g, g + L
    mid = g + L / 2
    out = []
    if g:
        out += [("rect", 0, 0, g, W, "fill"), ("rect", T - g, 0, g, W, "fill")]
    out.append(("rect", 0, 0, T, W, "solid"))
    for x in (left_try, right_try, left_try + 22, right_try - 22, mid):
        out.append(("line", x, 0, x, W, "solid"))
    for x in (mid - 10, mid + 10, left_try + 5, right_try - 5):
        out.append(("line", x, 0, x, W, "dashed"))
    for y in (5, 15, W - 15, W - 5):
        out.append(("line", left_try + 5, y, right_try - 5, y, "dashed"))
    for x in (left_try, right_try):
        out.append(("line", x, W / 2 - 2.8, x, W / 2 + 2.8, "post"))
    out.append(("dot", mid, W / 2, "solid"))
    return out


def _football(spec):
    L, W = spec.length_m, spec.width_m
    cy = W / 2
    out = [
        ("rect", 0, 0, L, W, "solid"),
        ("line", L / 2, 0, L / 2, W, "solid"),
        ("circle", L / 2, cy, 9.15, "solid"),
        ("dot", L / 2, cy, "solid"),
    ]
    for left in (True, False):
        box_x = 0 if left else L - 16.5
        small_x = 0 if left else L - 5.5
        out.append(("rect", box_x, cy - 20.16, 16.5, 40.32, "solid"))
        out.append(("rect", small_x, cy - 9.16, 5.5, 18.32, "solid"))
        out.append(("dot", 11 if left else L - 11, cy, "solid"))
    return out
