import test from "node:test";
import assert from "node:assert/strict";

import {
  drawWaveformCanvas,
  extractWaveformPeaks,
  loadAndDrawWaveform,
} from "../pipeline/api/static/waveform.js";
import {
  canAppendTakes,
  formatScoreBreakdown,
  getTakeStatusBadge,
  renderTakesPanel,
} from "../pipeline/api/static/takes.js";
import {
  formatRecentEntry,
  renderRecentPanel,
} from "../pipeline/api/static/recent.js";

// ---------------------------------------------------------------------------
// Minimal DOM & Canvas stubs for pure Node tests (no npm deps)
// ---------------------------------------------------------------------------

function createMockCanvas(width = 280, height = 56) {
  const ops = [];
  const ctx = {
    fillStyle: "",
    strokeStyle: "",
    clearRect(x, y, w, h) {
      ops.push({ op: "clearRect", x, y, w, h });
    },
    fillRect(x, y, w, h) {
      ops.push({ op: "fillRect", x, y, w, h, fillStyle: this.fillStyle });
    },
  };
  return {
    tagName: "CANVAS",
    width,
    height,
    attributes: {},
    style: {},
    classList: createClassList(),
    setAttribute(k, v) {
      this.attributes[k] = String(v);
    },
    getAttribute(k) {
      return this.attributes[k] ?? null;
    },
    getContext(kind) {
      return kind === "2d" ? ctx : null;
    },
    _ops: ops,
  };
}

function createClassList() {
  const set = new Set();
  return {
    add(...names) {
      for (const n of names) if (n) set.add(n);
    },
    remove(...names) {
      for (const n of names) set.delete(n);
    },
    contains(name) {
      return set.has(name);
    },
    toArray() {
      return [...set];
    },
  };
}

function createMockElement(tagName, ownerDocument) {
  if (tagName.toUpperCase() === "CANVAS") {
    const c = createMockCanvas();
    c.ownerDocument = ownerDocument;
    c.children = [];
    c.listeners = {};
    c.appendChild = (child) => {
      c.children.push(child);
      return child;
    };
    c.addEventListener = (type, fn) => {
      (c.listeners[type] ||= []).push(fn);
    };
    return c;
  }

  const el = {
    tagName: tagName.toUpperCase(),
    ownerDocument,
    children: [],
    attributes: {},
    listeners: {},
    style: {},
    disabled: false,
    controls: false,
    value: "",
    type: "",
    min: "",
    max: "",
    src: "",
    _textContent: "",
    classList: createClassList(),
    set className(val) {
      el._className = String(val);
      for (const cls of String(val).split(/\s+/).filter(Boolean)) {
        el.classList.add(cls);
      }
    },
    get className() {
      return el.classList.toArray().join(" ");
    },
    set textContent(val) {
      el._textContent = String(val ?? "");
    },
    get textContent() {
      if (el.children.length === 0) return el._textContent;
      return el._textContent + el.children.map((c) => c.textContent).join(" ");
    },
    set innerHTML(val) {
      if (val === "") {
        el.children = [];
        el._textContent = "";
      }
    },
    setAttribute(k, v) {
      el.attributes[k] = String(v);
      if (k === "src") el.src = String(v);
      if (k === "value") el.value = String(v);
      if (k === "class") el.className = String(v);
    },
    getAttribute(k) {
      return el.attributes[k] ?? null;
    },
    appendChild(child) {
      el.children.push(child);
      return child;
    },
    replaceChildren(...nodes) {
      el.children = [...nodes];
      el._textContent = "";
    },
    addEventListener(type, fn) {
      (el.listeners[type] ||= []).push(fn);
    },
    click() {
      if (el.disabled) return;
      for (const fn of el.listeners.click || []) {
        fn({ target: el, currentTarget: el, preventDefault() {} });
      }
    },
    dispatchEvent(evt) {
      for (const fn of el.listeners[evt.type] || []) {
        fn(evt);
      }
    },
  };
  return el;
}

function createMockDocument() {
  const doc = {
    createElement(tag) {
      return createMockElement(tag, doc);
    },
  };
  return doc;
}

function findAll(root, predicate, out = []) {
  if (!root) return out;
  if (predicate(root)) out.push(root);
  for (const child of root.children || []) {
    findAll(child, predicate, out);
  }
  return out;
}

function findOne(root, predicate) {
  return findAll(root, predicate)[0] || null;
}

// ---------------------------------------------------------------------------
// 1. waveform.js tests
// ---------------------------------------------------------------------------

