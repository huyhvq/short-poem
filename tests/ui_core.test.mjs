import assert from "node:assert/strict";
import test from "node:test";

import {
  DEFAULT_STYLE,
  STAGE_META,
  applySseEvent,
  buildRenderPayload,
  cacheBustedUrl,
  canRegenerateIntro,
  classifyErrorMessage,
  collectJobDiagnostics,
  countPoemLines,
  createInitialProgress,
  extractApiError,
  filterRecentJobs,
  formatPauseKind,
  formatRespellLines,
  formatUsd,
  isManualScoreStale,
  isTerminalJobEvent,
  manualAudioDownloadName,
  mergeRespellEntries,
  needsScoreRetry,
  parseRespellLines,
  progressFromJob,
  resolveFinalRawDownloads,
} from "../pipeline/api/static/core.js";

test("cacheBustedUrl, manualAudioDownloadName, and isManualScoreStale serve manual audio edits", () => {
  assert.equal(
    cacheBustedUrl("/api/jobs/job-1/files/take1.wav", "2026-12-02T00:00:00.000Z"),
    "/api/jobs/job-1/files/take1.wav?v=2026-12-02T00%3A00%3A00.000Z",
  );
  assert.equal(
    cacheBustedUrl("/api/jobs/job-1/files/take1.wav?x=1", "v2"),
    "/api/jobs/job-1/files/take1.wav?x=1&v=v2",
  );
  assert.equal(cacheBustedUrl("/api/jobs/job-1/files/take1.wav", ""), "/api/jobs/job-1/files/take1.wav");
  assert.equal(cacheBustedUrl("", "v2"), "");

  assert.equal(
    manualAudioDownloadName("job-abc123", { kind: "take", takeIndex: 0 }),
    "job-abc123-take1.wav",
  );
  assert.equal(
    manualAudioDownloadName("job-abc123", { kind: "intro" }),
    "job-abc123-intro.wav",
  );

  const edited = { manual_edit: { at: "t" }, score_status: "stale" };
  assert.equal(isManualScoreStale(edited), true);
  assert.equal(isManualScoreStale({ ...edited, score_status: "ok" }), false);
  assert.equal(isManualScoreStale({ score_status: "stale" }), false);
  assert.equal(isManualScoreStale(null), false);
});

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
    rhythmConfig: { name: "tu_nhien", line_caesura: { 0: [4] } },
    emphasis: [{ line_index: 0, syllable_positions: [] }],
    mix_preset: "san_khau",
    takes: 3,
    introEnabled: true,
    introText: "  Mời bạn nghe bài Mưa xuân.  ",
  });
  assert.equal(validWithIntro.ok, true);
  assert.equal(validWithIntro.payload.intro, true);
  assert.equal(validWithIntro.payload.intro_text, "Mời bạn nghe bài Mưa xuân.");
  assert.deepEqual(validWithIntro.payload.rhythm_config, {
    name: "tu_nhien",
    line_caesura: { 0: [4] },
  });
  assert.deepEqual(validWithIntro.payload.emphasis, [
    { line_index: 0, syllable_positions: [] },
  ]);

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

test("parseRespellLines, mergeRespellEntries, and two-tier exception rules work cleanly", () => {
  const parsed = parseRespellLines("# ghi chú\nNguyễn Du = nguyên du\nKiều = Kiều\n");
  assert.equal(parsed.ok, true);
  assert.deepEqual(parsed.entries, { "Nguyễn Du": "nguyên du", Kiều: "Kiều" });

  const invalid = parseRespellLines("thiếu dấu bằng");
  assert.equal(invalid.ok, false);

  const formatted = formatRespellLines({ "Hán-Việt": "hán việt" });
  assert.equal(formatted, "Hán-Việt = hán việt");

  const merged = mergeRespellEntries(
    { "Hán-Việt": "hán việt", Kiều: "Kiêu" },
    { kiều: "kiều", "Chữ Quốc Ngữ": "chữ quốc ngư" },
    true,
  );
  assert.deepEqual(merged.merged, {
    "Hán-Việt": "hán việt",
    "Chữ Quốc Ngữ": "chữ quốc ngư",
  });
  const disabledItem = merged.items.find((x) => x.source.toLowerCase() === "kiều");
  assert.equal(disabledItem.origin, "disabled");
});

test("buildRenderPayload includes respell, edited speech_text, and music when set", () => {
  const res = buildRenderPayload({
    poem: "Dòng một\nDòng hai",
    takes: 2,
    introEnabled: false,
    introText: "",
    respell: { Kiều: "Kiêu" },
    applyGlobalRespell: false,
    speechTextEdited: true,
    speechText: "Dòng MỘT <breath> Dòng HAI.",
    music: "music/rain.mp3",
  });
  assert.equal(res.ok, true);
  assert.deepEqual(res.payload.respell, { Kiều: "Kiêu" });
  assert.equal(res.payload.apply_global_respell, false);
  assert.equal(res.payload.speech_text, "Dòng MỘT <breath> Dòng HAI.");
  assert.equal(res.payload.music, "music/rain.mp3");
});

