// Analysis view: video + drawings + tagging dashboard + event list, with undo and autosave.

import { api, ApiError } from "./api.js";
import { DashboardPanel, DescriptorForm } from "./dashboard.js";
import {
  HOLD_ALWAYS, HOLD_EVENT, KIND_NAMES, MEASUREMENT_KINDS, TRACK_KINDS, annotationFrame, apply, isClosed,
  itemMatrix, measurement, sceneBounds,
} from "./geometry.js";
import { icon } from "./icons.js";
import {
  DESCRIPTOR, EVENT_TOGGLE, applies, clipRange, descriptorsFor, drawingsFor, eventElement, isEventElement, newDocument,
  pitchElement, recordingEvent, sortEvents, tagEvent, videoInfo,
} from "./model.js";
import { Overlay } from "./overlay.js";
import { Player } from "./player.js";
import { Timeline } from "./timeline.js";
import { TOOLS, ToolController } from "./tools.js";
import { debounce, dialog, el, fill, formatTime, keyLabel, menu, normalizeKey, prefs, toast } from "./util.js";
import { Dictation } from "./voice.js";

const COLORS = ["#ff3b30", "#ffcc00", "#ffffff", "#0a84ff", "#34c759", "#ff9500", "#af52de", "#000000"];
const WIDTHS = [2, 4, 6, 9];
const FONT_SIZES = [[20, "S"], [28, "M"], [40, "L"], [56, "XL"]];
const HOLDS = [
  [0, "Solo este fotograma"], [1000, "1 s"], [2000, "2 s"], [3000, "3 s"], [5000, "5 s"], [10000, "10 s"],
  [HOLD_EVENT, "Hasta el final del evento"], [HOLD_ALWAYS, "Siempre"],
];
const SPEEDS = [0.25, 0.5, 1, 1.5, 2];
const UNDO_LIMIT = 100;
const SAVE_DELAY_MS = 1500;

const DEFAULT_MODE_KEY = "Tab";
// iPad keyboards have no F keys (the desktop uses F2); V is free in the default dashboards.
const DEFAULT_VOICE_KEY = "V";
/** Keys the analysis view already uses, so they cannot be the mode shortcut. */
const RESERVED_KEYS = new Set([" ", "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Escape", "Enter", "Backspace", "Delete"]);

const DEFAULT_STYLE = { color: "#ff3b30", width: 4, dashed: false, filled: false, font_size: 28, hold_ms: 3000 };

