import { drawWaveformCanvas, loadAndDrawWaveform } from "./waveform.js";

const BREAKDOWN_METRICS = [
  { key: "cer", label: "CER" },
  { key: "pauses", label: "Pauses" },
  { key: "tempo", label: "Tempo" },
  { key: "pitch", label: "Pitch" },
  { key: "clean", label: "Clean" },
  { key: "integrity", label: "Integrity" },
];

const DEFAULT_MAX_TAKES = 5;
const BUSY_JOB_STATES = new Set(["queued", "running"]);

function formatMetricDetail(key, metrics) {
  if (!metrics || typeof metrics !== "object") return "";
  switch (key) {
    case "cer":
      return metrics.cer != null ? `${(Number(metrics.cer) * 100).toFixed(1)}%` : "";
    case "pauses":
      return metrics.pause_actual != null && metrics.pause_expected != null
        ? `${metrics.pause_actual}/${metrics.pause_expected}`
        : "";
    case "tempo":
      return metrics.tempo_s_per_syllable != null
        ? `${Number(metrics.tempo_s_per_syllable).toFixed(2)} s/tiếng`
        : "";
    case "pitch":
      return metrics.f0_median_hz != null ? `${Math.round(Number(metrics.f0_median_hz))} Hz` : "";
    case "clean":
      if (metrics.lufs != null) return `${Number(metrics.lufs).toFixed(1)} LUFS`;
      if (metrics.peak_dbfs != null) return `${Number(metrics.peak_dbfs).toFixed(1)} dBFS`;
      return "";
    case "integrity":
      return metrics.duration_s != null ? `${Number(metrics.duration_s).toFixed(1)}s` : "";
    default:
      return "";
  }
}

/**
 * Format a Take's Score breakdown (6 criteria), total Score, and deduction notes.
 * @param {object|null|undefined} take
 */
export function formatScoreBreakdown(take) {
  const score = take && typeof take.score === "object" ? take.score : null;
  const unscored = Boolean((score && score.unscored) || (take && take.asr_status === "unscored"));
  const hardFail = Boolean(score && score.hard_fail);
  const notes = Array.isArray(score?.notes) ? score.notes.map((n) => String(n)) : [];
  const breakdown = score && typeof score.breakdown === "object" ? score.breakdown : {};
  const metrics = score && typeof score.metrics === "object" ? score.metrics : {};
  const hasNumericTotal = Boolean(score && !unscored && Number.isFinite(Number(score.total)));
  const total = hasNumericTotal ? Number(score.total) : null;

  const items = BREAKDOWN_METRICS.map(({ key, label }) => {
    const rawVal = !unscored && breakdown[key] != null ? Number(breakdown[key]) : null;
    const valid = rawVal !== null && Number.isFinite(rawVal);
    return {
      key,
      label,
      score: valid ? rawVal : null,
      percent: valid ? Math.round(Math.min(1, Math.max(0, rawVal)) * 100) : null,
      detail: unscored ? "" : formatMetricDetail(key, metrics),
    };
  });

  return {
    unscored,
    hardFail,
    total,
    totalText: unscored ? "Unscored" : total !== null ? total.toFixed(2) : "Chưa chấm",
    items,
    notes,
  };
}

/**
 * Determine status badge(s) for a Take (`Auto-pick`, `Best-effort`, `Override`, `Hard-fail`, `Unscored`).
 * @param {object|null|undefined} take
 * @param {object|null|undefined} job
 */
export function getTakeStatusBadge(take, job) {
  const takeIdx = take && take.index != null ? Number(take.index) : null;
  const jobSelected = job && job.selected_take != null ? Number(job.selected_take) : null;
  const isSelected = Boolean(
    take && (take.selected || (jobSelected !== null && takeIdx === jobSelected))
  );
  const isUnscored = Boolean(
    (take && take.score && take.score.unscored) || (take && take.asr_status === "unscored")
  );
  const isHardFail = Boolean(take && take.score && take.score.hard_fail);
  const mode = job && job.selected_mode ? String(job.selected_mode) : null;

  const isOverride = isSelected && mode === "override";
  const isBestEffort = isSelected && mode === "best_effort";
  const isAutoPick = isSelected && !isOverride && !isBestEffort;

  const badges = [];
  if (isOverride) {
    badges.push({ kind: "override", label: "Override" });
  } else if (isBestEffort) {
    badges.push({ kind: "best_effort", label: "Best-effort Take" });
  } else if (isAutoPick) {
    badges.push({ kind: "auto_pick", label: "Auto-pick" });
  }

  if (isUnscored) {
    badges.push({ kind: "unscored", label: "Unscored" });
  } else if (isHardFail) {
    badges.push({ kind: "hard_fail", label: "Hard-fail" });
  } else if (!isSelected) {
    if (take && take.score) {
      badges.push({ kind: "ok", label: "Đạt" });
    } else {
      badges.push({ kind: "pending", label: "Chờ chấm" });
    }
  }

  const primary = badges[0] || { kind: "pending", label: "Chờ chấm" };
  return {
    kind: primary.kind,
    label: primary.label,
    badges,
    isSelected,
    isAutoPick,
    isBestEffort,
    isOverride,
    isHardFail,
    isUnscored,
  };
}

