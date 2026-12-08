/**
 * Pure domain/UI state helpers for short-poem Console (no DOM dependencies).
 * Uses GLOSSARY.md domain terms verbatim.
 */

export const DEFAULT_STYLE =
  "Lyrical Northern Hanoi female voice, deep warm tone, slow deliberate recitation, tender and solemn emotion, long pauses between lines, calm studio recording.";

export const MAX_PADDING_SEC = 60;

/**
 * Gắn `?v=updated_at` để trình duyệt tải lại audio vừa thay/remix thay vì cache cũ.
 */
export function cacheBustedUrl(url, updatedAt) {
  if (!url) return "";
  if (updatedAt === undefined || updatedAt === null || updatedAt === "") {
    return String(url);
  }
  const base = String(url);
  const separator = base.includes("?") ? "&" : "?";
  return `${base}${separator}v=${encodeURIComponent(String(updatedAt))}`;
}

/**
 * Tên file tải xuống cho audio gốc: `job-<id>-takeN.wav` hoặc `job-<id>-intro.wav`.
 */
export function manualAudioDownloadName(jobId, { kind = "take", takeIndex = 0 } = {}) {
  const job = String(jobId || "job");
  if (kind === "intro") return `${job}-intro.wav`;
  const index = Number(takeIndex);
  const takeNumber = (Number.isInteger(index) && index >= 0 ? index : 0) + 1;
  return `${job}-take${takeNumber}.wav`;
}

/** Take có Score cũ vì audio đã được thay tay. */
export function isManualScoreStale(take) {
  return Boolean(take && take.manual_edit) && take?.score_status === "stale";
}

/** Job rảnh và đã có ít nhất 1 Take thì cho phép tạo/Regenerate riêng Dẫn thơ. */
export function canRegenerateIntro(job, busy = false) {
  if (busy || !job) return false;
  if (job.state === "queued" || job.state === "running") return false;
  return Array.isArray(job.takes) && job.takes.length > 0;
}

/**
 * URL + tên file cho nút tải audio gốc (raw) của Dẫn thơ và Take đang chọn ở panel Final.
 */
export function resolveFinalRawDownloads(job) {
  const empty = {
    introUrl: null,
    introFilename: "",
    takeUrl: null,
    takeFilename: "",
    takeDisplayIndex: null,
  };
  if (!job || typeof job !== "object") return empty;

  const introUrl = job.urls?.intro ? String(job.urls.intro) : null;
  const introFilename = introUrl
    ? manualAudioDownloadName(job.job_id, { kind: "intro" })
    : "";

  const selected = job.selected_take;
  let takeUrl = null;
  let takeFilename = "";
  let takeDisplayIndex = null;
  if (selected !== null && selected !== undefined && Array.isArray(job.takes)) {
    const selectedNum = Number(selected);
    const take = job.takes.find((item) => Number(item?.index) === selectedNum);
    if (take?.audio_url) {
      takeUrl = String(take.audio_url);
      takeDisplayIndex = selectedNum + 1;
      takeFilename = manualAudioDownloadName(job.job_id, {
        kind: "take",
        takeIndex: selectedNum,
      });
    }
  }

  return {
    introUrl,
    introFilename,
    takeUrl,
    takeFilename,
    takeDisplayIndex,
  };
}

export function parseMixPaddingSec(rawValue, label = "Thời lượng nhạc") {
  if (rawValue === undefined || rawValue === null || String(rawValue).trim() === "") {
    return { ok: true, value: null };
  }
  const num = Number(rawValue);
  if (!Number.isFinite(num) || num < 0 || num > MAX_PADDING_SEC) {
    return {
      ok: false,
      error: `${label} phải là số từ 0 đến ${MAX_PADDING_SEC} giây.`,
    };
  }
  return { ok: true, value: num };
}

export const STAGE_META = Object.freeze([
  { key: "normalize", label: "Chuẩn hoá" },
  { key: "intro", label: "Dẫn thơ" },
  { key: "takes", label: "Sinh Take" },
  { key: "score", label: "Chấm Score" },
  { key: "mix", label: "Mix Final" },
]);

const PAUSE_KIND_LABELS = Object.freeze({
  ngat: "Ngắt",
  nghi_dong: "Nghỉ dòng",
  nghi_kho: "Nghỉ khổ",
});