test("extractWaveformPeaks normalizes amplitudes into [0..1] for binCount", () => {
  const samples = new Float32Array([0, 0.25, -0.5, 0.1, -0.25, 0.05]);
  const peaks = extractWaveformPeaks(samples, 3);
  assert.equal(peaks.length, 3);
  for (const p of peaks) {
    assert.ok(p >= 0 && p <= 1, `expected peak in [0..1], got ${p}`);
  }
  assert.equal(peaks[0], 0.5);
  assert.equal(peaks[1], 1);
  assert.equal(peaks[2], 0.5);
});

test("extractWaveformPeaks handles silence, short arrays, and empty input", () => {
  assert.deepEqual(extractWaveformPeaks(new Float32Array(0), 10), []);
  assert.deepEqual(extractWaveformPeaks(new Float32Array([0, 0, 0, 0]), 4), [0, 0, 0, 0]);

  const shortPeaks = extractWaveformPeaks(new Float32Array([0.2, -0.8]), 6);
  assert.equal(shortPeaks.length, 6);
  assert.ok(Math.max(...shortPeaks) === 1);
});

test("drawWaveformCanvas draws background, bars, and playedRatio shading", () => {
  const canvas = createMockCanvas(200, 40);
  drawWaveformCanvas(canvas, [0.2, 0.8, 0.4, 1.0], {
    background: "#111827",
    color: "#38bdf8",
    playedColor: "#f59e0b",
    playedRatio: 0.5,
  });

  const fills = canvas._ops.filter((op) => op.op === "fillRect");
  // 1 background rect + 4 bar rects
  assert.equal(fills.length, 5);
  assert.equal(fills[0].fillStyle, "#111827");
  assert.equal(fills[1].fillStyle, "#f59e0b");
  assert.equal(fills[2].fillStyle, "#f59e0b");
  assert.equal(fills[3].fillStyle, "#38bdf8");
  assert.equal(fills[4].fillStyle, "#38bdf8");
});

test("loadAndDrawWaveform fetches audio, calls decodeAudioData, draws canvas, and closes context", async () => {
  const canvas = createMockCanvas(240, 48);
  const fetchedUrls = [];
  let decodedBufferArg = null;
  let closed = false;

  const fakeArrayBuffer = new ArrayBuffer(16);
  const fakeFetch = async (url) => {
    fetchedUrls.push(url);
    return {
      ok: true,
      status: 200,
      async arrayBuffer() {
        return fakeArrayBuffer;
      },
    };
  };

  class FakeAudioContext {
    async decodeAudioData(buf) {
      decodedBufferArg = buf;
      return {
        duration: 2.5,
        sampleRate: 24000,
        numberOfChannels: 1,
        getChannelData(ch) {
          assert.equal(ch, 0);
          return new Float32Array([0.1, -0.5, 0.25, 1.0, -0.4, 0.2]);
        },
      };
    }
    async close() {
      closed = true;
    }
  }

  const result = await loadAndDrawWaveform({
    audioUrl: "/api/jobs/job-1/files/take1.wav",
    canvas,
    fetchFn: fakeFetch,
    AudioContextCtor: FakeAudioContext,
    binCount: 3,
    style: { color: "#22c55e" },
  });

  assert.deepEqual(fetchedUrls, ["/api/jobs/job-1/files/take1.wav"]);
  assert.equal(decodedBufferArg, fakeArrayBuffer);
  assert.equal(closed, true);
  assert.equal(result.peaks.length, 3);
  assert.equal(result.duration, 2.5);
  assert.ok(canvas._ops.some((op) => op.op === "fillRect" && op.fillStyle === "#22c55e"));
});

test("loadAndDrawWaveform throws on failed fetch", async () => {
  const canvas = createMockCanvas();
  await assert.rejects(
    () =>
      loadAndDrawWaveform({
        audioUrl: "/api/jobs/job-1/files/missing.wav",
        canvas,
        fetchFn: async () => ({ ok: false, status: 404 }),
        AudioContextCtor: class {},
      }),
    /404/
  );
});

test("loadAndDrawWaveform closes AudioContext even when decodeAudioData fails", async () => {
  const canvas = createMockCanvas();
  let closed = false;
  class FailingContext {
    async decodeAudioData() {
      throw new Error("bad audio");
    }
    async close() {
      closed = true;
    }
  }
  await assert.rejects(
    () =>
      loadAndDrawWaveform({
        audioUrl: "/api/jobs/job-1/files/bad.wav",
        canvas,
        fetchFn: async () => ({
          ok: true,
          status: 200,
          async arrayBuffer() {
            return new ArrayBuffer(4);
          },
        }),
        AudioContextCtor: FailingContext,
      }),
    /bad audio/
  );
  assert.equal(closed, true);
});