/**
 * Validate whether `count` additional Takes can be appended without exceeding `takes_max`.
 * @param {object|null|undefined} job
 * @param {number} count
 * @param {number} [maxTakes]
 * @returns {boolean}
 */
export function canAppendTakes(job, count, maxTakes) {
  if (!job || typeof job !== "object") return false;
  if (BUSY_JOB_STATES.has(job.state)) return false;

  const limitRaw = maxTakes ?? job.takes_max ?? DEFAULT_MAX_TAKES;
  const limit = Number(limitRaw);
  const n = Number(count);
  if (!Number.isInteger(n) || n < 1 || !Number.isFinite(limit) || limit < 1) {
    return false;
  }

  const existing = Array.isArray(job.takes) ? job.takes.length : 0;
  return existing + n <= limit;
}

function resolveMixPresets(presets, job) {
  if (Array.isArray(presets)) {
    return { selected: job?.mix_preset || presets[0]?.name || "", list: presets };
  }
  const mix = presets && presets.mix ? presets.mix : presets;
  const list = Array.isArray(mix?.presets) ? mix.presets : [];
  const selected = job?.mix_preset || mix?.selected || list[0]?.name || "";
  return { selected, list };
}

function clearContainer(container) {
  if (typeof container.replaceChildren === "function") {
    container.replaceChildren();
  } else {
    container.innerHTML = "";
  }
}

function createEl(doc, tag, attrs = {}, text = "") {
  const el = doc.createElement(tag);
  for (const [key, val] of Object.entries(attrs)) {
    if (val === undefined || val === null || val === false) continue;
    if (key === "className") {
      el.className = val;
    } else if (key === "disabled") {
      el.disabled = Boolean(val);
    } else if (key === "controls") {
      el.controls = Boolean(val);
      el.setAttribute("controls", "");
    } else if (key === "type") {
      el.type = String(val);
      el.setAttribute("type", String(val));
    } else {
      el.setAttribute(key, String(val));
    }
  }
  if (text !== "") {
    el.textContent = text;
  }
  return el;
}

