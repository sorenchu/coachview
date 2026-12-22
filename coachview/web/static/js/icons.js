// Inline 24×24 stroke icons (no external assets, so the app works offline on the LAN).

import { svg } from "./util.js";

const PATHS = {
  select: "M5 3l13 8-6 1.5L9 19z",
  pen: "M4 20c3-1 4-6 7-9s6-5 8-3-1 5-4 8-8 4-11 4z",
  arrow: "M4 20L19 5M11 5h8v8",
  curve_arrow: "M4 19c2-9 8-13 15-13M14 3l5 3-3 5",
  line: "M4 20L20 4",
  curve: "M4 19C6 8 14 6 20 5",
  rect: "M4 6h16v12H4z",
  ellipse: "M12 5c5 0 9 3.1 9 7s-4 7-9 7-9-3.1-9-7 4-7 9-7z",
  polygon: "M5 18l2-12 10 2 3 8-9 4z",
  spotlight: "M12 4a8 8 0 100 16 8 8 0 000-16zM12 1v2M12 21v2M1 12h2M21 12h2",
  spotlight_polygon: "M6 18l1-11 10 1 2 8-8 4zM3 3l2 2M21 3l-2 2",
  text: "M5 6V4h14v2M12 4v16M9 20h6",
  distance: "M4 16L20 8M4 12.5l1.8 3.5M18.2 4.5L20 8",
  angle: "M4 19h16M4 19L14 5M9 19a5 5 0 00-2-4",
  area: "M5 18l3-12 11 3-2 10zM8 15l6-6M11 17l6-6",
  calibrate: "M3 9h18v6H3zM7 9v3M11 9v3M15 9v3M19 9v3",
  play: "M7 4l13 8-13 8z",
  pause: "M7 4h3v16H7zM14 4h3v16h-3z",
  back: "M15 5l-7 7 7 7",
  undo: "M9 7L4 12l5 5M4 12h11a5 5 0 010 10h-2",
  redo: "M15 7l5 5-5 5M20 12H9a5 5 0 000 10h2",
  more: "M5 12h.01M12 12h.01M19 12h.01",
  trash: "M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13",
  close: "M6 6l12 12M18 6L6 18",
  draw: "M4 20l4-1 11-11-3-3L5 16zM14 6l3 3",
  stepback: "M18 6l-8 6 8 6zM7 6v12",
  stepfwd: "M6 6l8 6-8 6zM17 6v12",
  rewind: "M12 6l-8 6 8 6zM20 6l-8 6 8 6z",
  forward: "M12 6l8 6-8 6zM4 6l8 6-8 6z",
  sound: "M4 9h4l5-4v14l-5-4H4zM16 9a4 4 0 010 6M19 6a8 8 0 010 12",
  mute: "M4 9h4l5-4v14l-5-4H4zM16 9l5 6M21 9l-5 6",
  upload: "M12 16V4M7 9l5-5 5 5M4 20h16",
  refresh: "M20 11a8 8 0 10-2 6M20 5v6h-6",
  edit: "M4 20h4L20 8l-4-4L4 16zM13 7l4 4",
  list: "M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01",
  grid: "M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z",
  dot: "M12 8a4 4 0 100 8 4 4 0 000-8z",
  stats: "M5 20V11M12 20V4M19 20v-6",
  mic: "M12 3a3 3 0 00-3 3v6a3 3 0 006 0V6a3 3 0 00-3-3zM5 11a7 7 0 0014 0M12 18v3",
};

export function icon(name, size = 22) {
  const filled = ["play", "pause", "select", "stepback", "stepfwd", "rewind", "forward", "dot"].includes(name);
  return svg("svg", {
    class: `icon icon-${name}`, width: size, height: size, viewBox: "0 0 24 24", "aria-hidden": "true",
    fill: filled ? "currentColor" : "none", stroke: "currentColor", "stroke-width": filled ? 1 : 2,
    "stroke-linecap": "round", "stroke-linejoin": "round",
  }, svg("path", { d: PATHS[name] || PATHS.dot }));
}