// ---------------------------------------------------------------------------
// 2. takes.js tests
// ---------------------------------------------------------------------------

function makeSampleJob() {
  return {
    job_id: "job-abc123",
    state: "done",
    mix_preset: "san_khau",
    selected_take: 1,
    selected_mode: "auto",
    selected_reason: "",
    takes_max: 5,
    takes: [
      {
        index: 0,
        audio: "take1.wav",
        audio_url: "/api/jobs/job-abc123/files/take1.wav",
        duration_s: 11.2,
        selected: false,
        asr_status: "ok",
        score: {
          take_index: 0,
          total: 0.62,
          hard_fail: true,
          unscored: false,
          breakdown: {
            cer: 0.4,
            pauses: 0.6,
            tempo: 0.85,
            pitch: 0.9,
            clean: 0.95,
            integrity: 1.0,
          },
          notes: ["CER 0.120 > 0.08", "thiếu 2 pause so với Pause plan"],
          metrics: {
            cer: 0.12,
            pause_expected: 5,
            pause_actual: 3,
            tempo_s_per_syllable: 0.45,
            f0_median_hz: 185,
            lufs: -16.2,
            duration_s: 11.2,
          },
        },
      },
      {
        index: 1,
        audio: "take2.wav",
        audio_url: "/api/jobs/job-abc123/files/take2.wav",
        duration_s: 12.6,
        selected: true,
        asr_status: "ok",
        score: {
          take_index: 1,
          total: 0.93,
          hard_fail: false,
          unscored: false,
          breakdown: {
            cer: 0.98,
            pauses: 1.0,
            tempo: 0.9,
            pitch: 0.88,
            clean: 0.92,
            integrity: 0.95,
          },
          notes: [],
          metrics: {
            cer: 0.002,
            pause_expected: 5,
            pause_actual: 5,
            tempo_s_per_syllable: 0.46,
            f0_median_hz: 182,
            lufs: -15.8,
            duration_s: 12.6,
          },
        },
      },
      {
        index: 2,
        audio: "take3.wav",
        audio_url: "/api/jobs/job-abc123/files/take3.wav",
        duration_s: 12.1,
        selected: false,
        asr_status: "unscored",
        score: {
          take_index: 2,
          total: 0.0,
          hard_fail: false,
          unscored: true,
          breakdown: {},
          notes: ["Unscored: ASR lỗi"],
          metrics: {},
        },
      },
    ],
  };
}

test("formatScoreBreakdown structures 6 metrics, total, and notes", () => {
  const job = makeSampleJob();
  const hardFailFormatted = formatScoreBreakdown(job.takes[0]);
  assert.equal(hardFailFormatted.unscored, false);
  assert.equal(hardFailFormatted.hardFail, true);
  assert.equal(hardFailFormatted.total, 0.62);
  assert.deepEqual(
    hardFailFormatted.items.map((i) => i.key),
    ["cer", "pauses", "tempo", "pitch", "clean", "integrity"]
  );
  assert.equal(hardFailFormatted.items[0].score, 0.4);
  assert.equal(hardFailFormatted.items[0].percent, 40);
  assert.deepEqual(hardFailFormatted.notes, [
    "CER 0.120 > 0.08",
    "thiếu 2 pause so với Pause plan",
  ]);

  const unscoredFormatted = formatScoreBreakdown(job.takes[2]);
  assert.equal(unscoredFormatted.unscored, true);
  assert.equal(unscoredFormatted.total, null);
  assert.equal(unscoredFormatted.items.length, 6);
  assert.equal(unscoredFormatted.items[0].score, null);
  assert.deepEqual(unscoredFormatted.notes, ["Unscored: ASR lỗi"]);
});

test("getTakeStatusBadge distinguishes Auto-pick, Best-effort, Override, Hard-fail, Unscored", () => {
  const job = makeSampleJob();
  assert.equal(getTakeStatusBadge(job.takes[0], job).label, "Hard-fail");
  assert.equal(getTakeStatusBadge(job.takes[1], job).label, "Auto-pick");
  assert.equal(getTakeStatusBadge(job.takes[2], job).label, "Unscored");

  const overrideJob = { ...job, selected_take: 0, selected_mode: "override" };
  const overrideTake0 = { ...job.takes[0], selected: true };
  const overrideBadge = getTakeStatusBadge(overrideTake0, overrideJob);
  assert.equal(overrideBadge.label, "Override");
  assert.equal(overrideBadge.isOverride, true);
  assert.ok(overrideBadge.badges.some((b) => b.label === "Hard-fail"));

  const bestEffortJob = {
    ...job,
    selected_take: 0,
    selected_mode: "best_effort",
    selected_reason: "Tất cả Take đều Hard-fail; chọn Take 1 làm best-effort.",
  };
  const beBadge = getTakeStatusBadge(overrideTake0, bestEffortJob);
  assert.equal(beBadge.label, "Best-effort Take");
  assert.equal(beBadge.isBestEffort, true);
  assert.ok(beBadge.badges.some((b) => b.label === "Hard-fail"));
});