function buildToolbar(doc, { job, presets, busy, onRemix, onAppendTakes }) {
  const takes = Array.isArray(job?.takes) ? job.takes : [];
  const maxTakes = Number(job?.takes_max ?? presets?.takes?.max ?? DEFAULT_MAX_TAKES);
  const jobBusy = Boolean(busy || (job && BUSY_JOB_STATES.has(job.state)));
  const hasTakes = takes.length > 0;
  const { selected, list } = resolveMixPresets(presets, job);

  const toolbar = createEl(doc, "div", { className: "takes-toolbar", "data-role": "takes-toolbar" });

  // Preset mix + Remix (0đ TTS)
  const mixGroup = createEl(doc, "div", { className: "takes-mix-group" });
  const mixLabel = createEl(doc, "label", { className: "takes-label" }, "Preset mix");
  const mixSelect = createEl(doc, "select", {
    className: "takes-select",
    "data-role": "mix-preset",
    disabled: jobBusy || !hasTakes,
  });

  const options = list.length > 0 ? list : selected ? [{ name: selected, label: selected }] : [];
  for (const preset of options) {
    const opt = createEl(
      doc,
      "option",
      { value: preset.name, selected: preset.name === selected },
      preset.label || preset.name
    );
    mixSelect.appendChild(opt);
  }
  mixSelect.value = selected || options[0]?.name || "";

  const remixBtn = createEl(
    doc,
    "button",
    {
      type: "button",
      className: "btn btn-secondary",
      "data-role": "remix-btn",
      disabled: jobBusy || !hasTakes,
    },
    "Remix (0đ TTS)"
  );
  remixBtn.addEventListener("click", () => {
    if (remixBtn.disabled) return;
    if (typeof onRemix === "function") {
      onRemix(mixSelect.value);
    }
  });

  mixGroup.appendChild(mixLabel);
  mixGroup.appendChild(mixSelect);
  mixGroup.appendChild(remixBtn);
  toolbar.appendChild(mixGroup);

  // Append takes
  const appendGroup = createEl(doc, "div", { className: "takes-append-group" });
  const remaining = Math.max(0, maxTakes - takes.length);
  const countInput = createEl(doc, "input", {
    type: "number",
    min: "1",
    max: String(Math.max(1, remaining)),
    value: "1",
    className: "takes-count-input",
    "data-role": "append-count",
    disabled: jobBusy || remaining === 0,
  });
  countInput.value = "1";

  const canAddInitial = !jobBusy && hasTakes && canAppendTakes(job, 1, maxTakes);
  const appendBtn = createEl(
    doc,
    "button",
    {
      type: "button",
      className: "btn btn-primary",
      "data-role": "append-takes-btn",
      disabled: !canAddInitial,
    },
    `Render thêm Take (${takes.length}/${maxTakes})`
  );

  const syncAppendState = () => {
    const count = Number(countInput.value || 0);
    appendBtn.disabled = jobBusy || !hasTakes || !canAppendTakes(job, count, maxTakes);
  };
  countInput.addEventListener("input", syncAppendState);
  countInput.addEventListener("change", syncAppendState);

  appendBtn.addEventListener("click", () => {
    const count = Number(countInput.value || 1);
    if (appendBtn.disabled || !canAppendTakes(job, count, maxTakes)) return;
    if (typeof onAppendTakes === "function") {
      onAppendTakes(count);
    }
  });

  appendGroup.appendChild(countInput);
  appendGroup.appendChild(appendBtn);
  toolbar.appendChild(appendGroup);

  return toolbar;
}

