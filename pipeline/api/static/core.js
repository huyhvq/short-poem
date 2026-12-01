/**
 * Pure domain/UI state helpers for short-poem Console (no DOM dependencies).
 * Uses GLOSSARY.md domain terms verbatim.
 */

export const DEFAULT_STYLE =
  "slow, deep, solemn recitation, deliberate pacing, long pauses between lines";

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
 * Validate form and build RenderRequest payload.
 * Enforces ADR-0010: send intro=true only when checkbox is checked AND introText is non-empty.
 */
export function buildRenderPayload(form, { maxTakes = 5 } = {}) {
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

  if (introEnabled && !introTrimmed) {
    return {
      ok: false,
      error:
        'Bạn đang bật Dẫn thơ nhưng ô nội dung đang trống. Hãy bấm "Gợi ý Dẫn thơ", nhập lời dẫn, hoặc bỏ chọn Dẫn thơ rồi Render lại.',
    };
  }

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
    mix_preset: form?.mix_preset ? String(form.mix_preset) : null,
    takes: takesNum,
    intro: introEnabled && introTrimmed.length > 0,
    intro_text: introEnabled && introTrimmed.length > 0 ? introTrimmed : null,
  };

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