test("canAppendTakes validates count and takes_max and job state", () => {
  const job = makeSampleJob(); // 3 takes, takes_max: 5
  assert.equal(canAppendTakes(job, 1, 5), true);
  assert.equal(canAppendTakes(job, 2, 5), true);
  assert.equal(canAppendTakes(job, 3, 5), false);
  assert.equal(canAppendTakes(job, 0, 5), false);
  assert.equal(canAppendTakes({ ...job, state: "running" }, 1, 5), false);
  assert.equal(canAppendTakes({ ...job, state: "queued" }, 1, 5), false);
  assert.equal(canAppendTakes(null, 1, 5), false);
});

test("renderTakesPanel renders Take grid, waveforms, breakdown, badges, and wires actions", async () => {
  const doc = createMockDocument();
  const container = doc.createElement("div");
  const job = makeSampleJob();

  const presets = {
    selected: "san_khau",
    presets: [
      { name: "san_khau", label: "Sân khấu" },
      { name: "san_khau_kho", label: "Sân khấu khô" },
    ],
  };

  const selectedCalls = [];
  const remixCalls = [];
  const appendCalls = [];
  const fetchedWaveUrls = [];

  class FakeAudioContext {
    async decodeAudioData() {
      return {
        duration: 1.0,
        sampleRate: 24000,
        getChannelData: () => new Float32Array([0.1, -0.5, 0.8, -0.3]),
      };
    }
    async close() {}
  }

  const fakeFetch = async (url) => {
    fetchedWaveUrls.push(url);
    return {
      ok: true,
      status: 200,
      async arrayBuffer() {
        return new ArrayBuffer(8);
      },
    };
  };

  renderTakesPanel(container, {
    job,
    presets,
    busy: false,
    onSelectTake: (idx) => selectedCalls.push(idx),
    onRemix: (preset) => remixCalls.push(preset),
    onAppendTakes: (count) => appendCalls.push(count),
    waveformDeps: {
      fetchFn: fakeFetch,
      AudioContextCtor: FakeAudioContext,
      binCount: 4,
    },
  });

  // Wait microtasks for async waveform decoding/drawing
  await new Promise((r) => setTimeout(r, 10));

  const cards = findAll(container, (el) => el.getAttribute("data-role") === "take-card");
  assert.equal(cards.length, 3);
  assert.ok(cards[1].classList.contains("is-selected"));
  assert.ok(!cards[0].classList.contains("is-selected"));

  // Audio elements point to take.audio_url
  const audios = findAll(container, (el) => el.tagName === "AUDIO");
  assert.equal(audios.length, 3);
  assert.equal(audios[0].src, "/api/jobs/job-abc123/files/take1.wav");
  // The native element is driven by the custom transport and must not take a tab stop.
  assert.equal(audios[1].controls, false);
  assert.equal(audios[1].getAttribute("tabindex"), "-1");
  assert.equal(audios[1].getAttribute("aria-hidden"), "true");

  // Mini-transport controls & tabular timecodes
  const playButtons = findAll(container, (el) => el.getAttribute("data-role") === "take-play-btn");
  assert.equal(playButtons.length, 3);
  const timecodes = findAll(container, (el) => el.getAttribute("data-role") === "take-timecode");
  assert.equal(timecodes.length, 3);
  assert.match(timecodes[0].textContent, /\d{2}:\d{2} \/ \d{2}:\d{2}/);

  // Waveform canvases loaded from each take's audio_url
  assert.deepEqual(fetchedWaveUrls, [
    "/api/jobs/job-abc123/files/take1.wav",
    "/api/jobs/job-abc123/files/take2.wav",
    "/api/jobs/job-abc123/files/take3.wav",
  ]);
  const canvases = findAll(container, (el) => el.tagName === "CANVAS");
  assert.equal(canvases.length, 3);
  assert.ok(canvases[0]._ops.some((op) => op.op === "fillRect"));
  // The waveform is the keyboard seek affordance now.
  assert.equal(canvases[0].getAttribute("tabindex"), "0");
  assert.equal(canvases[0].getAttribute("role"), "slider");

  // Check card text contains Take numbers, badges, breakdown & deduction notes
  assert.match(cards[0].textContent, /Take 1/);
  assert.match(cards[0].textContent, /Hard-fail/);
  assert.match(cards[0].textContent, /CER 0\.120 > 0\.08/);
  assert.match(cards[1].textContent, /Take 2/);
  assert.match(cards[1].textContent, /Auto-pick/);
  assert.match(cards[2].textContent, /Unscored/);

  // Override button click on Take 1
  const selectButtons = findAll(
    cards[0],
    (el) => el.getAttribute("data-role") === "select-take-btn"
  );
  assert.equal(selectButtons.length, 1);
  selectButtons[0].click();
  assert.deepEqual(selectedCalls, [0]);

  // Change preset mix & click Remix (0đ TTS)
  const mixSelect = findOne(container, (el) => el.getAttribute("data-role") === "mix-preset");
  mixSelect.value = "san_khau_kho";
  const remixBtn = findOne(container, (el) => el.getAttribute("data-role") === "remix-btn");
  assert.match(remixBtn.textContent, /Remix/);
  remixBtn.click();
  assert.deepEqual(remixCalls, ["san_khau_kho"]);
  assert.equal(appendCalls.length, 0);

  // Append takes input & button
  const appendInput = findOne(container, (el) => el.getAttribute("data-role") === "append-count");
  appendInput.value = "2";
  const appendBtn = findOne(
    container,
    (el) => el.getAttribute("data-role") === "append-takes-btn"
  );
  assert.equal(appendBtn.disabled, false);
  appendBtn.click();
  assert.deepEqual(appendCalls, [2]);
});

