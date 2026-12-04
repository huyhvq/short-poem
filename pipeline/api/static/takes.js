import {
  cacheBustedUrl,
  isManualScoreStale,
  manualAudioDownloadName,
  needsScoreRetry,
} from "./core.js";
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

// Re-rendering the panel must not re-fetch and re-decode every Take WAV.
const waveformPeakCache = new Map();

function loadCachedWaveform({ audioUrl, canvas, durationHint = 0, binCount = 120, deps = {}, style = {}, loader }) {
  const key = `${audioUrl}::${Number(durationHint) || 0}::${Number(binCount) || 120}`;
  let promise = waveformPeakCache.get(key);
  if (!promise) {
    const loadFn = typeof loader === "function" ? loader : loadAndDrawWaveform;
    promise = loadFn({
      audioUrl,
      canvas,
      ...deps,
      binCount,
      style,
    });
    waveformPeakCache.set(key, promise);
    promise.catch(() => waveformPeakCache.delete(key));
  }
  return promise.then((res) => {
    if (res && Array.isArray(res.peaks) && canvas) {
      drawWaveformCanvas(canvas, res.peaks, style);
    }
    return res;
  });
}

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

  if (take && take.manual_edit) {
    badges.push({ kind: "manual", label: "Đã sửa tay" });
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

function formatMmSs(seconds) {
  const num = Number(seconds);
  if (!Number.isFinite(num) || num < 0) return "00:00";
  const whole = Math.floor(num);
  const mins = Math.floor(whole / 60);
  const secs = whole % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

function resolveMusicSelection(musicTracks, job) {
  const list = Array.isArray(musicTracks) ? musicTracks : [];
  const selected = job?.music || list.find((t) => t.is_default)?.path || list[0]?.path || "";
  const seen = new Set(list.map((t) => t.path));
  const options = [...list];
  if (selected && !seen.has(selected)) {
    const label = String(selected).split("/").pop() || selected;
    options.push({ path: selected, name: label, is_default: false });
  }
  return { selected, options };
}

function getTakeWaveStyle(doc, waveformDeps) {
  const isDark = doc?.documentElement?.getAttribute?.("data-theme") === "dark";
  return {
    background: "transparent",
    color: isDark ? "#52525B" : "#C4C0B5",
    playedColor: isDark ? "#F59E0B" : "#D97706",
    ...(waveformDeps?.style || {}),
  };
}

function buildToolbar(doc, { job, presets, musicTracks, busy, onRemix, onAppendTakes, onRetryScore }) {
  const takes = Array.isArray(job?.takes) ? job.takes : [];
  const maxTakes = Number(job?.takes_max ?? presets?.takes?.max ?? DEFAULT_MAX_TAKES);
  const jobBusy = Boolean(busy || (job && BUSY_JOB_STATES.has(job.state)));
  const hasTakes = takes.length > 0;
  const { selected, list } = resolveMixPresets(presets, job);
  const musicInfo = resolveMusicSelection(musicTracks, job);

  const toolbar = createEl(doc, "div", { className: "takes-toolbar", "data-role": "takes-toolbar" });

  // Popover "Tinh chỉnh Mix / Remix ▾" (gọn gàng, tránh lặp lại rối mắt với cột trái)
  const remixPopover = createEl(doc, "details", {
    className: "remix-popover",
    "data-role": "remix-popover",
  });
  const remixSummary = createEl(
    doc,
    "summary",
    { className: "btn btn-secondary btn-sm" },
    "Tinh chỉnh Mix / Remix ▾"
  );
  const remixPanel = createEl(doc, "div", { className: "remix-popover-panel" });

  const mixGroup = createEl(doc, "div", { className: "takes-mix-group" });
  const mixField = createEl(doc, "div", { className: "takes-mix-field" });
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

  const findPresetMeta = (name) => options.find((item) => item.name === name) || null;
  const isDryPreset = (meta) => Boolean(meta && meta.music_db === null);
  const finiteNumberOrNull = (val) => {
    if (val === null || val === undefined || val === "") return null;
    const num = Number(val);
    return Number.isFinite(num) ? num : null;
  };
  const defaultPadFor = (meta, key) => {
    const metaVal = finiteNumberOrNull(meta?.[key]);
    if (metaVal !== null) return metaVal;
    if (isDryPreset(meta)) return 0;
    return key === "intro_delay_sec" ? 2 : 4;
  };
  const initialMeta = findPresetMeta(mixSelect.value);
  const initialDry = isDryPreset(initialMeta);
  const samePresetAsJob = !job?.mix_preset || job.mix_preset === mixSelect.value;
  const jobIntro = samePresetAsJob ? finiteNumberOrNull(job?.intro_delay_sec) : null;
  const jobOutro = samePresetAsJob ? finiteNumberOrNull(job?.outro_tail_sec) : null;
  const initialIntro =
    jobIntro !== null ? jobIntro : defaultPadFor(initialMeta, "intro_delay_sec");
  const initialOutro =
    jobOutro !== null ? jobOutro : defaultPadFor(initialMeta, "outro_tail_sec");

  const introDelayLabel = createEl(doc, "label", { className: "takes-label" }, "Intro nhạc");
  const introDelayInput = createEl(doc, "input", {
    type: "number",
    className: "takes-padding-input",
    "data-role": "mix-intro-delay",
    min: "0",
    max: "60",
    step: "0.5",
    value: String(initialIntro),
    title: "BGM Intro solo trước khi vào giọng (giây)",
    "aria-label": "BGM Intro solo (giây)",
    disabled: jobBusy || !hasTakes || initialDry,
  });
  introDelayInput.value = String(initialIntro);

  const outroTailLabel = createEl(doc, "label", { className: "takes-label" }, "Outro nhạc");
  const outroTailInput = createEl(doc, "input", {
    type: "number",
    className: "takes-padding-input",
    "data-role": "mix-outro-tail",
    min: "0",
    max: "60",
    step: "0.5",
    value: String(initialOutro),
    title: "BGM Outro solo sau khi đọc xong (giây)",
    "aria-label": "BGM Outro solo (giây)",
    disabled: jobBusy || !hasTakes || initialDry,
  });
  outroTailInput.value = String(initialOutro);

  let paddingEdited = false;
  const markEdited = () => {
    paddingEdited = true;
  };
  introDelayInput.addEventListener("input", markEdited);
  outroTailInput.addEventListener("input", markEdited);

  mixSelect.addEventListener("change", () => {
    const nextMeta = findPresetMeta(mixSelect.value);
    const nextDry = isDryPreset(nextMeta);
    if (!paddingEdited || nextDry) {
      introDelayInput.value = String(defaultPadFor(nextMeta, "intro_delay_sec"));
      outroTailInput.value = String(defaultPadFor(nextMeta, "outro_tail_sec"));
    }
    if (nextDry) {
      paddingEdited = false;
    }
    introDelayInput.disabled = jobBusy || !hasTakes || nextDry;
    outroTailInput.disabled = jobBusy || !hasTakes || nextDry;
  });

  const readPadding = () => {
    const meta = findPresetMeta(mixSelect.value);
    if (isDryPreset(meta)) {
      return undefined;
    }
    const introVal = finiteNumberOrNull(introDelayInput.value);
    const outroVal = finiteNumberOrNull(outroTailInput.value);
    return {
      intro_delay_sec: introVal !== null ? Math.min(60, Math.max(0, introVal)) : 2,
      outro_tail_sec: outroVal !== null ? Math.min(60, Math.max(0, outroVal)) : 4,
    };
  };

  let musicSelect = null;
  if (musicInfo.options.length > 0) {
    musicSelect = createEl(doc, "select", {
      className: "takes-select",
      "data-role": "music-select",
      disabled: jobBusy || !hasTakes,
    });
    for (const track of musicInfo.options) {
      const opt = createEl(
        doc,
        "option",
        { value: track.path, selected: track.path === musicInfo.selected },
        track.is_default ? `${track.name} (mặc định)` : track.name
      );
      musicSelect.appendChild(opt);
    }
    musicSelect.value = musicInfo.selected || musicInfo.options[0]?.path || "";
  }

  const remixBtn = createEl(
    doc,
    "button",
    {
      type: "button",
      className: "btn btn-secondary btn-sm",
      "data-role": "remix-btn",
      disabled: jobBusy || !hasTakes,
    },
    "Remix (0đ TTS)"
  );
  remixBtn.addEventListener("click", () => {
    if (remixBtn.disabled) return;
    if (typeof onRemix === "function") {
      onRemix(mixSelect.value, musicSelect ? musicSelect.value : null, readPadding());
    }
  });

  mixField.appendChild(mixLabel);
  mixField.appendChild(mixSelect);
  mixGroup.appendChild(mixField);

  if (musicSelect) {
    const musicField = createEl(doc, "div", { className: "takes-mix-field" });
    musicField.appendChild(createEl(doc, "label", { className: "takes-label" }, "Nhạc nền"));
    musicField.appendChild(musicSelect);
    mixGroup.appendChild(musicField);
  }

  const introPadField = createEl(doc, "div", { className: "takes-mix-field" });
  introPadField.appendChild(introDelayLabel);
  introPadField.appendChild(introDelayInput);
  mixGroup.appendChild(introPadField);

  const outroPadField = createEl(doc, "div", { className: "takes-mix-field" });
  outroPadField.appendChild(outroTailLabel);
  outroPadField.appendChild(outroTailInput);
  mixGroup.appendChild(outroPadField);

  const mixActions = createEl(doc, "div", { className: "takes-mix-actions" });
  mixActions.appendChild(remixBtn);
  mixGroup.appendChild(mixActions);

  remixPanel.appendChild(mixGroup);
  remixPopover.appendChild(remixSummary);
  remixPopover.appendChild(remixPanel);
  toolbar.appendChild(remixPopover);

  const toolbarRight = createEl(doc, "div", { className: "takes-toolbar-right" });

  // Chấm lại Score (tái sử dụng transcript sẵn có hoặc ép gọi lại ASR)
  if (typeof onRetryScore === "function" || needsScoreRetry(job)) {
    const scoreGroup = createEl(doc, "div", { className: "takes-score-group" });
    const forceLabel = createEl(doc, "label", { className: "checkbox-label takes-force-asr" });
    const forceCheckbox = createEl(doc, "input", {
      type: "checkbox",
      "data-role": "force-asr-checkbox",
      disabled: jobBusy || !hasTakes,
    });
    forceLabel.appendChild(forceCheckbox);
    forceLabel.appendChild(createEl(doc, "span", {}, "Ép gọi lại ASR"));

    const scoreBtn = createEl(
      doc,
      "button",
      {
        type: "button",
        className: needsScoreRetry(job) ? "btn btn-mono btn-sm" : "btn btn-secondary btn-sm",
        "data-role": "retry-score-btn",
        disabled: jobBusy || !hasTakes,
      },
      "Chấm lại Score"
    );
    scoreBtn.addEventListener("click", () => {
      if (scoreBtn.disabled) return;
      if (typeof onRetryScore === "function") {
        onRetryScore(Boolean(forceCheckbox.checked));
      }
    });
    scoreGroup.appendChild(scoreBtn);
    scoreGroup.appendChild(forceLabel);
    toolbarRight.appendChild(scoreGroup);
  }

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
    "aria-label": "Số Take cần render thêm",
    disabled: jobBusy || remaining === 0,
  });
  countInput.value = "1";

  const canAddInitial = !jobBusy && hasTakes && canAppendTakes(job, 1, maxTakes);
  const appendBtn = createEl(
    doc,
    "button",
    {
      type: "button",
      className: "btn btn-mono btn-sm",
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
  toolbarRight.appendChild(appendGroup);
  toolbar.appendChild(toolbarRight);

  return {
    toolbar,
    getMixPreset: () => mixSelect.value || job?.mix_preset || undefined,
    getMusicPath: () => (musicSelect ? musicSelect.value : null),
    getPadding: readPadding,
  };
}

function buildTakeCard(doc, { take, job, busy, onSelectTake, onReplaceTakeAudio, getMixPreset, getMusicPath, getPadding, waveformDeps }) {
  const jobBusy = Boolean(busy || (job && BUSY_JOB_STATES.has(job.state)));
  const badge = getTakeStatusBadge(take, job);
  const scoreInfo = formatScoreBreakdown(take);
  const takeNumber = Number(take.index ?? 0) + 1;
  const playableUrl = cacheBustedUrl(take.audio_url, job?.updated_at);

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
  const headerLeft = createEl(doc, "div", { className: "take-header-left" });
  headerLeft.appendChild(createEl(doc, "h3", { className: "take-title" }, `Take ${takeNumber}`));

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
  headerLeft.appendChild(badgeWrap);
  header.appendChild(headerLeft);
  header.appendChild(
    createEl(doc, "span", { className: "take-total-score", "data-role": "take-score-total" }, `Score: ${scoreInfo.totalText}`)
  );
  card.appendChild(header);

  // Waveform canvas & Custom Mini-Transport + hidden native Audio element
  const transportRow = createEl(doc, "div", { className: "take-transport-row" });
  const playBtn = createEl(doc, "button", {
    type: "button",
    className: "take-play-btn",
    "data-role": "take-play-btn",
    "aria-label": `Phát Take ${takeNumber}`,
    "aria-pressed": "false",
    disabled: !playableUrl,
  });
  playBtn.appendChild(createEl(doc, "span", { className: "play-glyph", "aria-hidden": "true" }));

  const waveShell = createEl(doc, "div", { className: "waveform-shell" });
  const canvas = createEl(doc, "canvas", {
    className: "take-waveform",
    "data-role": "waveform-canvas",
    width: "280",
    height: "44",
    tabindex: playableUrl ? "0" : "-1",
    role: "slider",
    "aria-disabled": playableUrl ? undefined : "true",
    "aria-label": `Tua Take ${takeNumber}`,
    "aria-valuemin": "0",
    "aria-valuemax": "100",
    "aria-valuenow": "0",
    "aria-valuetext": "00:00 / 00:00",
  });
  canvas.width = 280;
  canvas.height = 44;
  waveShell.appendChild(canvas);

  const initialDur = Number.isFinite(Number(take.duration_s)) ? formatMmSs(take.duration_s) : "00:00";
  const timecodeEl = createEl(
    doc,
    "span",
    { className: "take-timecode mono-num", "data-role": "take-timecode" },
    `00:00 / ${initialDur}`
  );

  transportRow.appendChild(playBtn);
  transportRow.appendChild(waveShell);
  transportRow.appendChild(timecodeEl);
  card.appendChild(transportRow);

  // The native element is driven by the custom transport; keep it out of the tab order.
  const audio = createEl(doc, "audio", {
    className: "take-audio",
    preload: "metadata",
    tabindex: "-1",
    "aria-hidden": "true",
    src: playableUrl || "",
  });

  const waveStyle = getTakeWaveStyle(doc, waveformDeps);

  const takeDuration = () => {
    if (Number.isFinite(audio.duration) && audio.duration > 0) return audio.duration;
    const fallback = Number(take.duration_s);
    return Number.isFinite(fallback) && fallback > 0 ? fallback : 0;
  };

  let cachedPeaks = null;
  if (playableUrl) {
    loadCachedWaveform({
      audioUrl: playableUrl,
      canvas,
      durationHint: take.duration_s,
      binCount: waveformDeps?.binCount,
      deps: waveformDeps,
      style: waveStyle,
      loader: waveformDeps?.loadAndDrawWaveform,
    })
      .then((res) => {
        if (res && Array.isArray(res.peaks)) {
          cachedPeaks = res.peaks;
        }
        if (res && Number.isFinite(res.duration) && res.duration > 0) {
          timecodeEl.textContent = `${formatMmSs(audio.currentTime || 0)} / ${formatMmSs(res.duration)}`;
        }
      })
      .catch(() => {
        drawWaveformCanvas(canvas, [], waveStyle);
      });
  } else {
    drawWaveformCanvas(canvas, [], waveStyle);
  }

  const syncTimecode = () => {
    const dur = takeDuration();
    const current = Number(audio.currentTime) || 0;
    timecodeEl.textContent = `${formatMmSs(current)} / ${formatMmSs(dur)}`;
    const ratio = dur > 0 ? Math.min(1, Math.max(0, current / dur)) : 0;
    canvas.setAttribute("aria-valuenow", String(Math.round(ratio * 100)));
    canvas.setAttribute("aria-valuetext", `${formatMmSs(current)} / ${formatMmSs(dur)}`);
  };

  const seekToRatio = (ratio) => {
    const dur = takeDuration();
    if (!dur) return;
    audio.currentTime = ratio * dur;
    syncTimecode();
    if (cachedPeaks) {
      drawWaveformCanvas(canvas, cachedPeaks, {
        ...waveStyle,
        playedRatio: ratio,
      });
    }
  };

  const syncPlayButton = () => {
    const playing = audio.paused === false;
    playBtn.classList.toggle("is-playing", playing);
    playBtn.setAttribute("aria-pressed", playing ? "true" : "false");
    playBtn.setAttribute("aria-label", `${playing ? "Tạm dừng" : "Phát"} Take ${takeNumber}`);
  };

  playBtn.addEventListener("click", () => {
    if (!take.audio_url) return;
    if (audio.paused !== false) {
      const res = typeof audio.play === "function" ? audio.play() : null;
      if (res && typeof res.catch === "function") res.catch(() => {});
    } else if (typeof audio.pause === "function") {
      audio.pause();
    }
  });

  audio.addEventListener("play", syncPlayButton);
  audio.addEventListener("pause", syncPlayButton);
  audio.addEventListener("ended", () => {
    syncPlayButton();
    syncTimecode();
  });
  audio.addEventListener("loadedmetadata", syncTimecode);

  audio.addEventListener("timeupdate", () => {
    syncTimecode();
    if (!cachedPeaks || !audio.duration) return;
    drawWaveformCanvas(canvas, cachedPeaks, {
      ...waveStyle,
      playedRatio: audio.currentTime / audio.duration,
    });
  });

  canvas.addEventListener("click", (ev) => {
    const dur = takeDuration();
    if (!dur || typeof canvas.getBoundingClientRect !== "function") return;
    const rect = canvas.getBoundingClientRect();
    if (!rect || rect.width <= 0) return;
    seekToRatio(Math.min(1, Math.max(0, (ev.clientX - rect.left) / rect.width)));
  });

  canvas.addEventListener("keydown", (ev) => {
    if (!take.audio_url) return;
    const dur = takeDuration();
    if (!dur) return;
    const current = Number(audio.currentTime) || 0;
    let nextRatio = null;
    if (ev.key === "ArrowLeft") {
      nextRatio = Math.max(0, current - 5) / dur;
    } else if (ev.key === "ArrowRight") {
      nextRatio = Math.min(dur, current + 5) / dur;
    } else if (ev.key === "Home") {
      nextRatio = 0;
    } else if (ev.key === "End") {
      nextRatio = 1;
    } else if (ev.key === " " || ev.key === "Enter") {
      ev.preventDefault();
      if (audio.paused !== false) {
        const res = typeof audio.play === "function" ? audio.play() : null;
        if (res && typeof res.catch === "function") res.catch(() => {});
      } else if (typeof audio.pause === "function") {
        audio.pause();
      }
      return;
    }
    if (nextRatio === null) return;
    ev.preventDefault();
    seekToRatio(Math.min(1, Math.max(0, nextRatio)));
  });

  card.appendChild(audio);

  // Take bị thay audio tay: Score cũ không còn đại diện cho file đang phát.
  if (isManualScoreStale(take)) {
    card.appendChild(
      createEl(
        doc,
        "p",
        { className: "take-stale-note", "data-role": "take-stale-note" },
        "Score cũ — audio đã sửa tay"
      )
    );
  }

  // Collapsible 6-metric Score breakdown + Deduction notes (mặc định thu gọn)
  const scoreDetails = createEl(doc, "details", {
    className: "take-score-details",
    "data-role": "take-score-details",
  });
  const summaryParts = [];
  const cerItem = scoreInfo.items.find((i) => i.key === "cer");
  const pauseItem = scoreInfo.items.find((i) => i.key === "pauses");
  const pitchItem = scoreInfo.items.find((i) => i.key === "pitch");
  if (cerItem?.detail) summaryParts.push(`CER ${cerItem.detail}`);
  if (pauseItem?.detail) summaryParts.push(`Pause ${pauseItem.detail}`);
  if (pitchItem?.detail) summaryParts.push(pitchItem.detail);
  if (scoreInfo.notes.length > 0) {
    summaryParts.push(`${scoreInfo.notes.length} ghi chú`);
  }
  const summaryText =
    summaryParts.length > 0
      ? summaryParts.join(" · ")
      : scoreInfo.unscored
        ? "Chưa có dữ liệu ASR"
        : "6 tiêu chí kỹ thuật";

  const scoreSummary = createEl(doc, "summary", { className: "take-score-summary" });
  scoreSummary.appendChild(createEl(doc, "span", { className: "take-score-summary-meta" }, summaryText));
  scoreSummary.appendChild(createEl(doc, "span", { className: "take-score-summary-cta" }, "Xem chi tiết chấm điểm ▾"));
  scoreDetails.appendChild(scoreSummary);

  const scoreDetailsBody = createEl(doc, "div", { className: "take-score-details-body" });

  // 6-metric Score breakdown
  const breakdownList = createEl(doc, "div", {
    className: "score-breakdown",
    "data-role": "score-breakdown",
  });
  for (const item of scoreInfo.items) {
    const row = createEl(doc, "div", { className: "score-row", "data-metric": item.key });
    const rowHead = createEl(doc, "div", { className: "score-row-head" });
    rowHead.appendChild(createEl(doc, "span", { className: "score-label" }, item.label));
    const valueText =
      item.score !== null
        ? `${item.score.toFixed(2)}${item.detail ? ` (${item.detail})` : ""}`
        : "—";
    rowHead.appendChild(createEl(doc, "span", { className: "score-value" }, valueText));
    row.appendChild(rowHead);

    const meter = createEl(doc, "div", { className: "score-meter" });
    const pct = item.percent !== null ? item.percent : 0;
    const tierClass =
      item.percent === null
        ? "is-empty"
        : pct >= 80
          ? "is-high"
          : pct >= 55
            ? "is-mid"
            : "is-low";
    const fill = createEl(doc, "div", { className: `score-meter-fill ${tierClass}` });
    if (fill.style) fill.style.width = `${pct}%`;
    meter.appendChild(fill);
    row.appendChild(meter);

    breakdownList.appendChild(row);
  }
  scoreDetailsBody.appendChild(breakdownList);

  // Deduction notes
  if (scoreInfo.notes.length > 0) {
    const notesList = createEl(doc, "ul", { className: "score-notes", "data-role": "score-notes" });
    for (const note of scoreInfo.notes) {
      notesList.appendChild(createEl(doc, "li", { className: "score-note" }, note));
    }
    scoreDetailsBody.appendChild(notesList);
  }

  scoreDetails.appendChild(scoreDetailsBody);
  card.appendChild(scoreDetails);

  // Override button + Menu "⋯" cho tải/thay audio gốc
  const footer = createEl(doc, "footer", { className: "take-card-footer" });
  const selectBtn = createEl(
    doc,
    "button",
    {
      type: "button",
      className: badge.isSelected ? "btn btn-selected btn-sm" : "btn btn-secondary btn-sm",
      "data-role": "select-take-btn",
      disabled: jobBusy || badge.isOverride,
    },
    badge.isOverride ? "Đang chọn (Override)" : "Chọn Take này"
  );
  selectBtn.addEventListener("click", () => {
    if (selectBtn.disabled) return;
    if (typeof onSelectTake === "function") {
      const mixPreset = typeof getMixPreset === "function" ? getMixPreset() : undefined;
      const musicPath = typeof getMusicPath === "function" ? getMusicPath() : undefined;
      const padding = typeof getPadding === "function" ? getPadding() : undefined;
      onSelectTake(take.index, mixPreset, musicPath, padding);
    }
  });
  footer.appendChild(selectBtn);

  const moreMenu = createEl(doc, "details", {
    className: "take-more-menu",
    "data-role": "take-more-menu",
  });
  moreMenu.appendChild(
    createEl(
      doc,
      "summary",
      { className: "btn btn-ghost btn-sm", "aria-label": `Tuỳ chọn khác Take ${takeNumber}` },
      "⋯"
    )
  );
  const manualGroup = createEl(doc, "div", { className: "take-more-popover" });
  if (take.audio_url) {
    manualGroup.appendChild(
      createEl(
        doc,
        "a",
        {
          className: "dropdown-item",
          "data-role": "download-take-audio",
          href: playableUrl,
          download: manualAudioDownloadName(job?.job_id, {
            kind: "take",
            takeIndex: take.index,
          }),
        },
        "Tải audio gốc"
      )
    );
  }
  const replaceBtn = createEl(
    doc,
    "button",
    {
      type: "button",
      className: "dropdown-item",
      "data-role": "replace-take-audio",
      disabled: jobBusy || !take.audio_url,
    },
    "Thay audio"
  );
  const replaceInput = createEl(doc, "input", {
    type: "file",
    className: "visually-hidden",
    "data-role": "replace-take-input",
    accept: ".wav,.mp3,audio/wav,audio/mpeg",
    tabindex: "-1",
    "aria-hidden": "true",
  });
  replaceBtn.addEventListener("click", () => {
    if (replaceBtn.disabled) return;
    if (typeof replaceInput.click === "function") replaceInput.click();
  });
  replaceInput.addEventListener("change", () => {
    const file = replaceInput.files && replaceInput.files[0];
    replaceInput.value = "";
    if (file && typeof onReplaceTakeAudio === "function") {
      onReplaceTakeAudio(take.index, file);
    }
  });
  manualGroup.appendChild(replaceBtn);
  manualGroup.appendChild(replaceInput);
  moreMenu.appendChild(manualGroup);
  footer.appendChild(moreMenu);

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
  { job, presets = [], musicTracks = [], busy = false, onSelectTake, onReplaceTakeAudio, onRemix, onAppendTakes, onRetryScore, waveformDeps } = {}
) {
  if (!container) return;
  const doc = container.ownerDocument || globalThis.document;
  clearContainer(container);

  // Before a Job exists the toolbar is a wall of disabled controls. Show one hint instead.
  if (!job || !job.job_id) {
    container.appendChild(
      createEl(
        doc,
        "p",
        { className: "takes-empty" },
        "Render hoặc chọn một Job trong “Render gần đây” để so sánh Take."
      )
    );
    return;
  }

  const { toolbar, getMixPreset, getMusicPath, getPadding } = buildToolbar(doc, {
    job,
    presets,
    musicTracks,
    busy,
    onRemix,
    onAppendTakes,
    onRetryScore,
  });
  container.appendChild(toolbar);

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
        buildTakeCard(doc, { take, job, busy, onSelectTake, onReplaceTakeAudio, getMixPreset, getMusicPath, getPadding, waveformDeps })
      );
    }
  }
  container.appendChild(grid);
}
