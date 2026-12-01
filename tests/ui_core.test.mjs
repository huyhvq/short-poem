import assert from "node:assert/strict";
import test from "node:test";

import {
  STAGE_META,
  applySseEvent,
  buildRenderPayload,
  classifyErrorMessage,
  collectJobDiagnostics,
  countPoemLines,
  createInitialProgress,
  extractApiError,
  formatPauseKind,
  formatUsd,
  isTerminalJobEvent,
  progressFromJob,
} from "../pipeline/api/static/core.js";

test("countPoemLines counts non-empty lines only", () => {
  assert.equal(countPoemLines(""), 0);
  assert.equal(
    countPoemLines("Trăm năm trong cõi người ta\n\nChữ tài chữ mệnh\n"),
    2,
  );
});

test("buildRenderPayload validates poem, takes, and ADR-0010 intro rule", () => {
  const emptyPoem = buildRenderPayload({
    poem: "   ",
    takes: 3,
    introEnabled: false,
    introText: "",
  });
  assert.equal(emptyPoem.ok, false);

  const badTakes = buildRenderPayload({
    poem: "Dòng một\nDòng hai",
    takes: 6,
    introEnabled: false,
    introText: "",
  });
  assert.equal(badTakes.ok, false);

  // ADR-0010: checked intro + empty text -> clear warning before submit
  const checkedEmptyIntro = buildRenderPayload({
    poem: "Dòng một\nDòng hai",
    takes: 3,
    introEnabled: true,
    introText: "   ",
  });
  assert.equal(checkedEmptyIntro.ok, false);
  assert.match(checkedEmptyIntro.error, /Dẫn thơ/);

  // Checked intro + non-empty text -> intro: true
  const validWithIntro = buildRenderPayload({
    poem: "Dòng một\nDòng hai",
    title: "Mưa xuân",
    author: "Nguyễn Bính",
    voice: "vi-vn-csagent-2",
    style: "slow, deep",
    rhythm: "chuan",
    mix_preset: "san_khau",
    takes: 3,
    introEnabled: true,
    introText: "  Mời bạn nghe bài Mưa xuân.  ",
  });
  assert.equal(validWithIntro.ok, true);
  assert.equal(validWithIntro.payload.intro, true);
  assert.equal(validWithIntro.payload.intro_text, "Mời bạn nghe bài Mưa xuân.");

  // Unchecked intro -> intro: false and intro_text: null even if textarea has draft
  const uncheckedIntro = buildRenderPayload({
    poem: "Dòng một\nDòng hai",
    takes: 2,
    introEnabled: false,
    introText: "Bản nháp cũ",
  });
  assert.equal(uncheckedIntro.ok, true);
  assert.equal(uncheckedIntro.payload.intro, false);
  assert.equal(uncheckedIntro.payload.intro_text, null);
});

test("applySseEvent updates stage progress, takes count, cost, and percent", () => {
  let state = createInitialProgress(3, true);
  assert.equal(STAGE_META.length, 5);
  assert.equal(state.percent, 0);

  state = applySseEvent(state, {
    stage: "normalize",
    status: "done",
    done: 1,
    total: 1,
    msg: "",
    cost_usd: 0,
    error: null,
    state: "running",
  });
  assert.equal(state.stages.normalize.status, "done");
  assert.equal(state.state, "running");

  state = applySseEvent(state, {
    stage: "takes",
    status: "running",
    done: 2,
    total: 3,
    msg: "",
    cost_usd: 0.012,
    error: null,
    state: "running",
  });
  assert.equal(state.stages.takes.done, 2);
  assert.equal(state.stages.takes.total, 3);
  assert.equal(state.cost_usd, 0.012);
  assert.ok(state.percent > 20 && state.percent < 90);

  state = applySseEvent(state, {
    stage: "job",
    status: "done",
    done: 1,
    total: 1,
    msg: "",
    cost_usd: 0.025,
    error: null,
    state: "done",
  });
  assert.equal(state.state, "done");
  assert.equal(state.cost_usd, 0.025);
});

test("progressFromJob builds progress state from manifest", () => {
  const progress = progressFromJob({
    state: "partial",
    takes_requested: 3,
    takes: [{ index: 0 }, { index: 1 }, { index: 2 }],
    cost: { total: 0.018 },
    stages: {
      normalize: { status: "done", error: null },
      intro: { status: "skipped", error: null },
      takes: { status: "done", error: null },
      score: { status: "done", error: null },
      mix: { status: "failed", error: "thiếu file nhạc" },
    },
  });
  assert.equal(progress.state, "partial");
  assert.equal(progress.stages.takes.done, 3);
  assert.equal(progress.stages.takes.total, 3);
  assert.equal(progress.stages.mix.status, "failed");
  assert.equal(progress.stages.mix.error, "thiếu file nhạc");
  assert.equal(progress.cost_usd, 0.018);
});

