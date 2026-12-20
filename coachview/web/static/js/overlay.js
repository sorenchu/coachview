// SVG overlay that paints the analysis drawings over the <video>, in video pixels.

import { svg, rgba } from "./util.js";
import {
  ARROW_KINDS, FILL_ALPHA, FONT_FAMILY, LABEL_SCALE, LINE_HEIGHT, MEASUREMENT_KINDS, SPOTLIGHT_KINDS, TRACK_KINDS,
  apply, arcPath, arrowParts, buildPath, distancePath, isClosed, itemMatrix, matrixAttr, measurement, penWidth,
  sceneBounds, textLayout, textWidth, trackPositionAt, trackState, visibleAt,
} from "./geometry.js";

const SPOTLIGHT_DIM = "rgba(0, 0, 0, 0.667)";
const TEXT_BACKGROUND = "rgba(0, 0, 0, 0.588)";

export class Overlay {
  constructor(root) {
    this.root = root;
    this.width = 1920;
    this.height = 1080;
    this.unit = 1.5;
    this.frameMs = 1000 / 30;
    this._trackCache = new WeakMap();
    this.defs = svg("defs");
    this.mask = svg("mask", { id: "cv-dim-mask", maskUnits: "userSpaceOnUse" });
    this.defs.append(this.mask);
    this.dim = svg("rect", { x: 0, y: 0, fill: SPOTLIGHT_DIM, mask: "url(#cv-dim-mask)", "pointer-events": "none" });
    this.items = svg("g", { class: "items" }); // hit testing uses the transparent ".hit" paths
    this.labels = svg("g", { class: "labels", "pointer-events": "none" });
    this.selection = svg("g", { class: "selection" });
    this.preview = svg("g", { class: "preview", "pointer-events": "none" });
    root.append(this.defs, this.dim, this.items, this.labels, this.selection, this.preview);
    this._patterns = new Set();
  }

  setVideo(width, height, fps) {
    this.width = width || 1920;
    this.height = height || 1080;
    this.unit = this.height / 720;
    this.frameMs = 1000 / (fps || 30);
    this.root.setAttribute("viewBox", `0 0 ${this.width} ${this.height}`);
    this.dim.setAttribute("width", this.width);
    this.dim.setAttribute("height", this.height);
  }

  /** Scene units per screen pixel (the overlay is scaled to fit the video box). */
  sceneScale() {
    const box = this.root.getBoundingClientRect();
    if (!box.width || !box.height) return 1;
    return Math.max(this.width / box.width, this.height / box.height);
  }

  /** Screen point -> scene (video pixel) coordinates. */
  toScene(clientX, clientY) {
    const ctm = this.root.getScreenCTM();
    if (!ctm) return [0, 0];
    const p = new DOMPoint(clientX, clientY).matrixTransform(ctm.inverse());
    return [p.x, p.y];
  }

  trackFor(ann) {
    let state = this._trackCache.get(ann);
    if (!state || state.frameMs !== this.frameMs) {
      state = { ...trackState(ann, this.frameMs), frameMs: this.frameMs };
      this._trackCache.set(ann, state);
    }
    return state;
  }

  /** Scene matrix of a drawing at `frame` (tracks move with the player), or null when hidden. */
  matrixAt(ann, frame) {
    if (TRACK_KINDS.has(ann.type)) {
      const pos = trackPositionAt(this.trackFor(ann), frame);
      if (!pos) return null;
      return itemMatrix({ ...ann.transform, origin: [0, 0] }, pos);
    }
    return itemMatrix(ann.transform);
  }

  isVisible(ann, frame) {
    if (TRACK_KINDS.has(ann.type)) return this.matrixAt(ann, frame) !== null;
    return visibleAt(ann, frame, this.frameMs);
  }

  visible(annotations, frame) {
    return annotations.filter((a) => this.isVisible(a, frame));
  }