test("renderTakesPanel reuses cached waveform peaks across rebuilds", async () => {
  const doc = createMockDocument();
  const job = makeSampleJob();
  const url = "/api/jobs/job-cache/files/take1.wav";
  const cachedJob = {
    ...job,
    job_id: "job-cache",
    takes: [{ ...job.takes[0], audio_url: url }],
  };
  const fetched = [];
  class FakeAudioContext {
    async decodeAudioData() {
      return {
        duration: 11.2,
        sampleRate: 24000,
        getChannelData: () => new Float32Array([0.1, -0.5, 0.8, -0.3]),
      };
    }
    async close() {}
  }
  const waveformDeps = {
    fetchFn: async (requested) => {
      fetched.push(requested);
      return {
        ok: true,
        status: 200,
        async arrayBuffer() {
          return new ArrayBuffer(8);
        },
      };
    },
    AudioContextCtor: FakeAudioContext,
    binCount: 4,
  };

  renderTakesPanel(doc.createElement("div"), { job: cachedJob, waveformDeps });
  await new Promise((r) => setTimeout(r, 10));
  renderTakesPanel(doc.createElement("div"), { job: cachedJob, waveformDeps });
  await new Promise((r) => setTimeout(r, 10));

  assert.equal(fetched.filter((requested) => requested === url).length, 1);
});

test("renderTakesPanel surfaces manual audio edit actions, stale note, and cache-busts audio", async () => {
  const doc = createMockDocument();
  const container = doc.createElement("div");
  const job = makeSampleJob();
  job.updated_at = "2026-12-02T10:00:00.000Z";
  job.takes[0] = {
    ...job.takes[0],
    manual_edit: {
      at: "2026-12-02T10:00:00.000Z",
      original_file: "take1.pre_edit.wav",
      duration_s: 4.2,
    },
    score_status: "stale",
  };
  const uploaded = [];

  class FakeAudioContext {
    async decodeAudioData() {
      return {
        duration: 1.0,
        sampleRate: 24000,
        getChannelData: () => new Float32Array([0.1, -0.5, 0.8]),
      };
    }
    async close() {}
  }

  renderTakesPanel(container, {
    job,
    presets: [],
    busy: false,
    onReplaceTakeAudio: (takeIndex, file) => uploaded.push({ takeIndex, file }),
    waveformDeps: {
      fetchFn: async () => ({
        ok: true,
        status: 200,
        async arrayBuffer() {
          return new ArrayBuffer(8);
        },
      }),
      AudioContextCtor: FakeAudioContext,
      binCount: 4,
    },
  });
  await new Promise((r) => setTimeout(r, 10));

  const cards = findAll(container, (el) => el.getAttribute("data-role") === "take-card");
  assert.match(cards[0].textContent, /Đã sửa tay/);
  assert.ok(
    getTakeStatusBadge(job.takes[0], job).badges.some((b) => b.label === "Đã sửa tay")
  );

  const staleNote = findOne(
    cards[0],
    (el) => el.getAttribute("data-role") === "take-stale-note"
  );
  assert.ok(staleNote);
  assert.match(staleNote.textContent, /Score cũ — audio đã sửa tay/);

  const download = findOne(
    cards[0],
    (el) => el.getAttribute("data-role") === "download-take-audio"
  );
  assert.equal(
    download.getAttribute("href"),
    "/api/jobs/job-abc123/files/take1.wav?v=2026-12-02T10%3A00%3A00.000Z"
  );
  assert.equal(download.getAttribute("download"), "job-abc123-take1.wav");

  const audio = findOne(cards[0], (el) => el.tagName === "AUDIO");
  assert.equal(
    audio.src,
    "/api/jobs/job-abc123/files/take1.wav?v=2026-12-02T10%3A00%3A00.000Z"
  );

  const replaceBtn = findOne(
    cards[0],
    (el) => el.getAttribute("data-role") === "replace-take-audio"
  );
  assert.ok(replaceBtn);
  const replaceInput = findOne(
    cards[0],
    (el) => el.getAttribute("data-role") === "replace-take-input"
  );
  const file = { name: "edited.wav" };
  replaceInput.files = [file];
  replaceInput.dispatchEvent({ type: "change" });
  assert.deepEqual(uploaded, [{ takeIndex: 0, file }]);
});