export class AnalysisView {
  constructor(root, { onClose }) {
    this.root = root;
    this.onClose = onClose;
    this.video = null;
    this.doc = null;
    this.revision = null;
    this.undoStack = [];
    this.redoStack = [];
    this.selectedEventId = null;
    this.editingEvent = false;  // the dashboard shows the selected event's descriptors
    this.sheet = null;          // descriptor popup shown after tagging
    this.selectedDrawingId = null;
    this.recordings = new Map(); // element id -> {element, start}
    this.drawMode = false;
    this.filter = "";
    this.saveState = "saved";
    this.style = { ...DEFAULT_STYLE, ...prefs.get("style", {}) };
    this.build();
    this.save = debounce(() => this.saveNow(), SAVE_DELAY_MS);
    this.tools = new ToolController(this.toolContext());
    document.addEventListener("keydown", (e) => this.onKey(e));
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "hidden") this.save.flush();
    });
    window.addEventListener("pagehide", () => this.save.flush());
  }

  // =============================================================================== DOM

  build() {
    const r = this.root;
    this.titleNode = el("div", { class: "title" });
    this.saveNode = el("span", { class: "save-state" });
    this.undoButton = el("button", { class: "icon-btn", title: "Deshacer", onclick: () => this.undo() }, icon("undo"));
    this.redoButton = el("button", { class: "icon-btn", title: "Rehacer", onclick: () => this.redo() }, icon("redo"));
    const moreButton = el("button", { class: "icon-btn", title: "Más opciones" }, icon("more"));
    moreButton.addEventListener("click", () => this.openMenu(moreButton));
    const header = el("header", { class: "topbar" },
      el("button", { class: "icon-btn", title: "Volver a la biblioteca", onclick: () => this.close() }, icon("back")),
      this.titleNode, this.saveNode, this.undoButton, this.redoButton, moreButton);

    // Video stage
    this.videoNode = el("video", { playsinline: true, "webkit-playsinline": true, preload: "auto" });
    this.svgNode = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    this.svgNode.classList.add("overlay");
    this.videoBox = el("div", { class: "video-box" }, this.videoNode, this.svgNode);
    this.hintNode = el("div", { class: "draw-hint hidden" });
    this.modeHint = el("div", { class: "draw-hint mode-hint" });
    this.voiceHint = el("div", { class: "draw-hint voice-hint hidden" });
    this.clipBanner = el("div", { class: "clip-banner hidden" });
    this.loadingNode = el("div", { class: "stage-message hidden" });
    this.stage = el("div", { class: "stage" }, this.videoBox, this.hintNode, this.modeHint, this.voiceHint,
      this.clipBanner, this.loadingNode);
    new ResizeObserver(() => this.fitVideo()).observe(this.stage);

    // Drawing pane (right panel, "Dibujo" mode)
    this.toolButtons = new Map();
    const toolGrid = el("div", { class: "tool-grid" }, ...TOOLS.map((t) => {
      const b = el("button", { class: "tool", title: t.label, onclick: () => this.setTool(t.id) }, icon(t.icon), el("span", {}, t.label));
      this.toolButtons.set(t.id, b);
      return b;
    }));
    this.styleRow = el("div", { class: "style-panel" });
    this.selectionBar = el("div", { class: "selection-bar" });
    this.drawPane = el("div", { class: "draw-pane hidden" },
      el("div", { class: "pane-label" }, "Herramienta"), toolGrid,
      el("div", { class: "pane-label" }, "Estilo"), this.styleRow,
      el("div", { class: "spacer" }), this.selectionBar);

    // Transport
    this.playButton = el("button", { class: "icon-btn big", title: "Reproducir / pausa (espacio)", onclick: () => this.player.toggle() }, icon("play", 28));
    this.timeNode = el("div", { class: "time" });
    this.speedButton = el("button", { class: "btn small", title: "Velocidad", onclick: () => this.cycleSpeed() }, "1×");
    this.soundButton = el("button", { class: "icon-btn", title: "Sonido", onclick: () => this.toggleMute() }, icon("sound"));
    this.voiceButton = el("button", { class: "icon-btn", onclick: () => this.toggleVoice() }, icon("mic"));
    const seekStep = () => (prefs.get("seek_step_s", 5) || 5) * 1000;
    const transport = el("div", { class: "transport" },
      el("div", { class: "transport-buttons" },
        el("button", { class: "icon-btn", title: "Retroceder (Mayús+←)", onclick: () => this.player.seekRelative(-seekStep()) }, icon("rewind")),
        el("button", { class: "icon-btn", title: "Fotograma anterior (←)", onclick: () => this.player.step(-1) }, icon("stepback")),
        this.playButton,
        el("button", { class: "icon-btn", title: "Fotograma siguiente (→)", onclick: () => this.player.step(1) }, icon("stepfwd")),
        el("button", { class: "icon-btn", title: "Avanzar (Mayús+→)", onclick: () => this.player.seekRelative(seekStep()) }, icon("forward")),
        this.timeNode, el("div", { class: "spacer" }), this.voiceButton, this.speedButton, this.soundButton),
      el("div", { class: "timeline" }));
    this.timeline = new Timeline(transport.querySelector(".timeline"), (ms, final) => {
      this.player.stopClips();
      this.player.seek(ms, { fast: !final });
    });

    // Sidebar
    this.eventBar = el("div", { class: "event-bar hidden" });
    this.tabButtons = {
      dashboard: el("button", { class: "tab active", onclick: () => this.showTab("dashboard") }, "Tablero"),
      events: el("button", { class: "tab", onclick: () => this.showTab("events") }, "Eventos"),
    };
    this.dashboardBox = el("div", { class: "tab-panel dashboard-panel" });
    this.eventsBox = el("div", { class: "tab-panel events-panel hidden" });
    this.modeButtons = {
      stats: el("button", { class: "mode-btn stats active", "aria-pressed": "true", onclick: () => this.setDrawMode(false) }, icon("stats"), el("span", {}, "Estadísticas")),
      draw: el("button", { class: "mode-btn draw", "aria-pressed": "false", onclick: () => this.setDrawMode(true) }, icon("draw"), el("span", {}, "Dibujo")),
    };
    this.statsPane = el("div", { class: "stats-pane" },
      el("div", { class: "tabs" }, this.tabButtons.dashboard, this.tabButtons.events), this.eventBar,
      this.dashboardBox, this.eventsBox);
    this.sidebar = el("aside", { class: "sidebar" },
      el("div", { class: "mode-switch", role: "group", "aria-label": "Modo de trabajo" }, this.modeButtons.stats, this.modeButtons.draw),
      this.statsPane, this.drawPane);
    this.panel = new DashboardPanel(this.dashboardBox, {
      onEvent: (element) => this.tag(element),
      onCancelRecording: (element) => this.cancelRecording(element),
      onQualifier: (name, value) => this.setQualifier(name, value),
      onLocation: (x, y) => this.setLocation([x, y]),
    });
    this.buildEventsPanel();

    r.append(header, el("div", { class: "workspace" },
      el("div", { class: "stage-col" }, this.stage, transport), this.sidebar));

    // Player and overlay
    this.player = new Player(this.videoNode);
    this.overlay = new Overlay(this.svgNode);
    this.player.addEventListener("time", (e) => this.onTime(e.detail));
    this.player.addEventListener("state", () => this.onPlayerState());
    this.player.addEventListener("clip", (e) => this.onClip(e.detail));
    this.videoNode.addEventListener("error", () => this.showStageMessage(
      "El iPad no puede reproducir este vídeo. Conviértelo a MP4 (H.264) desde la biblioteca."));
    this.videoNode.addEventListener("loadeddata", () => this.showStageMessage(null));
    this.videoNode.addEventListener("click", () => { if (!this.drawMode) this.player.toggle(); });
    this.bindOverlayPointer();
    this.renderStyleRow();
    this.renderModeHint();
    this.buildVoice();
  }

  buildEventsPanel() {
    this.filterSelect = el("select", { class: "filter", onchange: () => { this.filter = this.filterSelect.value; this.renderEvents(); } });
    this.playAllButton = el("button", { class: "btn small primary", onclick: () => this.playFiltered() }, icon("play", 16), " Reproducir");
    this.eventCount = el("span", { class: "muted" });
    this.eventList = el("div", { class: "event-list" });
    this.eventsBox.append(el("div", { class: "events-head" }, this.filterSelect, this.eventCount, el("div", { class: "spacer" }), this.playAllButton), this.eventList);
  }

  fitVideo() {
    const w = this.stage.clientWidth, h = this.stage.clientHeight;
    const vw = this.video?.width || 16, vh = this.video?.height || 9;
    const scale = Math.min(w / vw, h / vh);
    this.videoBox.style.width = `${Math.floor(vw * scale)}px`;
    this.videoBox.style.height = `${Math.floor(vh * scale)}px`;
    this.renderOverlay(true);
  }

  showStageMessage(text) {
    this.loadingNode.textContent = text || "";
    this.loadingNode.classList.toggle("hidden", !text);
  }

  showTab(name) {
    for (const [key, button] of Object.entries(this.tabButtons)) button.classList.toggle("active", key === name);
    this.dashboardBox.classList.toggle("hidden", name !== "dashboard");
    this.eventsBox.classList.toggle("hidden", name !== "events");
    if (name === "dashboard") this.panel.fit();
    if (name === "events") this.scrollToSelectedEvent();
  }

  // =============================================================================== loading

  async open(videoId) {
    this.reset();
    this.showStageMessage("Cargando…");
    let video, analysis, dashboards;
    try {
      [video, analysis, dashboards] = await Promise.all([api.video(videoId), api.analysis(videoId), api.dashboards()]);
    } catch (err) {
      toast(err.message, { error: true });
      this.onClose();
      return;
    }
    this.video = video;
    fill(this.titleNode, el("strong", {}, video.title),
      video.home || video.away ? el("span", { class: "muted" }, ` · ${[video.home, video.away].filter(Boolean).join(" – ")}`) : null);
    document.title = `${video.title} · CoachView`;
    let doc = analysis.document;
    if (!doc) {
      doc = newDocument(video, await this.defaultDashboard(dashboards));
      this.revision = null;
    } else {
      this.revision = analysis.revision;
      if (!doc.dashboard) doc.dashboard = await this.defaultDashboard(dashboards);
      doc.annotations = doc.annotations || [];
      doc.events = doc.events || [];
      doc.settings = { point_before_ms: 3000, point_after_ms: 3000, ...(doc.settings || {}) };
    }
    this.doc = doc;
    this.fps = video.fps || doc.video?.fps || 30;
    this.frameMs = 1000 / this.fps;
    this.overlay.setVideo(video.width || doc.video?.width, video.height || doc.video?.height, this.fps);
    this.fitVideo();
    this.player.load(api.mediaUrl(video.id), this.fps, video.duration_ms);
    this.player.rate = 1;
    this.videoNode.muted = prefs.get("muted", false);
    if (!video.playable) {
      this.showStageMessage(video.job ? "El vídeo se está convirtiendo en el servidor; vuelve cuando termine."
        : "Este vídeo no se puede reproducir en el iPad todavía.");
    }
    this.panel.setDashboard(doc.dashboard);
    this.refresh();
    this.renderModeHint(); // a video always opens in stats mode (reset() leaves drawing mode)
    this.setSaveState("saved");
    api.opened(video.id).catch(() => {});
  }

  async defaultDashboard(dashboards) {
    const preferred = prefs.get("dashboard", null);
    const entry = dashboards.find((d) => d.file === preferred && !d.error) || dashboards.find((d) => !d.error);
    if (!entry) return null;
    try { return await api.dashboard(entry.file); } catch { return null; }
  }

  reset() {
    this.sheet?.close(false);
    this.setVoice(false);
    this.save.flush();
    this.player?.stopClips();
    this.undoStack = [];
    this.redoStack = [];
    this.selectedEventId = null;
    this.selectedDrawingId = null;
    this.recordings.clear();
    this.filter = "";
    this.setDrawMode(false);
    this.doc = null;
  }

  async close() {
    this.sheet?.close(false);
    this.setVoice(false);  // the microphone never stays on outside the analysis
    this.save.flush();
    if (this.saving) await this.saving;
    this.player.pause();
    this.videoNode.removeAttribute("src"); // stop downloading the video
    this.videoNode.load();
    this.doc = null;
    this.onClose();
  }

  // =============================================================================== player

  onTime(ms) {
    this.timeNode.textContent = `${formatTime(ms)} / ${formatTime(this.player.durationMs)}`;
    this.timeline.setPosition(ms);
    if (this.recordings.size) this.showRecordings();
    this.renderOverlay();
  }

  onPlayerState() {
    const playing = this.player.playing;
    this.playButton.replaceChildren(icon(playing ? "pause" : "play", 28));
    this.speedButton.textContent = `${this.player.rate}×`;
    this.soundButton.replaceChildren(icon(this.videoNode.muted ? "mute" : "sound"));
    if (playing && this.tools.busy()) this.tools.cancel();
  }

  cycleSpeed() {
    const i = SPEEDS.indexOf(this.player.rate);
    this.player.rate = SPEEDS[(i + 1) % SPEEDS.length];
  }

  toggleMute() {
    this.videoNode.muted = !this.videoNode.muted;
    prefs.set("muted", this.videoNode.muted);
  }

  onClip(detail) {
    if (!detail) {
      this.clipBanner.classList.add("hidden");
      return;
    }
    const event = this.event(detail.clip.id);
    if (event) this.selectEvent(event.id, { seek: false });
    this.clipBanner.replaceChildren(
      el("span", {}, `Clip ${detail.index + 1} de ${detail.count}${event ? ` · ${event.category}` : ""}`),
      el("button", { class: "icon-btn", title: "Anterior", onclick: () => this.player.skipClip(-1) }, icon("stepback")),
      el("button", { class: "icon-btn", title: "Siguiente", onclick: () => this.player.skipClip(1) }, icon("stepfwd")),
      el("button", { class: "icon-btn", title: "Terminar", onclick: () => { this.player.stopClips(); this.player.pause(); } }, icon("close")));
    this.clipBanner.classList.remove("hidden");
  }

  // =============================================================================== state & undo

  snapshot() {
    const d = this.doc;
    return JSON.stringify({ annotations: d.annotations, events: d.events, calibration: d.calibration, dashboard: d.dashboard, settings: d.settings });
  }

  restore(snapshot) {
    const data = JSON.parse(snapshot);
    const dashboardChanged = JSON.stringify(data.dashboard) !== JSON.stringify(this.doc.dashboard);
    Object.assign(this.doc, data);
    if (dashboardChanged) this.panel.setDashboard(this.doc.dashboard);
    if (!this.event(this.selectedEventId)) this.selectedEventId = null;
    if (!this.annotationById(this.selectedDrawingId)) this.selectedDrawingId = null;
  }

  /** Apply `mutate` as one undoable step. */
  commit(label, mutate) {
    const before = this.snapshot();
    const result = mutate();
    this.pushUndo(before, label);
    this.changed();
    return result;
  }

  pushUndo(snapshot, label) {
    if (snapshot === this.snapshot()) return;
    this.undoStack.push({ snapshot, label });
    if (this.undoStack.length > UNDO_LIMIT) this.undoStack.shift();
    this.redoStack = [];
  }

  undo() {
    if (this.tools.busy()) { this.tools.cancel(); return; }
    const step = this.undoStack.pop();
    if (!step) return;
    this.redoStack.push({ snapshot: this.snapshot(), label: step.label });
    this.restore(step.snapshot);
    toast(`Deshecho: ${step.label}`);
    this.changed();
  }

  redo() {
    const step = this.redoStack.pop();
    if (!step) return;
    this.undoStack.push({ snapshot: this.snapshot(), label: step.label });
    this.restore(step.snapshot);
    toast(`Rehecho: ${step.label}`);
    this.changed();
  }

  /** Something in the document changed: refresh derived data, repaint and schedule a save. */
  changed() {
    this.refresh();
    this.setSaveState("dirty");
    this.save();
  }

  refresh() {
    const d = this.doc;
    if (!d) return;
    sortEvents(d.events);
    for (const e of d.events) e.drawings = drawingsFor(e, d.annotations, d.settings, this.player.durationMs);
    this.undoButton.disabled = !this.undoStack.length;
    this.redoButton.disabled = !this.redoStack.length;
    this.renderEvents();
    this.renderEventBar();
    this.renderTimeline();
    this.renderOverlay(true);
    this.renderStyleRow();
    this.panel.showEvent(this.selectedEvent(), this.otherLocations(), this.editingEvent);
  }

  // =============================================================================== saving

  setSaveState(state) {
    this.saveState = state;
    const text = { saved: "Guardado", dirty: "Sin guardar", saving: "Guardando…", error: "Error al guardar", offline: "Sin conexión" }[state];
    this.saveNode.textContent = text;
    this.saveNode.dataset.state = state;
  }

  serialize() {
    const d = this.doc;
    const unit = (this.video.height || d.video?.height || 720) / 720;
    for (const a of d.annotations) {
      if (TRACK_KINDS.has(a.type)) continue;
      a.frame = annotationFrame(a, this.frameMs);
      const matrix = itemMatrix(a.transform);
      a.attributes = a.attributes || {};
      if (a.type === "text") {
        a.scene_points = [a.transform.position.map((v) => +v.toFixed(2))];
        continue;
      }
      a.points = a.points.map(([x, y]) => [+x.toFixed(2), +y.toFixed(2)]);
      a.scene_points = a.points.map((p) => apply(matrix, p).map((v) => +v.toFixed(2)));
      a.attributes.closed = isClosed(a);
      if (MEASUREMENT_KINDS.has(a.type)) {
        const m = measurement(a, matrix, unit, d.calibration);
        if (m) { a.attributes.value = +m.value.toFixed(4); a.attributes.unit = m.unit; }
      }
    }
    d.video = { ...(d.video || {}), ...videoInfo(this.video) };
    d.created = new Date().toISOString().replace(/\.\d+Z$/, "+00:00");
    return d;
  }

  async saveNow(force = false) {
    if (!this.doc || !this.video) return;
    if (this.saving) {
      await this.saving;
      if (this.saveState !== "dirty") return;
    }
    const videoId = this.video.id;
    this.setSaveState("saving");
    const run = (async () => {
      try {
        const result = await api.saveAnalysis(videoId, this.serialize(), this.revision, force);
        if (this.video?.id !== videoId) return;
        this.revision = result.revision;
        if (this.saveState === "saving") this.setSaveState("saved");
      } catch (err) {
        if (err instanceof ApiError && err.status === 409) {
          this.setSaveState("dirty");
          await this.resolveConflict();
        } else {
          this.setSaveState(err.status === 0 ? "offline" : "error");
          toast(`No se pudo guardar: ${err.message}`, { error: true });
          setTimeout(() => { if (this.saveState !== "saved") this.save(); }, 5000);
        }
      }
    })();
    this.saving = run;
    await run;
    this.saving = null;
  }

  async resolveConflict() {
    const choice = await dialog({
      title: "El análisis ha cambiado en otro dispositivo",
      message: "Alguien ha guardado este análisis desde otro iPad o desde la aplicación de escritorio. "
        + "Puedes cargar su versión (perderás tus cambios recientes) o sobrescribirla con la tuya.",
      ok: "Sobrescribir con la mía", cancel: "Cargar la otra versión",
    });
    if (choice) await this.saveNow(true);
    else await this.open(this.video.id);
  }

  // =============================================================================== events

  event(id) { return this.doc?.events.find((e) => e.id === id) || null; }
  selectedEvent() { return this.event(this.selectedEventId); }

  otherLocations() {
    return (this.doc?.events || []).filter((e) => e.location && e.id !== this.selectedEventId).map((e) => e.location);
  }

  tag(element, at = null) {
    if (!this.doc) return;
    if (!this.video?.playable) { toast("El vídeo todavía no se puede reproducir", { error: true }); return; }
    const position = at ?? this.player.time;
    const duration = this.player.durationMs;
    if (element.type === EVENT_TOGGLE && !this.recordings.has(element.id)) {
      const closed = [];
      if (element.group) {
        for (const [id, rec] of this.recordings) {
          if (rec.element.group === element.group) {
            closed.push(recordingEvent(rec.element, rec.start, position, duration));
            this.recordings.delete(id);
          }
        }
      }
      this.recordings.set(element.id, { element, start: position });
      if (closed.length) {
        this.commit(`Grabar «${closed.map((e) => e.category).join(", ")}»`, () => this.doc.events.push(...closed));
        this.selectEvent(closed[closed.length - 1].id, { seek: false });
      }
      toast(`Grabando «${element.label}» desde ${formatTime(position)}… toca de nuevo para terminar`);
      this.showRecordings();
      return;
    }
    if (prefs.get("pause_on_tag", true) && this.player.playing) this.player.pause();
    let event;
    if (element.type === EVENT_TOGGLE) {
      const rec = this.recordings.get(element.id);
      this.recordings.delete(element.id);
      event = recordingEvent(element, rec.start, position, duration);
    } else {
      event = tagEvent(element, position, duration);
    }
    this.commit(`Etiquetar «${element.label}»`, () => this.doc.events.push(event));
    this.panel.flash(element.id);
    this.showRecordings();
    toast(`Etiquetado «${event.category}» en ${formatTime(event.start_ms)}`);
    const asks = descriptorsFor(this.doc.dashboard, event).length
      || (pitchElement(this.doc.dashboard) && applies(pitchElement(this.doc.dashboard), eventElement(this.doc.dashboard, event)));
    if (asks && prefs.get("ask_descriptors", true)) {
      // Like the desktop: a popup asks for its descriptors; the dashboard keeps only the events.
      this.selectEvent(event.id, { seek: false, editing: false });
      return this.askDescriptors(event);
    }
    this.selectEvent(event.id, { seek: false });
    if (asks) this.showTab("dashboard");
    return null;
  }

  /** Popup with the event's descriptors (and position). Resolves true if saved. */
  askDescriptors(event) {
    return new Promise((resolve) => {
      const state = { ...(event.qualifiers || {}) };
      let location = event.location || null;
      const names = descriptorsFor(this.doc.dashboard, event).map((d) => d.label);
      const autoClose = el("input", { type: "checkbox", checked: !!prefs.get("descriptor_autoclose", false),
        onchange: () => prefs.set("descriptor_autoclose", autoClose.checked) });
      const others = this.otherLocations();
      const form = new DescriptorForm(this.doc.dashboard, event, {
        onQualifier: (name, value) => set(name, value),
        onLocation: (x, y) => { location = [x, y]; form.show(state, location, others); },
      });
      const voiceLine = el("div", { class: "sheet-voice hidden" });
      const sheet = el("div", { class: "dialog descriptor-sheet", role: "dialog", "aria-modal": "true" },
        el("h2", {}, `${event.category} · ${formatTime(event.start_ms)}`),
        voiceLine, form.node,
        el("label", { class: "field check" }, autoClose, el("span", {}, "Cerrar al completar todos los descriptores")),
        el("div", { class: "dialog-buttons" },
          el("button", { type: "button", class: "btn", onclick: () => close(false) }, "Omitir (Esc)"),
          el("button", { type: "button", class: "btn primary", onclick: () => close(true) }, "Guardar (Intro)")));
      const backdrop = el("div", { class: "backdrop sheet-backdrop", tabindex: "-1" }, sheet);
      const set = (name, value) => {
        if (value === null || value === undefined || value === "") delete state[name];
        else state[name] = value;
        form.show(state, location, others);
        if (autoClose.checked && names.length && names.every((n) => state[n] !== undefined)) {
          setTimeout(() => close(true), 250);  // let the last choice be seen
        }
      };
      const close = (save) => {
        if (!this.sheet || this.sheet.backdrop !== backdrop) return;
        this.sheet = null;
        backdrop.remove();
        const target = this.event(event.id);
        if (save && target) {
          const same = JSON.stringify(target.qualifiers || {}) === JSON.stringify(state)
            && JSON.stringify(target.location || null) === JSON.stringify(location);
          if (!same) {
            this.commit(`Descriptores de «${event.category}»`, () => {
              target.qualifiers = { ...state };
              if (location) target.location = location; else delete target.location;
            });
          }
        }
        this.renderVoice();
        resolve(save);
      };
      backdrop.addEventListener("keydown", (e) => {
        e.stopPropagation();  // the analysis shortcuts wait until the popup is closed
        const key = normalizeKey(e);
        if (key === "Escape") { e.preventDefault(); close(false); return; }
        if (key === "Enter") { e.preventDefault(); close(true); return; }
        if (key === this.voiceKey()) { e.preventDefault(); this.toggleVoice(); return; }
        for (const d of descriptorsFor(this.doc.dashboard, event)) {
          const option = (d.options || []).find((o) => o.hotkey && o.hotkey.toUpperCase() === key);
          if (option) { e.preventDefault(); set(d.label, state[d.label] === option.label ? null : option.label); return; }
        }
      });
      this.sheet = { backdrop, event, state, set, close, names, voiceLine };
      form.show(state, location, others);
      document.body.append(backdrop);
      backdrop.focus();
      this.renderVoice();
    });
  }

  cancelRecording(element) {
    this.recordings.delete(element.id);
    this.showRecordings();
    toast(`Grabación de «${element.label}» cancelada`);
  }

  showRecordings() {
    const starts = new Map([...this.recordings].map(([id, r]) => [id, r.start]));
    this.panel.showRecordings(starts, this.player.time);
    this.timeline.set({ recordings: [...this.recordings.values()].map((r) => ({ start: r.start })) });
  }

  /** `editing`: show its descriptors on the dashboard (false for a just-tagged event whose
   *  descriptors are asked in the popup: it stays selected, the dashboard stays clean). */
  selectEvent(id, { seek = true, editing = true } = {}) {
    this.selectedEventId = id;
    const event = this.event(id);
    this.editingEvent = !!event && editing;
    if (event && seek) {
      this.player.stopClips();
      this.player.pause();
      this.player.seek(clipRange(event, this.doc.settings, this.player.durationMs)[0]);
    }
    this.renderEventBar();
    this.renderEvents();
    this.timeline.set({ selectedId: id });
    this.panel.showEvent(event, this.otherLocations(), this.editingEvent);
  }

  setQualifier(name, value) {
    const event = this.selectedEvent();
    if (!event) { toast("Selecciona o etiqueta un evento primero"); return; }
    if ((event.qualifiers[name] ?? null) === (value ?? null)) return;
    this.commit(`${name}: ${value || "—"}`, () => {
      if (value === null || value === "") delete event.qualifiers[name];
      else event.qualifiers[name] = value;
    });
  }

  setLocation(location) {
    const event = this.selectedEvent();
    if (!event) return;
    this.commit("Posición en el campo", () => { event.location = location; });
  }

  setEventBound(which) {
    const event = this.selectedEvent();
    if (!event) return;
    const now = this.player.time;
    this.commit("Ajustar tiempos", () => {
      let start = which === "start" ? now : event.start_ms;
      let end = which === "end" ? now : event.end_ms;
      if (event.kind === "point") {
        event.timestamp_ms = event.start_ms = event.end_ms = now;
        return;
      }
      [start, end] = [Math.min(start, end), Math.max(start, end)];
      event.start_ms = start;
      event.end_ms = end;
    });
  }

  deleteEvent(id) {
    const event = this.event(id);
    if (!event) return;
    this.commit("Eliminar evento", () => { this.doc.events = this.doc.events.filter((e) => e.id !== id); });
    if (this.selectedEventId === id) this.selectEvent(null);
    toast(`Evento «${event.category}» eliminado · puedes deshacerlo`);
  }

  filteredEvents() {
    return this.doc.events.filter((e) => !this.filter || e.category === this.filter);
  }

  playFiltered() {
    const clips = this.filteredEvents().map((e) => {
      const [start, end] = clipRange(e, this.doc.settings, this.player.durationMs);
      return { start, end, id: e.id };
    });
    if (!clips.length) { toast("No hay eventos que reproducir"); return; }
    this.setDrawMode(false);
    this.player.playClips(clips);
  }

  playEvent(event) {
    const [start, end] = clipRange(event, this.doc.settings, this.player.durationMs);
    this.setDrawMode(false);
    this.player.playClips([{ start, end, id: event.id }]);
  }

  renderEvents() {
    if (!this.doc) return;
    const categories = [...new Set(this.doc.events.map((e) => e.category))];
    if (this.filter && !categories.includes(this.filter)) this.filter = "";
    this.filterSelect.replaceChildren(el("option", { value: "" }, "Todas las categorías"),
      ...categories.map((c) => el("option", { value: c, selected: c === this.filter }, c)));
    const events = this.filteredEvents();
    this.eventCount.textContent = `${events.length} evento${events.length === 1 ? "" : "s"}`;
    this.tabButtons.events.textContent = `Eventos (${this.doc.events.length})`;
    this.eventList.replaceChildren(...(events.length ? events.map((e) => this.eventRow(e)) : [
      el("p", { class: "empty" }, this.doc.events.length ? "Ningún evento de esta categoría."
        : "Todavía no hay eventos. Usa los botones del tablero mientras ves el vídeo."),
    ]));
  }

  eventRow(e) {
    const qualifiers = Object.entries(e.qualifiers || {});
    const duration = e.kind === "duration" ? ` · ${((e.end_ms - e.start_ms) / 1000).toFixed(1)} s` : "";
    const row = el("div", { class: `event-row${e.id === this.selectedEventId ? " selected" : ""}`, dataset: { id: e.id } },
      el("span", { class: "event-color", style: { background: e.color } }),
      el("div", { class: "event-main", onclick: () => this.selectEvent(e.id) },
        el("div", { class: "event-title" }, el("strong", {}, e.category),
          el("span", { class: "muted" }, ` ${formatTime(e.start_ms)}${duration}`),
          e.drawings?.length ? el("span", { class: "badge", title: "Dibujos" }, icon("draw", 13), e.drawings.length) : null,
          e.location ? el("span", { class: "badge", title: "Posición en el campo" }, "📍") : null),
        qualifiers.length ? el("div", { class: "event-quals" }, ...qualifiers.map(([k, v]) => el("span", { class: "chip", title: k }, /^\d+$/.test(v) ? `${k}: ${v}` : v))) : null),
      el("button", { class: "icon-btn", title: "Reproducir el clip", onclick: () => this.playEvent(e) }, icon("play", 18)));
    return row;
  }

  scrollToSelectedEvent() {
    const row = this.eventList.querySelector(".event-row.selected");
    if (row) row.scrollIntoView({ block: "nearest" });
  }

  renderEventBar() {
    if (this.dictation) this.renderVoice();  // the voice hint says what is being dictated
    const event = this.selectedEvent();
    this.eventBar.classList.toggle("hidden", !event);
    if (!event) return;
    const duration = event.kind === "duration";
    fill(this.eventBar,
      el("div", { class: "event-bar-row" },
        el("span", { class: "event-color", style: { background: event.color } }),
        el("div", { class: "event-bar-text" }, el("strong", {}, event.category), el("span", { class: "muted" },
          duration ? ` ${formatTime(event.start_ms)} → ${formatTime(event.end_ms)}` : ` ${formatTime(event.timestamp_ms)}`)),
        el("button", { class: "icon-btn danger", title: "Eliminar evento", onclick: () => this.deleteEvent(event.id) }, icon("trash", 20)),
        el("button", { class: "icon-btn", title: "Deseleccionar", onclick: () => this.selectEvent(null) }, icon("close", 20))),
      el("div", { class: "event-bar-row" },
        el("button", { class: "btn small", onclick: () => this.setEventBound("start") }, duration ? "Inicio aquí" : "Mover aquí"),
        duration ? el("button", { class: "btn small", onclick: () => this.setEventBound("end") }, "Fin aquí") : null,
        el("button", { class: "btn small", onclick: () => this.playEvent(event) }, icon("play", 14), " Ver clip")));
  }

  renderTimeline() {
    const d = this.doc;
    this.timeline.set({
      duration: this.player.durationMs || this.video?.duration_ms || 0,
      events: d.events.map((e) => {
        const [start, end] = e.kind === "point" ? [e.timestamp_ms, e.timestamp_ms] : [e.start_ms, e.end_ms];
        return { id: e.id, start, end, color: e.color };
      }),
      drawings: d.annotations.map((a) => a.timestamp_ms),
      selectedId: this.selectedEventId,
    });
  }

  // =============================================================================== drawings

  annotationById(id) { return this.doc?.annotations.find((a) => a.id === id) || null; }
  selectedDrawing() { return this.annotationById(this.selectedDrawingId); }

  unit() { return this.overlay.unit; }

  renderOverlay(force = false) {
    if (!this.doc) return;
    const frame = this.player.frame;
    const visible = this.overlay.visible(this.doc.annotations, frame);
    const key = `${visible.map((a) => a.id).join(",")}|${this.selectedDrawingId}|${this.drawMode}`;
    const moving = visible.some((a) => TRACK_KINDS.has(a.type));
    if (!force && !moving && !this.tools.preview && key === this.overlayKey) return;
    this.overlayKey = key;
    this.overlay.render({
      annotations: visible, frame, calibration: this.doc.calibration,
      selectedId: this.drawMode ? this.selectedDrawingId : null,
      handles: this.drawMode && this.tools.tool === "select", preview: this.tools.preview,
    });
  }

  setDrawMode(on) {
    if (on && !this.doc) return;
    this.drawMode = on;
    if (on) {
      this.player.stopClips();
      this.player.pause();
    } else {
      this.tools?.cancel();
      this.selectedDrawingId = null;
    }
    this.statsPane.classList.toggle("hidden", on);
    this.drawPane.classList.toggle("hidden", !on);
    for (const [mode, button] of Object.entries(this.modeButtons)) {
      const active = (mode === "draw") === on;
      button.classList.toggle("active", active);
      button.setAttribute("aria-pressed", String(active));
    }
    this.hintNode.classList.toggle("hidden", !on);
    this.svgNode.classList.toggle("drawing", on);
    if (on) this.setTool(this.tools.tool === "select" ? prefs.get("tool", "arrow") : this.tools.tool);
    else this.panel.fit();
    this.renderStyleRow();
    this.renderModeHint();
    this.renderOverlay(true);
  }

  modeKey() {
    return prefs.get("mode_key", DEFAULT_MODE_KEY) || DEFAULT_MODE_KEY;
  }

  keyChip() {
    return el("kbd", { class: "key-chip" }, keyLabel(this.modeKey()));
  }

  /** Stats-mode banner on the video; in drawing mode the tool hint (`hintNode`) takes its place. */
  renderModeHint() {
    this.modeHint.classList.toggle("hidden", this.drawMode || !this.doc);
    this.modeHint.replaceChildren(el("span", { class: "mode-dot stats" }),
      el("span", {}, "Modo estadísticas · Toca el tablero o pulsa sus teclas"),
      this.keyChip(), el("span", { class: "muted" }, "Dibujo"));
  }

  setTool(tool) {
    this.tools.setTool(tool);
    if (tool !== "select") prefs.set("tool", tool);
    for (const [id, b] of this.toolButtons) b.classList.toggle("active", id === tool);
    this.renderStyleRow();
    this.renderOverlay(true);
  }

  selectDrawing(id) {
    this.selectedDrawingId = id;
    this.renderStyleRow();
    this.renderOverlay(true);
  }

  deleteDrawing(id) {
    const ann = this.annotationById(id);
    if (!ann) return;
    this.commit(`Eliminar ${KIND_NAMES[ann.type] || "dibujo"}`, () => {
      this.doc.annotations = this.doc.annotations.filter((a) => a.id !== id);
    });
    this.selectedDrawingId = null;
    this.renderStyleRow();
  }

  clearVisibleDrawings() {
    const visible = new Set(this.overlay.visible(this.doc.annotations, this.player.frame).map((a) => a.id));
    if (!visible.size) { toast("No hay dibujos visibles"); return; }
    this.commit("Borrar dibujos visibles", () => {
      this.doc.annotations = this.doc.annotations.filter((a) => !visible.has(a.id));
    });
    this.selectedDrawingId = null;
  }

  /** Hold time for a new drawing: "until the end of the event" is resolved now. */
  resolveHold(hold, timestamp) {
    if (hold !== HOLD_EVENT) return hold;
    const settings = this.doc.settings;
    const candidates = [this.selectedEvent(), ...this.doc.events].filter(Boolean);
    for (const e of candidates) {
      const [start, end] = clipRange(e, settings, this.player.durationMs);
      if (timestamp >= start && timestamp <= end) return Math.max(0, end - timestamp);
    }
    return 3000;
  }

  toolContext() {
    const view = this;
    return {
      get overlay() { return view.overlay; },
      unit: () => view.unit(),
      style: () => ({ ...view.style }),
      frame: () => view.player.frame,
      frameTime: (frame) => view.player.frameTime(frame),
      annotationById: (id) => view.annotationById(id),
      visibleAnnotations: () => view.overlay.visible(view.doc.annotations, view.player.frame),
      boundsOf: (a) => {
        const m = view.overlay.matrixAt(a, view.player.frame);
        return m ? sceneBounds(a, m, view.unit()) : null;
      },
      selectedDrawing: () => view.selectedDrawing(),
      selectDrawing: (id) => view.selectDrawing(id),
      commitNew: (ann) => {
        ann.style.hold_ms = view.resolveHold(ann.style.hold_ms, ann.timestamp_ms);
        view.commit(`Dibujar ${KIND_NAMES[ann.type] || ""}`.trim(), () => view.doc.annotations.push(ann));
        if (ann.type === "text") view.selectDrawing(ann.id);
      },
      askText: async (initial) => {
        const result = await dialog({ title: "Texto", fields: [{ name: "text", label: "Texto", type: "textarea", value: initial }] });
        return result ? result.text.trim() : null;
      },
      editText: async (ann) => {
        const result = await dialog({ title: "Editar texto", fields: [{ name: "text", label: "Texto", type: "textarea", value: ann.attributes.text }] });
        if (!result) return;
        const text = result.text.trim();
        if (!text) view.deleteDrawing(ann.id);
        else view.commit("Editar texto", () => { ann.attributes.text = text; });
      },
      askMeters: (px) => view.askCalibration(px),
      snapshot: () => view.snapshot(),
      pushUndo: (snapshot, label) => view.pushUndo(snapshot, label),
      changed: () => view.changed(),
      render: () => view.renderOverlay(true),
      hint: (text, buttons) => {
        view.hintNode.replaceChildren(el("span", { class: "mode-dot draw" }), el("span", {}, text),
          ...buttons.map((b) => el("button", { class: "btn small", onclick: b.action }, b.label)),
          view.keyChip(), el("span", { class: "muted" }, "Estadísticas"));
      },
    };
  }

  async askCalibration(px) {
    const current = this.doc.calibration?.meters_per_pixel;
    const result = await dialog({
      title: "Calibrar", message: "¿Cuántos metros mide la línea que has trazado?",
      fields: [{ name: "meters", label: "Metros", type: "number", step: "0.1", min: "0.1", inputmode: "decimal",
        value: current ? (current * px).toFixed(1) : "" }],
    });
    const meters = parseFloat(String(result?.meters ?? "").replace(",", "."));
    if (!result || !(meters > 0)) return;
    this.commit("Calibrar", () => { this.doc.calibration = { meters_per_pixel: meters / px }; });
    toast(`Calibrado: 1 m = ${(px / meters).toFixed(1)} px de vídeo`);
  }

  bindOverlayPointer() {
    const svgNode = this.svgNode;
    let active = null;
    svgNode.addEventListener("pointerdown", (event) => {
      if (!this.drawMode || active !== null) return;
      event.preventDefault();
      if (this.player.playing) this.player.pause();
      active = event.pointerId;
      svgNode.setPointerCapture(event.pointerId);
      this.tools.down(this.overlay.toScene(event.clientX, event.clientY), event);
    });
    svgNode.addEventListener("pointermove", (event) => {
      if (event.pointerId !== active) return;
      event.preventDefault();
      const events = event.getCoalescedEvents ? event.getCoalescedEvents() : [event];
      for (const e of events.length ? events : [event]) this.tools.move(this.overlay.toScene(e.clientX, e.clientY), e);
    });
    const end = (event) => {
      if (event.pointerId !== active) return;
      active = null;
      if (event.type === "pointercancel") { this.tools.cancel(); return; }
      this.tools.up(this.overlay.toScene(event.clientX, event.clientY), event);
    };
    svgNode.addEventListener("pointerup", end);
    svgNode.addEventListener("pointercancel", end);
  }

  renderStyleRow() {
    if (!this.styleRow) return;
    const selected = this.drawMode ? this.selectedDrawing() : null;
    const style = selected ? selected.style : this.style;
    const set = (changes) => this.setStyle(changes);
    const line = (label, control) => el("div", { class: "style-line" }, el("span", { class: "style-label" }, label), control);
    const hold = el("select", { class: "hold", title: "Tiempo en pantalla", onchange: () => set({ hold_ms: Number(hold.value) }) },
      ...HOLDS.map(([value, label]) => el("option", { value, selected: value === style.hold_ms }, label)));
    if (!HOLDS.some(([v]) => v === style.hold_ms)) {
      hold.append(el("option", { value: style.hold_ms, selected: true }, `${(style.hold_ms / 1000).toFixed(1)} s`));
    }
    this.styleRow.replaceChildren(
      el("div", { class: "swatches" }, ...COLORS.map((c) => el("button", {
        class: `swatch${style.color?.toLowerCase() === c ? " active" : ""}`, style: { background: c }, title: c, "aria-label": `Color ${c}`,
        onclick: () => set({ color: c }),
      }))),
      el("div", { class: "style-grid" },
        line("Grosor", el("div", { class: "seg" }, ...WIDTHS.map((w) => el("button", {
          class: `seg-btn${style.width === w ? " active" : ""}`, title: `Grosor ${w}`, onclick: () => set({ width: w }),
        }, el("span", { class: "width-dot", style: { height: `${w + 1}px` } }))))),
        line("Trazo", el("div", { class: "seg" },
          el("button", { class: `seg-btn${style.dashed ? " active" : ""}`, onclick: () => set({ dashed: !style.dashed }) }, "Discontinuo"),
          el("button", { class: `seg-btn${style.filled ? " active" : ""}`, onclick: () => set({ filled: !style.filled }) }, "Relleno"))),
        line("Texto", el("div", { class: "seg" }, ...FONT_SIZES.map(([size, label]) => el("button", {
          class: `seg-btn${style.font_size === size ? " active" : ""}`, title: `Texto ${label}`, onclick: () => set({ font_size: size }),
        }, label)))),
        line("En pantalla", hold)));
    this.selectionBar.replaceChildren(...(selected
      ? [el("span", { class: "selection-text" }, "Seleccionado: ", el("strong", {}, KIND_NAMES[selected.type] || "dibujo")),
        el("button", { class: "btn small danger", onclick: () => this.deleteDrawing(selected.id) }, icon("trash", 16), " Borrar")]
      : [el("span", { class: "selection-text muted" }, "Usa «Seleccionar» y toca un dibujo para editarlo o borrarlo")]));
  }

  setStyle(changes) {
    const selected = this.drawMode ? this.selectedDrawing() : null;
    if (selected) {
      if (changes.hold_ms !== undefined) changes.hold_ms = this.resolveHold(changes.hold_ms, selected.timestamp_ms);
      this.commit("Cambiar estilo", () => { selected.style = { ...selected.style, ...changes }; });
    }
    this.style = { ...this.style, ...changes };
    prefs.set("style", this.style);
    this.renderStyleRow();
  }

  // =============================================================================== menu & settings

  openMenu(anchor) {
    const has = !!this.doc;
    menu(anchor, [
      { label: "Cambiar de tablero…", action: () => this.chooseDashboard(), disabled: !has },
      { label: "Ajustes del análisis…", action: () => this.openSettings(), disabled: !has },
      "-",
      { label: "Borrar dibujos visibles", action: () => this.clearVisibleDrawings(), disabled: !has },
      { label: "Quitar calibración", action: () => this.commit("Quitar calibración", () => { this.doc.calibration = null; }),
        disabled: !this.doc?.calibration },
      "-",
      { label: "Exportar eventos (CSV)", action: () => this.download("csv"), disabled: !has },
      { label: "Exportar informe (Excel)", action: () => this.download("xlsx"), disabled: !has },
      "-",
      { label: "Pantalla completa", action: () => this.fullscreen() },
    ]);
  }

  async download(fmt) {
    this.save.flush();
    if (this.saving) await this.saving;
    if (!this.revision) { toast("Etiqueta algo antes de exportar", { error: true }); return; }
    const a = el("a", { href: api.exportUrl(this.video.id, fmt), download: "" });
    document.body.append(a);
    a.click();
    a.remove();
  }

  fullscreen() {
    const target = document.documentElement;
    if (document.fullscreenElement || document.webkitFullscreenElement) {
      (document.exitFullscreen || document.webkitExitFullscreen).call(document);
    } else if (target.requestFullscreen) target.requestFullscreen().catch(() => {});
    else if (target.webkitRequestFullscreen) target.webkitRequestFullscreen();
    else toast("Añade CoachView a la pantalla de inicio para verlo a pantalla completa");
  }

  async chooseDashboard() {
    let dashboards;
    try { dashboards = await api.dashboards(); } catch (err) { toast(err.message, { error: true }); return; }
    const usable = dashboards.filter((d) => !d.error);
    if (!usable.length) { toast("No hay tableros en el servidor", { error: true }); return; }
    const result = await dialog({
      title: "Cambiar de tablero",
      message: "Los eventos ya etiquetados se conservan.",
      fields: [{ name: "file", label: "Tablero", type: "select", value: prefs.get("dashboard", usable[0].file),
        options: usable.map((d) => ({ value: d.file, label: `${d.name} (${d.events} botones)` })) }],
    });
    if (!result) return;
    try {
      const dashboard = await api.dashboard(result.file);
      prefs.set("dashboard", result.file);
      this.recordings.clear();
      this.commit(`Usar el tablero «${dashboard.name}»`, () => { this.doc.dashboard = dashboard; });
      this.panel.setDashboard(dashboard);
      this.panel.showEvent(this.selectedEvent(), this.otherLocations(), this.editingEvent);
    } catch (err) {
      toast(err.message, { error: true });
    }
  }

  async openSettings() {
    const s = this.doc.settings;
    const result = await dialog({
      title: "Ajustes",
      fields: [
        { name: "before", label: "Clip de eventos puntuales: segundos antes", type: "number", step: "0.5", min: "0", value: s.point_before_ms / 1000, inputmode: "decimal" },
        { name: "after", label: "Clip de eventos puntuales: segundos después", type: "number", step: "0.5", min: "0", value: s.point_after_ms / 1000, inputmode: "decimal" },
        { name: "seek", label: "Salto de los botones ⏪ ⏩ (segundos)", type: "number", step: "1", min: "1", value: prefs.get("seek_step_s", 5), inputmode: "decimal" },
        { name: "pause", label: "Pausar el vídeo al etiquetar", type: "checkbox", value: prefs.get("pause_on_tag", true) },
        { name: "ask", label: "Mostrar la ventana de descriptores al etiquetar", type: "checkbox", value: prefs.get("ask_descriptors", true) },
        { name: "modeKey", label: "Atajo para cambiar de modo", type: "key", value: this.modeKey(), reset: DEFAULT_MODE_KEY,
          help: "Alterna entre Estadísticas y Dibujo con el teclado del iPad.",
          validate: (key) => (key === this.voiceKey() ? `${keyLabel(key)} ya activa el dictado.` : this.modeKeyProblem(key)) },
        { name: "voiceKey", label: "Atajo del dictado por voz", type: "key", value: this.voiceKey(), reset: DEFAULT_VOICE_KEY,
          help: "Activa o desactiva el micrófono (también con el botón 🎤). Necesita el servidor con --https.",
          validate: (key) => (key === this.modeKey() ? `${keyLabel(key)} ya cambia de modo.` : this.modeKeyProblem(key)) },
      ],
    });
    if (!result) return;
    if (result.voiceKey && result.voiceKey !== this.voiceKey()) {
      prefs.set("voice_key", result.voiceKey);
      this.renderVoice();
    }
    if (result.modeKey && result.modeKey !== this.modeKey()) {
      prefs.set("mode_key", result.modeKey);
      this.renderModeHint();
      if (this.drawMode) this.tools.setTool(this.tools.tool); // refreshes the tool hint with the new key
    }
    const num = (v, fallback) => { const n = parseFloat(String(v).replace(",", ".")); return Number.isFinite(n) && n >= 0 ? n : fallback; };
    prefs.set("seek_step_s", num(result.seek, 5) || 5);
    prefs.set("pause_on_tag", result.pause);
    prefs.set("ask_descriptors", result.ask);
    const before = Math.round(num(result.before, 3) * 1000), after = Math.round(num(result.after, 3) * 1000);
    if (before !== s.point_before_ms || after !== s.point_after_ms) {
      this.commit("Márgenes de los clips", () => {
        this.doc.settings = { ...s, point_before_ms: before, point_after_ms: after };
      });
    }
  }

  modeKeyProblem(key) {
    if (RESERVED_KEYS.has(key)) return `${keyLabel(key)} ya se usa para controlar el vídeo o los eventos.`;
    const taken = this.panel.hotkeys().find((b) => b.key === key);
    if (taken) return `${keyLabel(key)} ya es la tecla de «${taken.option ? `${taken.element.label}: ${taken.option}` : taken.element.label}» en el tablero.`;
    return null;
  }

  // =============================================================================== voice

  buildVoice() {
    this.dictation = new Dictation();
    this.voiceOn = false;
    this.speechStartMs = null;   // video time when the current sentence began
    this.voiceResume = false;    // the video was playing when an event was said: go on after "listo"
    this.dictation.addEventListener("partial", (e) => this.onVoicePartial(e.detail));
    this.dictation.addEventListener("final", (e) => this.onVoiceFinal(e.detail));
    this.dictation.addEventListener("error", (e) => toast(e.detail, { error: true }));
    this.dictation.addEventListener("state", (e) => { if (!e.detail && this.voiceOn) this.setVoice(false); });
    this.renderVoice();
  }

  voiceKey() {
    return prefs.get("voice_key", DEFAULT_VOICE_KEY) || DEFAULT_VOICE_KEY;
  }

  toggleVoice() { this.setVoice(!this.voiceOn); }

  setVoice(on) {
    if (!this.dictation || on === this.voiceOn) return;
    if (on) {
      if (!this.doc) return;
      if (!this.dictation.start()) return;
      this.voiceOn = true;
    } else {
      this.voiceOn = false;
      this.dictation.stop();
    }
    this.speechStartMs = null;
    this.renderVoice();
  }

  renderVoice(text = null) {
    const key = keyLabel(this.voiceKey());
    this.voiceButton.classList.toggle("listening", this.voiceOn);
    this.voiceButton.title = this.voiceOn ? `Dejar de escuchar (${key})`
      : `Dictado por voz (${key}): di un evento del tablero, sus descriptores y «listo»; «pausa», «continuar», «fin», «deshacer»`;
    this.voiceHint.classList.toggle("hidden", !this.voiceOn);
    if (this.sheet) {
      this.sheet.voiceLine.classList.toggle("hidden", !this.voiceOn);
      if (this.voiceOn) {
        this.sheet.voiceLine.replaceChildren(el("span", { class: "mode-dot" }),
          el("span", {}, text || "Escuchando: di las opciones y «listo» (o «cancelar»)"));
      }
    }
    if (!this.voiceOn) return;
    const editing = this.editingEvent ? this.selectedEvent() : null;
    const help = text || (editing ? `Di los descriptores de «${editing.category}» y «listo»`
      : this.recordings.size ? "Di un evento, o «fin» para terminar la grabación"
      : "Escuchando: di un evento, «pausa» o «continuar»");
    this.voiceHint.replaceChildren(el("span", { class: "mode-dot" }), el("span", {}, help),
      el("kbd", { class: "key-chip" }, key));
  }

  onVoicePartial(text) {
    if (!this.voiceOn) return;
    if (this.speechStartMs === null) this.speechStartMs = this.player.time;
    this.renderVoice(`«${text}»`);
  }

  async onVoiceFinal(text) {
    if (!this.voiceOn || !this.doc) return;
    const start = this.speechStartMs ?? this.player.time;
    this.speechStartMs = null;
    const dashboard = this.doc.dashboard;
    const sheet = this.sheet;   // the descriptor popup takes what is said, like the desktop's dialog
    const editing = sheet ? sheet.event : this.editingEvent ? this.selectedEvent() : null;
    const descriptors = editing ? descriptorsFor(dashboard, editing).map((d) => ({
      name: d.label, options: (d.options || []).map((o) => o.label), kind: d.display,
      min: d.min_value ?? 0, max: d.max_value ?? 15,
    })) : [];
    let actions;
    try {
      ({ actions } = await api.interpretVoice({
        text, descriptors, filled: sheet ? Object.keys(sheet.state) : editing ? Object.keys(editing.qualifiers || {}) : [],
        events: sheet ? [] : (dashboard?.elements || []).filter(isEventElement).map((e) => e.label),
      }));
    } catch (error) {
      toast(error.message, { error: true });
      return;
    }
    if (!actions.length) { this.renderVoice(`No he entendido «${text}»`); return; }
    if (actions.some((a) => a.kind === "stop")) {
      this.stopRecordingByVoice(actions.filter((a) => a.kind === "event").map((a) => a.value), start);
      this.renderVoice();
      return;
    }
    for (const action of actions) {
      if (action.kind === "event") {
        const element = dashboard.elements.find((e) => e.label === action.value && isEventElement(e));
        if (element) this.tagByVoice(element, start);
        break; // later words are about the event just tagged, or stale
      }
      if (action.kind === "choose" || action.kind === "clear") {
        const value = action.kind === "clear" ? null : action.value;
        if (this.sheet) this.sheet.set(action.name, value);
        else if (this.selectedEvent()) this.setQualifier(action.name, value);
      } else if (action.kind === "accept" || action.kind === "cancel") {
        if (this.sheet) this.sheet.close(action.kind === "accept");
        else this.finishVoiceEvent();
        break;
      } else if (action.kind === "pause") {
        this.player.pause();
      } else if (action.kind === "play") {
        this.player.play();
      } else if (action.kind === "undo") {
        this.undo();
      }
    }
    this.renderVoice();
  }

  tagByVoice(element, start) {
    const wasPlaying = this.player.playing;
    const popup = this.tag(element, start);
    if (popup) {  // descriptors asked in the popup: once it closes, the video goes on
      popup.then(() => { if (wasPlaying && !this.player.playing) this.player.play(); });
      return;
    }
    const event = this.selectedEvent();
    const asks = event && event.category === element.label && descriptorsFor(this.doc.dashboard, event).length;
    if (asks) {
      this.voiceResume = this.voiceResume || wasPlaying;  // after "listo"
    } else {
      this.selectEvent(null);
      if (wasPlaying && !this.player.playing) this.player.play();
    }
  }

  /** "listo" / "cancelar": the event's descriptors are done; the video goes on if it was playing. */
  finishVoiceEvent() {
    this.selectEvent(null);
    if (this.voiceResume && !this.player.playing) this.player.play();
    this.voiceResume = false;
  }

  /** "fin" ends the recording named ("fin posesión propia") or, with no name, the last one started. */
  stopRecordingByVoice(labels, at) {
    if (!this.recordings.size) { toast("No hay ninguna grabación en curso"); return; }
    const named = [...this.recordings.values()].filter((r) => labels.includes(r.element.label));
    if (labels.length && !named.length) { toast(`«${labels[0]}» no se está grabando`); return; }
    const latest = [...this.recordings.values()].reduce((a, b) => (b.start > a.start ? b : a));
    for (const rec of named.length ? named : [latest]) this.tagByVoice(rec.element, at);
  }

  // =============================================================================== keyboard

  onKey(event) {
    if (!this.doc || this.root.classList.contains("hidden")) return;
    if (event.target.closest?.("input, textarea, select, .backdrop")) return;
    const mod = event.metaKey || event.ctrlKey;
    const key = event.key;
    if (mod && key.toLowerCase() === "z") { event.preventDefault(); if (event.shiftKey) this.redo(); else this.undo(); return; }
    if (mod && key.toLowerCase() === "y") { event.preventDefault(); this.redo(); return; }
    if (mod || event.altKey) return;
    if (normalizeKey(event) === this.voiceKey() && !this.panel.hotkeys().some((b) => b.key === this.voiceKey())) {
      event.preventDefault();
      this.toggleVoice();
      return;
    }
    if (normalizeKey(event) === this.modeKey() && !this.tools.busy()) {
      event.preventDefault();
      this.setDrawMode(!this.drawMode);
      return;
    }
    const seekStep = (prefs.get("seek_step_s", 5) || 5) * 1000;
    if (key === " ") { event.preventDefault(); this.player.toggle(); return; }
    if (key === "ArrowLeft") { event.preventDefault(); if (event.shiftKey) this.player.seekRelative(-seekStep); else this.player.step(-1); return; }
    if (key === "ArrowRight") { event.preventDefault(); if (event.shiftKey) this.player.seekRelative(seekStep); else this.player.step(1); return; }
    if (key === "Escape") {
      if (this.tools.busy()) this.tools.cancel();
      else if (this.selectedDrawingId) this.selectDrawing(null);
      else if (!this.drawMode) this.selectEvent(null);
      return;
    }
    if (key === "Enter" && this.tools.state?.points) { this.tools.finishPolygon(); return; }
    if (key === "Backspace" || key === "Delete") {
      event.preventDefault();
      if (this.tools.state?.points) this.tools.removeLastPoint();
      else if (this.drawMode && this.selectedDrawingId) this.deleteDrawing(this.selectedDrawingId);
      else if (this.selectedEventId) this.deleteEvent(this.selectedEventId);
      return;
    }
    if (this.drawMode) return; // the dashboard's keys only work in stats mode
    const upper = key.length === 1 ? key.toUpperCase() : key;
    for (const binding of this.panel.hotkeys()) {
      if (binding.key !== upper) continue;
      event.preventDefault();
      if (!binding.option) {
        this.tag(binding.element);
      } else if (binding.element.type === DESCRIPTOR && this.panel.appliesToSelected(binding.element)) {
        const current = this.selectedEvent()?.qualifiers[binding.element.label];
        this.setQualifier(binding.element.label, current === binding.option ? null : binding.option);
      }
      return;
    }
  }
}