  /**
   * Repaint. `options`: {annotations, frame, calibration, selectedId, handles, preview}.
   * `annotations` may already be filtered; hidden ones are skipped anyway.
   */
  render({ annotations, frame, calibration, selectedId = null, handles = false, preview = null, hidden = null }) {
    this.items.replaceChildren();
    this.labels.replaceChildren();
    this.selection.replaceChildren();
    this.preview.replaceChildren();
    this.mask.replaceChildren(svg("rect", { x: 0, y: 0, width: this.width, height: this.height, fill: "white" }));
    let holes = 0;
    const hitWidth = 30 * this.sceneScale();
    let selected = null;

    for (const ann of annotations) {
      if (hidden && hidden.has(ann.id)) continue;
      const matrix = this.matrixAt(ann, frame);
      if (!matrix || !this.isVisible(ann, frame)) continue;
      const group = this.paint(ann, matrix, calibration, this.labels);
      group.dataset.ann = ann.id;
      group.append(this.hitArea(ann, hitWidth));
      this.items.append(group);
      if (SPOTLIGHT_KINDS.has(ann.type)) {
        this.mask.append(svg("path", { d: this.outline(ann), transform: matrixAttr(matrix), fill: "black" }));
        holes += 1;
      }
      if (ann.id === selectedId) selected = { ann, matrix };
    }

    if (preview) {
      const matrix = itemMatrix(preview.transform);
      this.preview.append(this.paint(preview, matrix, calibration, this.preview));
      if (SPOTLIGHT_KINDS.has(preview.type)) {
        this.mask.append(svg("path", { d: this.outline(preview), transform: matrixAttr(matrix), fill: "black" }));
        holes += 1;
      }
    }
    this.dim.style.display = holes ? "" : "none";
    if (selected) this.paintSelection(selected.ann, selected.matrix, handles);
  }

  outline(ann) {
    return buildPath(ann.type === "track_spotlight" ? "ellipse" : ann.type, ann.points || [], true);
  }

  hitArea(ann, hitWidth) {
    const unit = this.unit;
    let d;
    if (ann.type === "text") {
      const { width, height } = textLayout(ann, unit);
      d = `M0 0H${width}V${height}H0Z`;
    } else {
      d = buildPath(ann.type, ann.points || [], isClosed(ann));
    }
    const closed = ann.type === "text" || isClosed(ann);
    return svg("path", {
      d, class: "hit", fill: closed ? "transparent" : "none", stroke: "transparent",
      "stroke-width": Math.max(penWidth(ann, unit), hitWidth), "stroke-linecap": "round", "stroke-linejoin": "round",
    });
  }

  /** One drawing as an SVG group; measurement labels go to `labelLayer` (upright, scene space). */
  paint(ann, matrix, calibration, labelLayer) {
    const unit = this.unit;
    const style = ann.style || {};
    const color = style.color || "#ff3b30";
    const pw = penWidth(ann, unit);
    const g = svg("g", { transform: matrixAttr(matrix) });
    const points = ann.points || [];
    const stroke = {
      stroke: color, "stroke-width": pw, "stroke-linecap": "round", "stroke-linejoin": "round",
      "stroke-dasharray": style.dashed ? `${4 * pw} ${2 * pw}` : null,
    };
    const fill = isClosed(ann) && style.filled ? rgba(color, FILL_ALPHA) : "none";
    const kind = ann.type;

    if (kind === "text") {
      const t = textLayout(ann, unit);
      g.append(svg("rect", { width: t.width, height: t.height, rx: 6 * unit, fill: TEXT_BACKGROUND }));
      const text = svg("text", {
        fill: color, "font-size": t.px, "font-weight": "bold", "font-family": FONT_FAMILY,
      });
      t.lines.forEach((line, i) => {
        text.append(svg("tspan", { x: t.margin, y: t.margin + t.lineHeight * i + t.px * 0.93 }, line || " "));
      });
      g.append(text);
    } else if (SPOTLIGHT_KINDS.has(kind)) {
      g.append(svg("path", {
        d: this.outline(ann), fill: "none", stroke: "rgba(255, 255, 255, 0.784)", "stroke-width": 2 * unit,
      }));
    } else if (TRACK_KINDS.has(kind)) {
      const d = buildPath("ellipse", points, true);
      g.append(svg("path", { d, fill: "none", stroke: "rgba(0, 0, 0, 0.47)", "stroke-width": pw * 2.2 }));
      g.append(svg("path", { d, fill, ...stroke }));
    } else if (ARROW_KINDS.has(kind)) {
      const { body, head } = arrowParts(kind, points, unit, style.width ?? 4);
      g.append(svg("path", { d: body, fill: "none", ...stroke }));
      if (head) g.append(svg("polygon", { points: head.map((p) => p.join(",")).join(" "), fill: color }));
    } else if (kind === "distance") {
      g.append(svg("path", { d: distancePath(points, unit, style.width ?? 4), fill: "none", ...stroke }));
    } else if (kind === "angle") {
      g.append(svg("path", { d: buildPath("angle", points, false), fill: "none", ...stroke }));
      if (points.length === 3) {
        g.append(svg("path", {
          d: arcPath(points, unit), fill: rgba(color, FILL_ALPHA), stroke: color, "stroke-width": Math.max(1, pw / 2),
        }));
      }
    } else if (kind === "area") {
      const d = buildPath("area", points, isClosed(ann));
      g.append(svg("path", { d, fill: rgba(color, FILL_ALPHA), ...stroke }));
      g.append(svg("path", { d, fill: `url(#${this.hatch(color)})`, stroke: "none" }));
    } else {
      g.append(svg("path", { d: buildPath(kind, points, isClosed(ann)), fill, ...stroke }));
    }

    if (MEASUREMENT_KINDS.has(kind)) {
      const m = measurement(ann, matrix, unit, calibration);
      if (m) labelLayer.append(this.label(m.text, apply(matrix, m.anchor), style));
    }
    return g;
  }