test("renderTakesPanel disables append button when at takes_max or busy", () => {
  const doc = createMockDocument();
  const container = doc.createElement("div");
  const fullJob = makeSampleJob();
  fullJob.takes.push(
    { index: 3, audio_url: "/api/jobs/job-abc123/files/take4.wav", score: null },
    { index: 4, audio_url: "/api/jobs/job-abc123/files/take5.wav", score: null }
  );

  renderTakesPanel(container, {
    job: fullJob,
    presets: [],
    busy: false,
    onSelectTake: () => {},
    onRemix: () => {},
    onAppendTakes: () => {},
  });

  const appendBtn = findOne(
    container,
    (el) => el.getAttribute("data-role") === "append-takes-btn"
  );
  assert.equal(appendBtn.disabled, true);

  const containerBusy = doc.createElement("div");
  renderTakesPanel(containerBusy, {
    job: makeSampleJob(),
    presets: [],
    busy: true,
    onSelectTake: () => {},
    onRemix: () => {},
    onAppendTakes: () => {},
  });
  const remixBtnBusy = findOne(
    containerBusy,
    (el) => el.getAttribute("data-role") === "remix-btn"
  );
  const appendBtnBusy = findOne(
    containerBusy,
    (el) => el.getAttribute("data-role") === "append-takes-btn"
  );
  assert.equal(remixBtnBusy.disabled, true);
  assert.equal(appendBtnBusy.disabled, true);

  // Best-effort selection reason banner
  const containerBestEffort = doc.createElement("div");
  const bestEffortJob = makeSampleJob();
  bestEffortJob.selected_take = 0;
  bestEffortJob.selected_mode = "best_effort";
  bestEffortJob.selected_reason = "Tất cả Take đều Hard-fail; chọn Take 1 làm best-effort.";
  renderTakesPanel(containerBestEffort, {
    job: bestEffortJob,
    presets: { mix: { selected: "san_khau", presets: [{ name: "san_khau", label: "Sân khấu" }] } },
    busy: false,
  });
  const reasonBanner = findOne(
    containerBestEffort,
    (el) => el.getAttribute("data-role") === "selection-reason"
  );
  assert.ok(reasonBanner);
  assert.match(reasonBanner.textContent, /best-effort/);
});

// ---------------------------------------------------------------------------
// 3. recent.js tests
// ---------------------------------------------------------------------------

test("formatRecentEntry formats metadata and error indicators", () => {
  const ok = formatRecentEntry({
    job_id: "job-101",
    title: "Mưa xuân",
    state: "done",
    cost_usd: 0.0325,
    created_at: "2026-12-01T00:00:00Z",
  });
  assert.equal(ok.jobId, "job-101");
  assert.equal(ok.title, "Mưa xuân");
  assert.equal(ok.state, "done");
  assert.equal(ok.hasError, false);
  assert.match(ok.costText, /\$0\.0325/);
  assert.match(ok.timeText, /^\d{2}:\d{2}:\d{2}$/);

  const corrupt = formatRecentEntry({
    job_id: "job-bad",
    title: "",
    state: "failed",
    cost_usd: 0,
    created_at: "2026-11-30T10:00:00Z",
    error: "manifest.json không phải JSON hợp lệ",
  });
  assert.equal(corrupt.hasError, true);
  assert.equal(corrupt.isCorrupt, true);
  assert.match(corrupt.error, /manifest\.json/);
});