test("classifyErrorMessage and collectJobDiagnostics surface provider, quota, intro, and Score reasons", () => {
  assert.equal(classifyErrorMessage("429 quota_exceeded per day", "takes"), "quota");
  assert.equal(classifyErrorMessage("HTTP 403 API key invalid", "tts"), "provider");
  assert.equal(classifyErrorMessage("TTS failed", "intro"), "intro");
  assert.equal(classifyErrorMessage("thiếu file nhạc mặc định", "mix"), "mix");

  const diag = collectJobDiagnostics({
    state: "failed",
    selected_take: 1,
    selected_mode: "best_effort",
    selected_reason: "Tất cả 2 Take đều Hard-fail; chọn Take 2 làm best-effort.",
    stages: {
      intro: { status: "failed", error: "429 quota_exceeded per day (retryDelay 30s)" },
      mix: { status: "skipped", error: null },
    },
    errors: [
      { stage: "intro", type: "ProviderHTTPError", message: "429 quota_exceeded per day (retryDelay 30s)" },
      { stage: "score", type: "ProviderHTTPError", message: "403 permission denied", take_index: 0 },
    ],
    takes: [
      {
        index: 0,
        asr_status: "unscored",
        selected: false,
        score: { unscored: true, notes: ["ASR lỗi → Unscored"] },
      },
      {
        index: 1,
        asr_status: "ok",
        selected: true,
        score: {
          total: 0.42,
          hard_fail: true,
          notes: ["CER 0.120 > 0.08", "thiếu 2 pause so với Pause plan"],
          breakdown: { cer: 0.4, pauses: 0.5 },
        },
      },
    ],
  });

  assert.equal(diag.introFailed, true);
  assert.equal(diag.selectedModeLabel, "Best-effort Take");
  assert.equal(diag.errors.length, 2);
  assert.equal(diag.errors[0].category, "quota");
  assert.equal(diag.errors[1].category, "provider");
  assert.equal(diag.scoreReasons.length, 2);
  assert.equal(diag.scoreReasons[0].unscored, true);
  assert.equal(diag.scoreReasons[1].hardFail, true);
  assert.deepEqual(diag.scoreReasons[1].notes, [
    "CER 0.120 > 0.08",
    "thiếu 2 pause so với Pause plan",
  ]);
});

test("extractApiError and formatting helpers handle object detail and sub-cent USD", () => {
  const err = extractApiError(429, {
    detail: {
      message: "429 quota exceeded",
      provider_status: 429,
      job: { job_id: "job-1234", state: "failed" },
    },
  });
  assert.equal(err.message, "429 quota exceeded");
  assert.equal(err.job.job_id, "job-1234");

  assert.equal(formatUsd(0), "$0.0000");
  assert.equal(formatUsd(0.0042), "$0.0042");
  assert.equal(formatPauseKind("ngat"), "Ngắt");
  assert.equal(formatPauseKind("nghi_dong"), "Nghỉ dòng");
  assert.equal(formatPauseKind("nghi_kho"), "Nghỉ khổ");
});

test("isTerminalJobEvent ignores intermediate running job events", () => {
  assert.equal(
    isTerminalJobEvent({ stage: "intro", status: "done", done: 1, total: 1 }),
    false,
  );
  assert.equal(
    isTerminalJobEvent({ stage: "job", status: "running", done: 0, total: 1 }),
    false,
  );
  assert.equal(
    isTerminalJobEvent({ stage: "job", status: "running", done: 1, total: 1 }),
    false,
  );
  assert.equal(
    isTerminalJobEvent({ stage: "job", status: "done", done: 0, total: 1 }),
    false,
  );
  assert.equal(
    isTerminalJobEvent({ stage: "job", status: "done", done: 1, total: 1 }),
    true,
  );
  assert.equal(
    isTerminalJobEvent({ stage: "job", status: "partial", done: 1, total: 1 }),
    true,
  );
  assert.equal(
    isTerminalJobEvent({ stage: "job", status: "failed", done: 1, total: 1 }),
    true,
  );
});