const SELECTED_MODE_LABELS = Object.freeze({
  auto: "Auto-pick",
  override: "Override",
  best_effort: "Best-effort Take",
});

export function countPoemLines(poem) {
  if (!poem) return 0;
  return String(poem)
    .split(/\r?\n/)
    .filter((line) => line.trim().length > 0).length;
}

/**
 * Parse text lines `SOURCE = TARGET` (bỏ dòng trống và `#` comment) thành map Respell.
 */
export function parseRespellLines(text) {
  const entries = {};
  const lines = String(text || "").split(/\r?\n/);
  for (let i = 0; i < lines.length; i += 1) {
    const raw = lines[i].trim();
    if (!raw || raw.startsWith("#")) continue;
    const eqIdx = raw.indexOf("=");
    if (eqIdx === -1) {
      return {
        ok: false,
        entries: {},
        error: `Dòng ${i + 1} Respell thiếu dấu "=" (${raw}). Dùng dạng: từ_gốc = đọc_thành`,
      };
    }
    const source = raw.slice(0, eqIdx).trim().replace(/\s+/g, " ");
    const target = raw.slice(eqIdx + 1).trim().replace(/\s+/g, " ");
    if (!source || !target) {
      return {
        ok: false,
        entries: {},
        error: `Dòng ${i + 1} Respell không được rỗng từ gốc hoặc từ thay thế.`,
      };
    }
    for (const key of Object.keys(entries)) {
      if (key.toLowerCase() === source.toLowerCase()) {
        delete entries[key];
      }
    }
    entries[source] = target;
  }
  return { ok: true, entries, error: null };
}

export function formatRespellLines(entries) {
  if (!entries || typeof entries !== "object") return "";
  return Object.entries(entries)
    .filter(([k, v]) => String(k).trim() && String(v).trim())
    .map(([k, v]) => `${k} = ${v}`)
    .join("\n");
}

/**
 * Hợp nhất Respell Global + Theo bài (giống backend `merge_respell_maps`), kèm nguồn từng dòng.
 */
export function mergeRespellEntries(globalEntries, jobEntries, applyGlobal = true) {
  const byFold = new Map();
  if (applyGlobal && globalEntries && typeof globalEntries === "object") {
    for (const [src, tgt] of Object.entries(globalEntries)) {
      const source = String(src || "").trim();
      const target = String(tgt || "").trim();
      if (!source || !target) continue;
      byFold.set(source.toLowerCase(), {
        source,
        target,
        origin: "global",
      });
    }
  }
  if (jobEntries && typeof jobEntries === "object") {
    for (const [src, tgt] of Object.entries(jobEntries)) {
      const source = String(src || "").trim();
      const target = String(tgt || "").trim();
      if (!source || !target) continue;
      const fold = source.toLowerCase();
      const hadGlobal = byFold.has(fold);
      if (target.toLowerCase() === fold) {
        byFold.set(fold, {
          source,
          target,
          origin: hadGlobal ? "disabled" : "job",
        });
      } else {
        byFold.set(fold, {
          source,
          target,
          origin: hadGlobal ? "overridden" : "job",
        });
      }
    }
  }
  const merged = {};
  const items = [];
  for (const item of byFold.values()) {
    items.push(item);
    if (item.origin !== "disabled" && item.target.toLowerCase() !== item.source.toLowerCase()) {
      merged[item.source] = item.target;
    }
  }
  return { merged, items };
}

export function filterRecentJobs(jobs, { query = "", state = "" } = {}) {
  const list = Array.isArray(jobs) ? jobs : [];
  const q = String(query || "").trim().toLowerCase();
  const st = String(state || "").trim().toLowerCase();
  return list.filter((entry) => {
    if (!entry || typeof entry !== "object") return false;
    if (st && String(entry.state || "").toLowerCase() !== st) return false;
    if (!q) return true;
    const haystack = [
      entry.job_id,
      entry.title,
      entry.author,
    ]
      .filter(Boolean)
      .join(" ")
      .toLowerCase();
    return haystack.includes(q);
  });
}

