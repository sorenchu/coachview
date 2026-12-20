// <video> wrapper: frame-accurate stepping, per-frame callbacks and clip playlists.

export class Player extends EventTarget {
  constructor(video) {
    super();
    this.video = video;
    this.fps = 30;
    this.frameMs = 1000 / 30;
    this.durationMs = 0;
    this.clips = null;       // [{start, end, id}] being played as a playlist
    this.clipIndex = -1;
    this._loop = null;
    this._lastEmit = -1;
    video.playsInline = true;
    video.preload = "auto";
    for (const name of ["play", "pause", "seeked", "loadedmetadata", "ratechange", "volumechange", "ended", "waiting", "playing"]) {
      video.addEventListener(name, () => {
        if (name === "play") this._startLoop();
        if (name === "loadedmetadata" && !this.durationMs) this.durationMs = Math.round(video.duration * 1000);
        this._emit("state");
        if (name === "seeked" || name === "pause") this._tick(true);
      });
    }
    video.addEventListener("timeupdate", () => { if (video.paused) this._tick(true); });
  }

  load(url, fps, durationMs) {
    this.fps = fps || 30;
    this.frameMs = 1000 / this.fps;
    this.durationMs = durationMs || 0;
    this.stopClips();
    this.video.src = url;
    this.video.load();
  }

  _emit(type, detail) {
    this.dispatchEvent(new CustomEvent(type, { detail }));
  }

  // --- time -----------------------------------------------------------------------

  get time() { return Math.round(this.video.currentTime * 1000); }
  get playing() { return !this.video.paused && !this.video.ended; }
  frameAt(ms) { return Math.trunc(ms / this.frameMs + 0.5); }
  frameTime(frame) { return Math.round(frame * this.frameMs); }
  /** Index of the frame on screen: browsers show the last frame whose start is <= currentTime. */
  get frame() { return Math.floor((this.video.currentTime * 1000) / this.frameMs + 1e-4); }
  get lastFrame() { return this.durationMs ? this.frameAt(this.durationMs) : Infinity; }

  seek(ms, { fast = false } = {}) {
    const max = this.durationMs || (this.video.duration * 1000) || ms;
    const target = Math.max(0, Math.min(ms, max)) / 1000;
    if (fast && typeof this.video.fastSeek === "function") this.video.fastSeek(target);
    else this.video.currentTime = target;
    this._tick(true);
  }

  /** Show frame `frame` exactly: aim a little past its start so rounding never shows the previous one. */
  goToFrame(frame) {
    const f = Math.max(0, Math.min(frame, this.lastFrame));
    this.video.currentTime = ((f + 0.3) * this.frameMs) / 1000;
    this._tick(true);
  }

  step(frames) {
    this.stopClips();
    if (this.playing) this.video.pause();
    this.goToFrame(this.frame + frames);
  }

  seekRelative(ms) {
    this.stopClips();
    this.seek(this.time + ms);
  }

  play() {
    const promise = this.video.play();
    if (promise) promise.catch(() => {});
  }

  pause() { this.video.pause(); }

  toggle() {
    if (this.playing) this.pause();
    else {
      if (this.video.ended) this.seek(0);
      this.play();
    }
  }

  set rate(value) { this.video.playbackRate = value; }
  get rate() { return this.video.playbackRate; }

  // --- clip playlists ----------------------------------------------------------------

  /** Play [{start, end, id}] one after the other, then pause. */
  playClips(clips) {
    this.clips = clips.filter((c) => c.end > c.start);
    this.clipIndex = -1;
    if (!this.clips.length) { this.clips = null; return; }
    this._nextClip();
  }

  _nextClip() {
    this.clipIndex += 1;
    if (this.clipIndex >= this.clips.length) {
      this.pause();
      this.stopClips();
      return;
    }
    const clip = this.clips[this.clipIndex];
    this.seek(clip.start);
    this.play();
    this._emit("clip", { index: this.clipIndex, count: this.clips.length, clip });
  }

  skipClip(delta) {
    if (!this.clips) return;
    this.clipIndex = Math.max(-1, Math.min(this.clips.length - 1, this.clipIndex + delta - 1));
    this._nextClip();
  }

  stopClips() {
    if (this.clips) {
      this.clips = null;
      this.clipIndex = -1;
      this._emit("clip", null);
    }
  }

  // --- per-frame updates ----------------------------------------------------------------

  _startLoop() {
    if (this._loop) return;
    const video = this.video;
    const useVfc = typeof video.requestVideoFrameCallback === "function";
    const step = () => {
      if (video.paused || video.ended) { this._loop = null; this._tick(true); return; }
      this._tick(false);
      this._loop = useVfc ? video.requestVideoFrameCallback(step) : requestAnimationFrame(step);
    };
    this._loop = useVfc ? video.requestVideoFrameCallback(step) : requestAnimationFrame(step);
  }

  _tick(force) {
    const time = this.time;
    if (this.clips && this.playing) {
      const clip = this.clips[this.clipIndex];
      if (clip && time >= clip.end) {
        this._nextClip();
        return;
      }
    }
    if (!force && time === this._lastEmit) return;
    this._lastEmit = time;
    this._emit("time", time);
  }
}
