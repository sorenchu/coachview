// Scrubbable timeline with event and drawing markers. It can zoom into a window
// around the playhead, since a whole match on a tablet is ~7 seconds per pixel.

import { el, formatTime } from "./util.js";

const ZOOMS = [0, 600000, 120000, 30000]; // visible span in ms (0 = whole video)
const ZOOM_LABELS = ["Todo", "10 min", "2 min", "30 s"];

export class Timeline {
  /** `onSeek(ms, final)`: called while dragging (final=false) and on release (final=true). */
  constructor(container, onSeek) {
    this.onSeek = onSeek;
    this.duration = 0;
    this.position = 0;
    this.events = [];
    this.drawings = [];
    this.recordings = [];
    this.selectedId = null;
    this.zoom = 0;
    this.canvas = el("canvas", { class: "timeline-canvas" });
    this.head = el("div", { class: "timeline-head" });
    this.tip = el("div", { class: "timeline-tip" });
    this.track = el("div", { class: "timeline-track" }, this.canvas, this.head, this.tip);
    this.zoomButton = el("button", { type: "button", class: "btn small zoom", title: "Zoom de la línea de tiempo",
      onclick: () => this.cycleZoom() }, ZOOM_LABELS[0]);
    container.append(this.track, this.zoomButton);
    this.bindPointer();
    new ResizeObserver(() => this.draw()).observe(this.track);
  }

  cycleZoom() {
    this.zoom = (this.zoom + 1) % ZOOMS.length;
    this.zoomButton.textContent = ZOOM_LABELS[this.zoom];
    this.draw();
  }

  /** Visible [start, end] in ms. */
  window() {
    if (this.dragWindow) return this.dragWindow;
    const span = ZOOMS[this.zoom];
    if (!span || !this.duration || span >= this.duration) return [0, this.duration || 1];
    let start = this.position - span / 2;
    start = Math.max(0, Math.min(start, this.duration - span));
    return [start, start + span];
  }

  set(data) {
    Object.assign(this, data);
    this.draw();
  }

  setPosition(ms) {
    this.position = ms;
    if (ZOOMS[this.zoom]) this.draw();
    else this.placeHead();
  }

  placeHead() {
    const [a, b] = this.window();
    const x = ((this.position - a) / (b - a)) * this.track.clientWidth;
    this.head.style.transform = `translateX(${x}px)`;
  }

  draw() {
    const width = this.track.clientWidth, height = this.track.clientHeight;
    if (!width || !height) return;
    const ratio = window.devicePixelRatio || 1;
    if (this.canvas.width !== Math.round(width * ratio) || this.canvas.height !== Math.round(height * ratio)) {
      this.canvas.width = Math.round(width * ratio);
      this.canvas.height = Math.round(height * ratio);
    }
    const ctx = this.canvas.getContext("2d");
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, width, height);
    const [a, b] = this.window();
    const x = (ms) => ((ms - a) / (b - a)) * width;

    // Minute ticks
    ctx.fillStyle = "rgba(255,255,255,0.18)";
    const span = b - a;
    const step = span > 1800000 ? 600000 : span > 300000 ? 60000 : span > 60000 ? 10000 : 5000;
    for (let t = Math.ceil(a / step) * step; t <= b; t += step) ctx.fillRect(Math.round(x(t)), 0, 1, 5);

    const top = 7, bar = height - 20;
    for (const e of this.events) {
      const x0 = x(e.start), x1 = Math.max(x(e.end), x0 + 2);
      if (x1 < 0 || x0 > width) continue;
      ctx.fillStyle = e.color;
      ctx.globalAlpha = e.id === this.selectedId ? 1 : 0.75;
      ctx.fillRect(x0, top, x1 - x0, bar);
      if (e.id === this.selectedId) {
        ctx.globalAlpha = 1;
        ctx.strokeStyle = "#ffcc00";
        ctx.lineWidth = 2;
        ctx.strokeRect(x0 - 1, top - 1, x1 - x0 + 2, bar + 2);
      }
    }
    ctx.globalAlpha = 1;
    for (const r of this.recordings) {
      ctx.fillStyle = "rgba(198, 40, 40, 0.6)";
      ctx.fillRect(x(r.start), top, Math.max(2, x(this.position) - x(r.start)), bar);
    }
    ctx.fillStyle = "#ffffff";
    for (const t of this.drawings) {
      const px = x(t);
      if (px < -3 || px > width + 3) continue;
      ctx.beginPath();
      ctx.moveTo(px, height - 2);
      ctx.lineTo(px - 4, height - 10);
      ctx.lineTo(px + 4, height - 10);
      ctx.fill();
    }
    this.placeHead();
  }

  bindPointer() {
    let dragging = false;
    const msAt = (event) => {
      const r = this.track.getBoundingClientRect();
      const [a, b] = this.window();
      const f = Math.max(0, Math.min(1, (event.clientX - r.left) / r.width));
      return Math.round(a + f * (b - a));
    };
    const showTip = (ms, event) => {
      const r = this.track.getBoundingClientRect();
      this.tip.textContent = formatTime(ms);
      this.tip.style.left = `${Math.max(30, Math.min(r.width - 30, event.clientX - r.left))}px`;
      this.tip.classList.add("visible");
    };
    this.track.addEventListener("pointerdown", (event) => {
      dragging = true;
      this.track.setPointerCapture(event.pointerId);
      this.dragWindow = this.window(); // keep the zoomed window still while dragging
      const ms = msAt(event);
      showTip(ms, event);
      this.onSeek(ms, false);
    });
    this.track.addEventListener("pointermove", (event) => {
      if (!dragging) return;
      const ms = msAt(event);
      showTip(ms, event);
      this.onSeek(ms, false);
    });
    const end = (event) => {
      if (!dragging) return;
      dragging = false;
      const ms = msAt(event);
      this.dragWindow = null;
      this.tip.classList.remove("visible");
      this.onSeek(ms, true);
    };
    this.track.addEventListener("pointerup", end);
    this.track.addEventListener("pointercancel", end);
  }
}