export function needsScoreRetry(job) {
  if (!job || typeof job !== "object") return false;
  const takes = Array.isArray(job.takes) ? job.takes : [];
  if (takes.length === 0) return false;
  const scoreStatus = job.stages?.score?.status;
  if (scoreStatus === "failed" || scoreStatus === "pending") return true;
  return takes.some(
    (take) => take?.asr_status === "unscored" || take?.score?.unscored,
  );
}

/**
 * Validate form and build RenderRequest payload.
 * Enforces ADR-0010: send intro=true only when checkbox is checked AND introText is non-empty.
 */
export function buildRenderPayload(form, options = {}) {
  const { maxTakes = 5, chatSessionId = null } = options || {};
  const poem = typeof form?.poem === "string" ? form.poem : "";
  if (!poem.trim()) {
    return { ok: false, error: "Vui lòng nhập Bài thơ (4–8 Dòng)." };
  }

  const limit = Number.isInteger(Number(maxTakes)) && Number(maxTakes) >= 1 ? Number(maxTakes) : 5;
  const takesNum = Number(form?.takes ?? 3);
  if (!Number.isInteger(takesNum) || takesNum < 1 || takesNum > limit) {
    return { ok: false, error: `Số Take phải là số nguyên từ 1 đến ${limit}.` };
  }

  const introEnabled = Boolean(form?.introEnabled);
  const introTrimmed =
    typeof form?.introText === "string" ? form.introText.trim() : "";
  const introStyleTrimmed =
    typeof form?.introStyle === "string" ? form.introStyle.trim() : "";

  if (introEnabled && !introTrimmed) {
    return {
      ok: false,
      error:
        'Bạn đang bật Dẫn thơ nhưng ô nội dung đang trống. Hãy bấm "Gợi ý Dẫn thơ", nhập lời dẫn, hoặc bỏ chọn Dẫn thơ rồi Render lại.',
    };
  }

  const introPad = parseMixPaddingSec(form?.introDelaySec, "Intro nhạc (s)");
  if (!introPad.ok) {
    return { ok: false, error: introPad.error };
  }
  const outroPad = parseMixPaddingSec(form?.outroTailSec, "Outro nhạc (s)");
  if (!outroPad.ok) {
    return { ok: false, error: outroPad.error };
  }

  const hasRespell =
    form?.respell &&
    typeof form.respell === "object" &&
    Object.keys(form.respell).length > 0;
  const speechEdited = Boolean(form?.speechTextEdited);
  const editedText =
    typeof form?.speechText === "string" ? form.speechText.trim() : "";

  const payload = {
    poem,
    title: typeof form?.title === "string" ? form.title.trim() : "",
    author: typeof form?.author === "string" ? form.author.trim() : "",
    voice: form?.voice ? String(form.voice) : null,
    style:
      typeof form?.style === "string" && form.style.trim()
        ? form.style.trim()
        : null,
    rhythm: form?.rhythm ? String(form.rhythm) : null,
    rhythm_config: form?.rhythmConfig || null,
    respell: hasRespell ? { ...form.respell } : null,
    apply_global_respell: form?.applyGlobalRespell !== false,
    speech_text: speechEdited && editedText ? editedText : null,
    emphasis: Array.isArray(form?.emphasis) ? form.emphasis : null,
    mix_preset: form?.mix_preset ? String(form.mix_preset) : null,
    music: form?.music ? String(form.music) : null,
    intro_delay_sec: introPad.value,
    outro_tail_sec: outroPad.value,
    takes: takesNum,
    intro: introEnabled && introTrimmed.length > 0,
    intro_text: introEnabled && introTrimmed.length > 0 ? introTrimmed : null,
    intro_style:
      introEnabled && introTrimmed.length > 0 && introStyleTrimmed
        ? introStyleTrimmed
        : null,
    bypass_cache: Boolean(form?.bypassCache),
  };

  const rawSessionId =
    typeof chatSessionId === "string" && chatSessionId.trim()
      ? chatSessionId.trim()
      : typeof form?.chatSessionId === "string" && form.chatSessionId.trim()
        ? form.chatSessionId.trim()
        : "";
  if (rawSessionId) {
    payload.chat_session_id = rawSessionId;
  }

  return { ok: true, payload };
}