function buildTakeCard(doc, { take, job, busy, onSelectTake, getMixPreset, waveformDeps }) {
  const jobBusy = Boolean(busy || (job && BUSY_JOB_STATES.has(job.state)));
  const badge = getTakeStatusBadge(take, job);
  const scoreInfo = formatScoreBreakdown(take);
  const takeNumber = Number(take.index ?? 0) + 1;

  const cardClasses = ["take-card"];
  if (badge.isSelected) cardClasses.push("is-selected");
  if (badge.isAutoPick) cardClasses.push("is-autopick");
  if (badge.isBestEffort) cardClasses.push("is-best-effort");
  if (badge.isHardFail) cardClasses.push("is-hard-fail");
  if (badge.isUnscored) cardClasses.push("is-unscored");

  const card = createEl(doc, "article", {
    className: cardClasses.join(" "),
    "data-role": "take-card",
    "data-take-index": String(take.index ?? 0),
  });

  // Header
  const header = createEl(doc, "header", { className: "take-card-header" });
  header.appendChild(createEl(doc, "h3", { className: "take-title" }, `Take ${takeNumber}`));

  const badgeWrap = createEl(doc, "div", { className: "take-badges" });
  for (const b of badge.badges) {
    badgeWrap.appendChild(
      createEl(
        doc,
        "span",
        { className: `badge badge-${b.kind.replace(/_/g, "-")}`, "data-badge": b.kind },
        b.label
      )
    );
  }
  header.appendChild(badgeWrap);
  header.appendChild(
    createEl(doc, "span", { className: "take-total-score", "data-role": "take-score-total" }, `Score: ${scoreInfo.totalText}`)
  );
  card.appendChild(header);

  // Waveform canvas & Audio player
  const canvas = createEl(doc, "canvas", {
    className: "take-waveform",
    "data-role": "waveform-canvas",
    width: "280",
    height: "56",
  });
  canvas.width = 280;
  canvas.height = 56;
  card.appendChild(canvas);

  const audio = createEl(doc, "audio", {
    className: "take-audio",
    controls: true,
    preload: "none",
    src: take.audio_url || "",
  });

  let cachedPeaks = null;
  if (take.audio_url) {
    const drawWaveform = waveformDeps?.loadAndDrawWaveform || loadAndDrawWaveform;
    Promise.resolve(
      drawWaveform({
        audioUrl: take.audio_url,
        canvas,
        ...(waveformDeps || {}),
      })
    )
      .then((res) => {
        if (res && Array.isArray(res.peaks)) {
          cachedPeaks = res.peaks;
        }
      })
      .catch(() => {
        drawWaveformCanvas(canvas, []);
      });
  } else {
    drawWaveformCanvas(canvas, []);
  }

  audio.addEventListener("timeupdate", () => {
    if (!cachedPeaks || !audio.duration) return;
    drawWaveformCanvas(canvas, cachedPeaks, {
      ...(waveformDeps?.style || {}),
      playedRatio: audio.currentTime / audio.duration,
    });
  });

  card.appendChild(audio);

  // 6-metric Score breakdown
  const breakdownList = createEl(doc, "div", {
    className: "score-breakdown",
    "data-role": "score-breakdown",
  });
  for (const item of scoreInfo.items) {
    const row = createEl(doc, "div", { className: "score-row", "data-metric": item.key });
    row.appendChild(createEl(doc, "span", { className: "score-label" }, item.label));
    const valueText =
      item.score !== null
        ? `${item.score.toFixed(2)}${item.detail ? ` (${item.detail})` : ""}`
        : "—";
    row.appendChild(createEl(doc, "span", { className: "score-value" }, valueText));
    breakdownList.appendChild(row);
  }
  card.appendChild(breakdownList);

  // Deduction notes
  if (scoreInfo.notes.length > 0) {
    const notesList = createEl(doc, "ul", { className: "score-notes", "data-role": "score-notes" });
    for (const note of scoreInfo.notes) {
      notesList.appendChild(createEl(doc, "li", { className: "score-note" }, note));
    }
    card.appendChild(notesList);
  }

  // Override button
  const footer = createEl(doc, "footer", { className: "take-card-footer" });
  const selectBtn = createEl(
    doc,
    "button",
    {
      type: "button",
      className: badge.isSelected ? "btn btn-selected" : "btn btn-secondary",
      "data-role": "select-take-btn",
      disabled: jobBusy || badge.isOverride,
    },
    badge.isOverride ? "Đang chọn (Override)" : "Chọn Take này"
  );
  selectBtn.addEventListener("click", () => {
    if (selectBtn.disabled) return;
    if (typeof onSelectTake === "function") {
      const mixPreset = typeof getMixPreset === "function" ? getMixPreset() : undefined;
      onSelectTake(take.index, mixPreset);
    }
  });
  footer.appendChild(selectBtn);
  card.appendChild(footer);

  return card;
}

/**
 * Render the center Take comparison panel (Preset mix remix, Append Take, Take grid).
 * @param {HTMLElement|object} container
 * @param {{
 *   job: object|null,
 *   presets?: object|Array,
 *   busy?: boolean,
 *   onSelectTake?: (takeIndex: number) => void,
 *   onRemix?: (mixPreset: string) => void,
 *   onAppendTakes?: (count: number) => void,
 *   waveformDeps?: object,
 * }} options
 */
export function renderTakesPanel(
  container,
  { job, presets = [], busy = false, onSelectTake, onRemix, onAppendTakes, waveformDeps } = {}
) {
  if (!container) return;
  const doc = container.ownerDocument || globalThis.document;
  clearContainer(container);

  const toolbar = buildToolbar(doc, { job, presets, busy, onRemix, onAppendTakes });
  container.appendChild(toolbar);
  const getMixPreset = () => {
    const sel =
      typeof toolbar.querySelector === "function"
        ? toolbar.querySelector('[data-role="mix-preset"]')
        : null;
    return sel ? sel.value : job?.mix_preset || undefined;
  };

  if (job && job.selected_reason) {
    const bannerClass =
      job.selected_mode === "best_effort"
        ? "selection-banner is-best-effort"
        : "selection-banner";
    container.appendChild(
      createEl(doc, "div", { className: bannerClass, "data-role": "selection-reason" }, job.selected_reason)
    );
  }

  const grid = createEl(doc, "div", { className: "takes-grid", "data-role": "takes-grid" });
  const takes = Array.isArray(job?.takes) ? job.takes : [];
  if (takes.length === 0) {
    grid.appendChild(createEl(doc, "p", { className: "takes-empty" }, "Chưa có Take nào."));
  } else {
    for (const take of takes) {
      grid.appendChild(
        buildTakeCard(doc, { take, job, busy, onSelectTake, getMixPreset, waveformDeps })
      );
    }
  }
  container.appendChild(grid);
}