test("filterRecentJobs and needsScoreRetry match query, state, and unscored takes", () => {
  const jobs = [
    { job_id: "job-1", title: "Thu Điếu", author: "Nguyễn Khuyến", state: "done" },
    { job_id: "job-2", title: "Tràng Giang", author: "Huy Cận", state: "partial" },
  ];
  assert.deepEqual(
    filterRecentJobs(jobs, { query: "khuyến" }).map((j) => j.job_id),
    ["job-1"],
  );
  assert.deepEqual(
    filterRecentJobs(jobs, { state: "partial" }).map((j) => j.job_id),
    ["job-2"],
  );
  assert.equal(
    needsScoreRetry({
      takes: [{ index: 0, asr_status: "unscored" }],
      stages: { score: { status: "done" } },
    }),
    true,
  );
  assert.equal(
    needsScoreRetry({
      takes: [{ index: 0, asr_status: "ok", score: { total: 0.9 } }],
      stages: { score: { status: "done" } },
    }),
    false,
  );
});

test("DEFAULT_STYLE matches Northern Hanoi default and buildRenderPayload sets bypass_cache", () => {
  assert.equal(
    DEFAULT_STYLE,
    "Lyrical Northern Hanoi female voice, deep warm tone, slow deliberate recitation, tender and solemn emotion, long pauses between lines, calm studio recording.",
  );

  const resDefault = buildRenderPayload({
    poem: "Dòng một\nDòng hai",
    takes: 2,
    introEnabled: false,
    introText: "",
  });
  assert.equal(resDefault.ok, true);
  assert.equal(resDefault.payload.bypass_cache, false);

  const resBypass = buildRenderPayload({
    poem: "Dòng một\nDòng hai",
    takes: 2,
    introEnabled: false,
    introText: "",
    bypassCache: true,
  });
  assert.equal(resBypass.ok, true);
  assert.equal(resBypass.payload.bypass_cache, true);
});

test("buildRenderPayload validates and includes intro_delay_sec and outro_tail_sec", () => {
  const badIntro = buildRenderPayload({
    poem: "Dòng một\nDòng hai",
    takes: 1,
    introDelaySec: -0.5,
    outroTailSec: 4,
  });
  assert.equal(badIntro.ok, false);

  const badOutro = buildRenderPayload({
    poem: "Dòng một\nDòng hai",
    takes: 1,
    introDelaySec: 2,
    outroTailSec: 65,
  });
  assert.equal(badOutro.ok, false);

  const valid = buildRenderPayload({
    poem: "Dòng một\nDòng hai",
    takes: 1,
    introDelaySec: "1.5",
    outroTailSec: "3.0",
  });
  assert.equal(valid.ok, true);
  assert.equal(valid.payload.intro_delay_sec, 1.5);
  assert.equal(valid.payload.outro_tail_sec, 3.0);

  const omitted = buildRenderPayload({
    poem: "Dòng một\nDòng hai",
    takes: 1,
  });
  assert.equal(omitted.ok, true);
  assert.equal(omitted.payload.intro_delay_sec, null);
  assert.equal(omitted.payload.outro_tail_sec, null);
  assert.equal(omitted.payload.intro_style, null);

  const withIntroStyle = buildRenderPayload({
    poem: "Dòng một\nDòng hai",
    takes: 1,
    introEnabled: true,
    introText: "Lời dẫn thử nghiệm.",
    introStyle: "Warm intimate Northern Hanoi narration.",
  });
  assert.equal(withIntroStyle.ok, true);
  assert.equal(
    withIntroStyle.payload.intro_style,
    "Warm intimate Northern Hanoi narration.",
  );
});

test("canRegenerateIntro checks idle job with takes", () => {
  assert.equal(canRegenerateIntro(null), false);
  assert.equal(canRegenerateIntro({ state: "done", takes: [] }), false);
  assert.equal(
    canRegenerateIntro({ state: "running", takes: [{ index: 0 }] }),
    false,
  );
  assert.equal(
    canRegenerateIntro({ state: "queued", takes: [{ index: 0 }] }),
    false,
  );
  assert.equal(
    canRegenerateIntro({ state: "done", takes: [{ index: 0 }] }, true),
    false,
  );
  assert.equal(
    canRegenerateIntro({
      state: "done",
      intro: { enabled: false },
      takes: [{ index: 0 }],
    }),
    true,
  );
  assert.equal(
    canRegenerateIntro({ state: "failed", takes: [{ index: 0 }] }),
    true,
  );
});

test("resolveFinalRawDownloads resolves intro and selected take raw links", () => {
  assert.deepEqual(resolveFinalRawDownloads(null), {
    introUrl: null,
    introFilename: "",
    takeUrl: null,
    takeFilename: "",
    takeDisplayIndex: null,
  });

  const job = {
    job_id: "job-123",
    selected_take: 1,
    urls: { intro: "/api/jobs/job-123/files/intro.wav" },
    takes: [
      { index: 0, audio_url: "/api/jobs/job-123/files/take1.wav" },
      { index: 1, audio_url: "/api/jobs/job-123/files/take2.wav" },
    ],
  };
  assert.deepEqual(resolveFinalRawDownloads(job), {
    introUrl: "/api/jobs/job-123/files/intro.wav",
    introFilename: "job-123-intro.wav",
    takeUrl: "/api/jobs/job-123/files/take2.wav",
    takeFilename: "job-123-take2.wav",
    takeDisplayIndex: 2,
  });

  const noIntro = {
    job_id: "job-123",
    selected_take: 0,
    urls: {},
    takes: [{ index: 0, audio_url: "/api/jobs/job-123/files/take1.wav" }],
  };
  assert.deepEqual(resolveFinalRawDownloads(noIntro), {
    introUrl: null,
    introFilename: "",
    takeUrl: "/api/jobs/job-123/files/take1.wav",
    takeFilename: "job-123-take1.wav",
    takeDisplayIndex: 1,
  });
});