export function createInitialProgress(
  takesRequested = 3,
  introEnabled = false,
  jobId = null,
) {
  const stages = {};
  for (const { key } of STAGE_META) {
    stages[key] = {
      status: key === "intro" && !introEnabled ? "skipped" : "pending",
      done: 0,
      total: key === "takes" ? Math.max(1, Number(takesRequested) || 1) : 1,
      msg: "",
      error: null,
    };
  }
  return {
    job_id: jobId,
    state: "queued",
    cost_usd: 0,
    stages,
    percent: 0,
  };
}

function computeProgressPercent(stages, state) {
  if (state === "done") return 100;
  let units = 0;
  let completed = 0;
  for (const { key } of STAGE_META) {
    const stage = stages[key];
    if (!stage || stage.status === "skipped") continue;
    units += 1;
    if (stage.status === "done" || stage.status === "failed") {
      completed += 1;
    } else if (stage.status === "running") {
      if (key === "takes" && stage.total > 0) {
        completed += Math.min(0.95, Math.max(0.05, stage.done / stage.total));
      } else {
        completed += 0.25;
      }
    }
  }
  if (units === 0) return 0;
  return Math.round((completed / units) * 100);
}

export function isTerminalJobEvent(event) {
  if (!event || event.stage !== "job") return false;
  const terminal =
    event.status === "done" ||
    event.status === "partial" ||
    event.status === "failed";
  if (!terminal) return false;
  return event.done === undefined ? true : Number(event.done) >= 1;
}

export function applySseEvent(progress, event) {
  if (!event || typeof event !== "object") return progress;
  const nextStages = { ...progress.stages };

  if (event.stage && event.stage !== "job" && nextStages[event.stage]) {
    nextStages[event.stage] = {
      status: event.status || nextStages[event.stage].status,
      done: Number(event.done ?? nextStages[event.stage].done ?? 0),
      total: Math.max(1, Number(event.total ?? nextStages[event.stage].total ?? 1)),
      msg: event.msg || "",
      error: event.error || null,
    };
  }

  const nextState =
    event.state ||
    (event.stage === "job" && event.status ? event.status : progress.state);
  const nextCost =
    typeof event.cost_usd === "number" && Number.isFinite(event.cost_usd)
      ? event.cost_usd
      : progress.cost_usd;

  return {
    job_id: event.job_id || progress.job_id,
    state: nextState,
    cost_usd: nextCost,
    stages: nextStages,
    percent: computeProgressPercent(nextStages, nextState),
  };
}

export function progressFromJob(job) {
  if (!job || typeof job !== "object") {
    return createInitialProgress();
  }
  const takes = Array.isArray(job.takes) ? job.takes : [];
  const takesTotal = Math.max(1, Number(job.takes_requested || takes.length || 1));
  const introEnabled = Boolean(job.intro?.enabled);
  const base = createInitialProgress(takesTotal, introEnabled, job.job_id || null);

  const rawStages = job.stages || {};
  for (const { key } of STAGE_META) {
    const raw = rawStages[key];
    if (!raw) continue;
    const status = raw.status || "pending";
    if (key === "takes") {
      base.stages[key] = {
        status,
        done: takes.length,
        total: takesTotal,
        msg: raw.error || "",
        error: raw.error || null,
      };
    } else {
      const terminal = status === "done" || status === "failed" || status === "skipped";
      base.stages[key] = {
        status,
        done: terminal ? 1 : 0,
        total: 1,
        msg: raw.error || "",
        error: raw.error || null,
      };
    }
  }

  base.state = job.state || "queued";
  base.cost_usd = Number(job.cost?.total ?? job.cost_usd ?? 0);
  base.percent = computeProgressPercent(base.stages, base.state);
  return base;
}

export function classifyErrorMessage(message, stage = "") {
  const text = String(message || "").toLowerCase();
  const st = String(stage || "").toLowerCase();

  if (/429|quota|per day|quota_exceeded|retrydelay/.test(text)) {
    return "quota";
  }
  if (st === "intro") {
    return "intro";
  }
  if (
    st === "mix" ||
    /ffmpeg|ffprobe|music|nhạc/.test(text)
  ) {
    return "mix";
  }
  if (
    /402|403|404|400|500|502|503|504|gemini|provider|api key|timeout|denied/.test(
      text,
    ) ||
    ["tts", "takes", "asr", "text", "score"].includes(st)
  ) {
    return "provider";
  }
  return "general";
}