test("renderRecentPanel renders list, error indicator, active job, refresh, and reopen click", () => {
  const doc = createMockDocument();
  const container = doc.createElement("div");
  const selectedIds = [];
  let refreshed = 0;

  const jobs = [
    {
      job_id: "job-101",
      title: "Mưa xuân",
      state: "done",
      cost_usd: 0.031,
      created_at: "2026-12-01T00:00:00Z",
    },
    {
      job_id: "job-102",
      title: "",
      state: "failed",
      cost_usd: 0.012,
      created_at: "2026-11-30T22:00:00Z",
      error: "manifest hỏng",
    },
  ];

  renderRecentPanel(container, {
    jobs,
    activeJobId: "job-101",
    onSelectJob: (id) => selectedIds.push(id),
    onRefresh: () => {
      refreshed += 1;
    },
  });

  assert.match(container.textContent, /Render gần đây/);

  const items = findAll(container, (el) => el.getAttribute("data-role") === "recent-item");
  assert.equal(items.length, 2);
  assert.ok(items[0].classList.contains("is-active"));
  assert.match(items[0].textContent, /Mưa xuân/);
  assert.match(items[0].textContent, /job-101/);
  assert.match(items[0].textContent, /done/);
  assert.match(items[0].textContent, /\$0\.0310/);

  const errorBadge = findOne(
    items[1],
    (el) => el.getAttribute("data-role") === "recent-error"
  );
  assert.ok(errorBadge);
  assert.match(errorBadge.textContent, /manifest hỏng/);

  items[1].click();
  assert.deepEqual(selectedIds, ["job-102"]);

  const refreshBtn = findOne(
    container,
    (el) => el.getAttribute("data-role") === "recent-refresh-btn"
  );
  assert.ok(refreshBtn);
  refreshBtn.click();
  assert.equal(refreshed, 1);
});

test("renderTakesPanel wires music selection + retry-score, and renderRecentPanel wires delete", () => {
  const doc = createMockDocument();
  const takesContainer = doc.createElement("div");
  let remixArgs = null;
  let retryForceVal = null;

  renderTakesPanel(takesContainer, {
    job: {
      ...makeSampleJob(),
      music: "music/rain.mp3",
      stages: { score: { status: "failed" } },
    },
    presets: { mix: { selected: "san_khau", presets: [{ name: "san_khau", label: "Sân khấu" }] } },
    musicTracks: [
      { name: "default.m4a", path: "music/default.m4a", is_default: true },
      { name: "rain.mp3", path: "music/rain.mp3", is_default: false },
    ],
    busy: false,
    onRemix: (preset, music) => {
      remixArgs = { preset, music };
    },
    onRetryScore: (forceAsr) => {
      retryForceVal = forceAsr;
    },
  });

  const musicSelect = findOne(takesContainer, (el) => el.getAttribute("data-role") === "music-select");
  assert.equal(musicSelect.value, "music/rain.mp3");
  const remixBtn = findOne(takesContainer, (el) => el.getAttribute("data-role") === "remix-btn");
  remixBtn.click();
  assert.deepEqual(remixArgs, { preset: "san_khau", music: "music/rain.mp3" });

  const forceCb = findOne(takesContainer, (el) => el.getAttribute("data-role") === "force-asr-checkbox");
  forceCb.checked = true;
  const retryScoreBtn = findOne(takesContainer, (el) => el.getAttribute("data-role") === "retry-score-btn");
  retryScoreBtn.click();
  assert.equal(retryForceVal, true);

  const recentContainer = doc.createElement("div");
  const deleted = [];
  renderRecentPanel(recentContainer, {
    jobs: [
      { job_id: "job-done", title: "Bài A", state: "done", cost_usd: 0.01 },
      { job_id: "job-run", title: "Bài B", state: "running", cost_usd: 0.01 },
    ],
    onDeleteJob: (id) => deleted.push(id),
  });
  const delButtons = findAll(recentContainer, (el) => el.getAttribute("data-role") === "recent-delete-btn");
  assert.equal(delButtons.length, 2);
  assert.equal(delButtons[0].disabled, false);
  assert.equal(delButtons[1].disabled, true);
  delButtons[0].click();
  assert.deepEqual(deleted, ["job-done"]);
});