  label(text, [x, y], style) {
    const unit = this.unit;
    const px = Math.max(8, Math.round((style.font_size ?? 28) * unit * LABEL_SCALE));
    const pad = 4 * unit;
    const w = textWidth(text, px) + 2 * pad;
    const h = px * LINE_HEIGHT + pad;
    return svg("g", { transform: `translate(${x} ${y})` },
      svg("rect", { x: -w / 2, y: -h / 2, width: w, height: h, rx: 4 * unit, fill: TEXT_BACKGROUND }),
      svg("text", {
        "text-anchor": "middle", "dominant-baseline": "central", fill: style.color || "#ff3b30",
        "font-size": px, "font-weight": "bold", "font-family": FONT_FAMILY,
      }, text));
  }

  hatch(color) {
    const id = `cv-hatch-${color.replace("#", "")}`;
    if (!this._patterns.has(id)) {
      const size = 8 * this.unit;
      this.defs.append(svg("pattern", { id, width: size, height: size, patternUnits: "userSpaceOnUse" },
        svg("path", {
          d: `M0 ${size}L${size} 0M${-size / 2} ${size / 2}L${size / 2} ${-size / 2}M${size / 2} ${size * 1.5}L${size * 1.5} ${size / 2}`,
          stroke: rgba(color, 140 / 255), "stroke-width": Math.max(1, this.unit),
        })));
      this._patterns.add(id);
    }
    return id;
  }

  paintSelection(ann, matrix, handles) {
    const bounds = sceneBounds(ann, matrix, this.unit);
    const scale = this.sceneScale();
    if (bounds) {
      const [x0, y0, x1, y1] = bounds;
      this.selection.append(svg("rect", {
        x: x0, y: y0, width: x1 - x0, height: y1 - y0, fill: "none", stroke: "#0a84ff",
        "stroke-width": 2 * scale, "stroke-dasharray": `${6 * scale} ${4 * scale}`, "pointer-events": "none",
      }));
    }
    if (!handles || ann.type === "text" || TRACK_KINDS.has(ann.type)) return;
    (ann.points || []).forEach((p, index) => {
      const [x, y] = apply(matrix, p);
      this.selection.append(svg("circle", {
        cx: x, cy: y, r: 11 * scale, fill: "#ffffff", stroke: "#0a84ff", "stroke-width": 3 * scale,
        class: "handle", "data-handle": index,
      }));
    });
  }
}