export function collectJobDiagnostics(job) {
  if (!job || typeof job !== "object") {
    return {
      errors: [],
      introFailed: false,
      scoreReasons: [],
      selectedModeLabel: "Chưa chọn",
      selectedReason: "",
    };
  }

  const errors = [];
  const seen = new Set();

  for (const item of job.errors || []) {
    const stage = item?.stage || "";
    const message = String(item?.message || item?.error || "").trim();
    if (!message) continue;
    const key = `${stage}::${message}`;
    if (seen.has(key)) continue;
    seen.add(key);
    errors.push({
      stage,
      category: classifyErrorMessage(message, stage),
      message,
      type: item?.type || "",
      takeIndex: item?.take_index ?? null,
    });
  }

  const stages = job.stages || {};
  for (const { key: stageName } of STAGE_META) {
    const stageObj = stages[stageName];
    if (stageObj?.status === "failed" && stageObj.error) {
      const msg = String(stageObj.error).trim();
      const dedupeKey = `${stageName}::${msg}`;
      if (!seen.has(dedupeKey)) {
        seen.add(dedupeKey);
        errors.push({
          stage: stageName,
          category: classifyErrorMessage(msg, stageName),
          message: msg,
          type: "",
          takeIndex: null,
        });
      }
    }
  }

  const introFailed =
    stages.intro?.status === "failed" ||
    errors.some((entry) => entry.stage === "intro");

  const takes = Array.isArray(job.takes) ? job.takes : [];
  const scoreReasons = takes.map((take) => {
    const index = Number(take.index ?? 0);
    const score = take.score || null;
    const unscored =
      take.asr_status === "unscored" || Boolean(score?.unscored);
    const hardFail = Boolean(score?.hard_fail);
    const selected = Boolean(take.selected) || job.selected_take === index;

    let statusLabel = "Chưa chấm";
    if (unscored) {
      statusLabel = "Unscored";
    } else if (hardFail && selected && job.selected_mode === "best_effort") {
      statusLabel = "Best-effort Take (Hard-fail)";
    } else if (hardFail) {
      statusLabel = "Hard-fail";
    } else if (selected) {
      statusLabel =
        job.selected_mode === "override" ? "Override" : "Auto-pick";
    } else if (score && typeof score.total === "number") {
      statusLabel = `Score ${score.total.toFixed(3)}`;
    }

    const notes = Array.isArray(score?.notes) ? [...score.notes] : [];
    if (unscored && notes.length === 0) {
      notes.push("ASR lỗi → Take Unscored (vẫn nghe và chọn được).");
    }

    return {
      takeIndex: index,
      displayIndex: index + 1,
      statusLabel,
      hardFail,
      unscored,
      selected,
      total: typeof score?.total === "number" ? score.total : null,
      notes,
      breakdown: score?.breakdown || null,
    };
  });

  const selectedModeLabel =
    SELECTED_MODE_LABELS[job.selected_mode] || "Chưa chọn";

  return {
    errors,
    introFailed,
    scoreReasons,
    selectedModeLabel,
    selectedReason: job.selected_reason || "",
  };
}

export function extractApiError(status, body) {
  if (!body || typeof body !== "object") {
    return { message: `Lỗi HTTP ${status}`, job: null };
  }
  const detail = body.detail;
  if (typeof detail === "string" && detail.trim()) {
    return { message: detail, job: null };
  }
  if (detail && typeof detail === "object") {
    const message =
      detail.message || detail.error || JSON.stringify(detail);
    return { message: String(message), job: detail.job || null };
  }
  if (typeof body.message === "string" && body.message.trim()) {
    return { message: body.message, job: null };
  }
  return { message: `Lỗi HTTP ${status}`, job: null };
}

export function formatUsd(value) {
  const num = Number(value || 0);
  if (!Number.isFinite(num) || num <= 0) return "$0.0000";
  if (num < 0.01) return `$${num.toFixed(4)}`;
  if (num < 1) return `$${num.toFixed(4)}`;
  return `$${num.toFixed(2)}`;
}

export function formatDuration(seconds) {
  const num = Number(seconds);
  if (!Number.isFinite(num) || num <= 0) return "0.0s";
  return `${num.toFixed(1)}s`;
}

export function formatPauseKind(kind) {
  return PAUSE_KIND_LABELS[kind] || String(kind || "");
}