test("renderTakesPanel wires intro/outro padding inputs, syncs presets, and disables on dry preset", () => {
  const doc = createMockDocument();
  const container = doc.createElement("div");
  let remixPayload = null;
  let selectPayload = null;

  renderTakesPanel(container, {
    job: {
      ...makeSampleJob(),
      mix_preset: "san_khau",
      intro_delay_sec: 2.0,
      outro_tail_sec: 4.0,
    },
    presets: {
      mix: {
        selected: "san_khau",
        presets: [
          {
            name: "san_khau",
            label: "Sân khấu",
            music_db: -22.0,
            intro_delay_sec: 2.0,
            outro_tail_sec: 4.0,
          },
          {
            name: "san_khau_kho",
            label: "Sân khấu khô",
            music_db: null,
            intro_delay_sec: 0.0,
            outro_tail_sec: 0.0,
          },
        ],
      },
    },
    busy: false,
    onRemix: (preset, music, padding) => {
      remixPayload = { preset, music, padding };
    },
    onSelectTake: (takeIndex, preset, music, padding) => {
      selectPayload = { takeIndex, preset, music, padding };
    },
  });

  const mixSelect = findOne(container, (el) => el.getAttribute("data-role") === "mix-preset");
  const introInput = findOne(container, (el) => el.getAttribute("data-role") === "mix-intro-delay");
  const outroInput = findOne(container, (el) => el.getAttribute("data-role") === "mix-outro-tail");
  const remixBtn = findOne(container, (el) => el.getAttribute("data-role") === "remix-btn");

  assert.equal(introInput.value, "2");
  assert.equal(outroInput.value, "4");
  assert.equal(introInput.disabled, false);
  assert.equal(outroInput.disabled, false);

  introInput.value = "1.5";
  outroInput.value = "2.5";
  for (const fn of introInput.listeners.input || []) fn();
  remixBtn.click();
  assert.deepEqual(remixPayload, {
    preset: "san_khau",
    music: null,
    padding: { intro_delay_sec: 1.5, outro_tail_sec: 2.5 },
  });

  const selectBtns = findAll(container, (el) => el.getAttribute("data-role") === "select-take-btn");
  selectBtns[0].click();
  assert.deepEqual(selectPayload, {
    takeIndex: 0,
    preset: "san_khau",
    music: null,
    padding: { intro_delay_sec: 1.5, outro_tail_sec: 2.5 },
  });

  // Switching to dry preset resets to 0, disables padding inputs, and omits padding override
  mixSelect.value = "san_khau_kho";
  for (const fn of mixSelect.listeners.change || []) fn();
  assert.equal(introInput.disabled, true);
  assert.equal(outroInput.disabled, true);
  assert.equal(introInput.value, "0");
  assert.equal(outroInput.value, "0");
  remixBtn.click();
  assert.equal(remixPayload.preset, "san_khau_kho");
  assert.equal(remixPayload.padding, undefined);

  // Legacy/partial job with null padding must not coerce null to 0 on music preset
  const nullPadContainer = doc.createElement("div");
  renderTakesPanel(nullPadContainer, {
    job: {
      ...makeSampleJob(),
      mix_preset: "san_khau",
      intro_delay_sec: null,
      outro_tail_sec: null,
    },
    presets: {
      mix: {
        selected: "san_khau",
        presets: [
          {
            name: "san_khau",
            label: "Sân khấu",
            music_db: -22.0,
            intro_delay_sec: 2.0,
            outro_tail_sec: 4.0,
          },
        ],
      },
    },
  });
  assert.equal(
    findOne(nullPadContainer, (el) => el.getAttribute("data-role") === "mix-intro-delay").value,
    "2"
  );
  assert.equal(
    findOne(nullPadContainer, (el) => el.getAttribute("data-role") === "mix-outro-tail").value,
    "4"
  );
});

test("formatRecentEntry and renderRecentPanel display created_by owner when present", () => {
  const formatted = formatRecentEntry({
    job_id: "job-owner-1",
    title: "Tây Tiến",
    state: "done",
    cost_usd: 0.02,
    created_at: "2026-12-02T10:00:00Z",
    created_by: { sub: "u1", name: "Lan Anh", email: "lananh@example.com" },
  });
  assert.deepEqual(formatted.createdBy, {
    sub: "u1",
    name: "Lan Anh",
    email: "lananh@example.com",
  });

  const doc = createMockDocument();
  const container = doc.createElement("div");
  renderRecentPanel(container, {
    jobs: [
      {
        job_id: "job-owner-1",
        title: "Tây Tiến",
        state: "done",
        cost_usd: 0.02,
        created_at: "2026-12-02T10:00:00Z",
        created_by: { sub: "u1", name: "Lan Anh", email: "lananh@example.com" },
      },
    ],
  });
  const ownerEl = findOne(container, (el) => el.className === "recent-owner");
  assert.ok(ownerEl);
  assert.equal(ownerEl.textContent, "Lan Anh");
});
