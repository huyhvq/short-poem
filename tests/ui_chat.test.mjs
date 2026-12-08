import assert from "node:assert/strict";
import test from "node:test";

import { buildRenderPayload } from "../pipeline/api/static/core.js";
import {
  applyFormPatchToState,
  buildChatStreamRequest,
  captureFormSnapshot,
  consumeSseChunk,
  flushSseBuffer,
  formatAssistantTextHtml,
  getConfirmationMeta,
  mergeCatalogVoiceOption,
  parseSseLines,
} from "../pipeline/api/static/chat_core.js";

test("parseSseLines and consumeSseChunk handle split chunks, CRLF, and all chat event types", () => {
  const fullStream = [
    ": keepalive\r\n\r\n",
    'event: session\r\ndata: {"session_id":"sess-1","job_id":null}\r\n\r\n',
    'event: tool_status\ndata: {"tool":"search_voice_catalog","status":"running","label":"Đang tìm giọng"}\n\n',
    'event: delta\ndata: {"text":"Xin "}\n\n',
    'event: delta\ndata: {"text":"chào"}\n\n',
    'event: ui_actions\ndata: {"actions":[{"type":"apply_form_patch","patch":{"voice":"vi-vn-new"}}]}\n\n',
    'event: confirmation\ndata: {"confirmation":{"id":"c-1","kind":"render","summary":"Render 3 take","status":"pending"}}\n\n',
    'event: done\ndata: {"message_id":"m-2","cost_usd":0.0012,"total_cost_usd":0.0012}\n\n',
    'event: error\ndata: {"detail":"rate limit"}',
  ].join("");

  // Split across awkward chunk boundaries (mid-line and mid-JSON)
  const chunkPoints = [15, 48, 120, 210, 315, 420];
  let sseState = { buffer: "" };
  const collected = [];
  let cursor = 0;
  for (const pt of chunkPoints) {
    const step = consumeSseChunk(sseState, fullStream.slice(cursor, pt));
    sseState = step.state;
    collected.push(...step.events);
    cursor = pt;
  }
  const tailStep = consumeSseChunk(sseState, fullStream.slice(cursor));
  sseState = tailStep.state;
  collected.push(...tailStep.events);

  const flushed = flushSseBuffer(sseState);
  collected.push(...flushed.events);

  assert.equal(collected.length, 8);
  assert.deepEqual(collected.map((e) => e.event), [
    "session",
    "tool_status",
    "delta",
    "delta",
    "ui_actions",
    "confirmation",
    "done",
    "error",
  ]);
  assert.equal(collected[0].data.session_id, "sess-1");
  assert.equal(collected[2].data.text + collected[3].data.text, "Xin chào");
  assert.equal(collected[4].data.actions[0].patch.voice, "vi-vn-new");
  assert.equal(collected[5].data.confirmation.id, "c-1");
  assert.equal(collected[6].data.total_cost_usd, 0.0012);
  assert.equal(collected[7].data.detail, "rate limit");

  const direct = parseSseLines('event: delta\ndata: {"text":"ok"}\n\npartial');
  assert.equal(direct.events.length, 1);
  assert.equal(direct.remainder, "partial");
});

test("buildChatStreamRequest validates message and packs session, job, and form_state", () => {
  assert.throws(() => buildChatStreamRequest({ message: "   " }), /nhập nội dung/);

  const req = buildChatStreamRequest({
    message: "  Đọc chậm và trầm  ",
    sessionId: "sess-abc",
    jobId: null,
    formState: { poem: "Dòng một", voice: "vi-vn-csagent-2" },
  });
  assert.deepEqual(req, {
    message: "Đọc chậm và trầm",
    session_id: "sess-abc",
    job_id: null,
    form_state: { poem: "Dòng một", voice: "vi-vn-csagent-2" },
  });
});

test("captureFormSnapshot and applyFormPatchToState apply patches, track changes, and manage resets", () => {
  const initial = {
    poem: "Dòng 1\nDòng 2\nDòng 3\nDòng 4",
    title: "Thu",
    author: "Tác giả",
    voice: "vi-vn-csagent-2",
    style: "calm",
    rhythm: "chuan",
    rhythmConfig: { name: "tu_nhien", line_caesura: { 0: [3] } },
    emphasis: [{ line_index: 0, syllable_positions: [2] }],
    speechText: "Dòng 1 <short pause> Dòng 2",
    speechTextEdited: true,
    mix_preset: "san_khau",
    music: "music/default.m4a",
    takes: 3,
    introEnabled: false,
    introText: "",
    introStyle: "",
    respell: { Kiều: "Kiêu" },
    applyGlobalRespell: true,
    bypassCache: false,
  };

  const snap = captureFormSnapshot(initial);
  // Mutating original should not affect snapshot
  initial.respell["Mới"] = "mới";
  assert.equal("Mới" in snap.respell, false);

  // Patching style/voice/intro/respell without changing poem or rhythm preserves rhythmConfig & speechTextEdited
  const step1 = applyFormPatchToState(snap, {
    voice: "vi-vn-nam-tram",
    voice_label: "Nam trầm Hà Nội",
    voice_gender: "male",
    voice_pitch: "low",
    style: "deep nostalgic male voice, slow pace",
    mix_preset: "thien_tram",
    music: null,
    takes: 4,
    intro_enabled: true,
    intro_text: "Mời bạn lắng nghe...",
    intro_style: "warm narrative",
    respell: { "Hán-Việt": "hán việt" },
    apply_global_respell: false,
    bypass_cache: true,
  });

  assert.equal(step1.nextState.voice, "vi-vn-nam-tram");
  assert.equal(step1.nextState.voiceLabel, "Nam trầm Hà Nội");
  assert.equal(step1.nextState.voiceGender, "male");
  assert.equal(step1.nextState.voicePitch, "low");
  assert.equal(step1.nextState.mix_preset, "thien_tram");
  assert.equal(step1.nextState.music, null);
  assert.equal(step1.nextState.takes, 4);
  assert.equal(step1.nextState.introEnabled, true);
  assert.equal(step1.nextState.introText, "Mời bạn lắng nghe...");
  assert.equal(step1.nextState.introStyle, "warm narrative");
  assert.deepEqual(step1.nextState.respell, { "Hán-Việt": "hán việt" });
  assert.equal(step1.nextState.applyGlobalRespell, false);
  assert.equal(step1.nextState.bypassCache, true);
  assert.deepEqual(step1.nextState.rhythmConfig, snap.rhythmConfig);
  assert.equal(step1.nextState.speechTextEdited, true);
  assert.ok(step1.changedFields.includes("voice"));
  assert.ok(step1.changedFields.includes("intro_text"));

  // Changing poem resets rhythmConfig, emphasis, and speechTextEdited
  const step2 = applyFormPatchToState(step1.nextState, {
    poem: "Khổ mới dòng 1\nKhổ mới dòng 2\nKhổ mới dòng 3\nKhổ mới dòng 4",
  });
  assert.equal(step2.nextState.rhythmConfig, null);
  assert.equal(step2.nextState.emphasis, null);
  assert.equal(step2.nextState.speechTextEdited, false);
  assert.equal(step2.nextState.speechText, "");

  // Preserving explicitly when poem changes
  const step3 = applyFormPatchToState(step1.nextState, {
    poem: "Khổ mới\nDòng hai",
    preserve_rhythm_config: true,
    preserve_speech_text: true,
  });
  assert.deepEqual(step3.nextState.rhythmConfig, snap.rhythmConfig);
  assert.equal(step3.nextState.speechTextEdited, true);
});

test("mergeCatalogVoiceOption detects saved voices vs temporary catalog options", () => {
  const savedVoices = [
    { voice_id: "vi-vn-csagent-2", label: "Nữ chuẩn", sample_available: true },
    { voice_id: "vi-vn-advisor-4", label: "Nữ ấm", sample_available: false },
  ];

  const savedMatch = mergeCatalogVoiceOption(savedVoices, { voice: "vi-vn-csagent-2" });
  assert.equal(savedMatch.isSaved, true);
  assert.equal(savedMatch.needsTempOption, false);
  assert.equal(savedMatch.sampleAvailable, true);

  const catalogMatch = mergeCatalogVoiceOption(savedVoices, {
    voice: "vi-VN-Wavenet-D",
    voice_label: "Giọng Nam Trầm",
    voice_gender: "male",
    voice_pitch: "low",
  });
  assert.equal(catalogMatch.isSaved, false);
  assert.equal(catalogMatch.needsTempOption, true);
  assert.equal(catalogMatch.sampleAvailable, false);
  assert.equal(catalogMatch.option.value, "vi-VN-Wavenet-D");
  assert.equal(catalogMatch.option.isCatalogTemp, true);
  assert.match(catalogMatch.option.label, /Giọng Nam Trầm/);
  assert.match(catalogMatch.option.label, /Catalog \(tạm\)/);

  const empty = mergeCatalogVoiceOption(savedVoices, { voice: "" });
  assert.equal(empty.needsTempOption, false);
  assert.equal(empty.option, null);
});

test("formatAssistantTextHtml escapes XSS payloads and renders bold, code, and breaks", () => {
  const xss = '<script>alert("xss")</script> **Quan trọng** và `**giữ nguyên**`\nDòng hai\n\nĐoạn hai';
  const html = formatAssistantTextHtml(xss);
  assert.equal(html.includes("<script>"), false);
  assert.ok(html.includes("&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;"));
  assert.ok(html.includes("<strong>Quan trọng</strong>"));
  assert.ok(html.includes("<code>**giữ nguyên**</code>"));
  assert.ok(html.includes("<br />Dòng hai</p><p>Đoạn hai</p>"));
});

test("getConfirmationMeta resolves labels for render, select_take, remix, and retry_intro", () => {
  assert.equal(getConfirmationMeta({ kind: "render" }).actionLabel, "Render ngay");
  assert.equal(
    getConfirmationMeta({ kind: "select_take", payload: { take_index: 1 } }).actionLabel,
    "Chọn Take #2 & Remix",
  );
  assert.equal(
    getConfirmationMeta({ kind: "job_action", payload: { action: "remix" } }).actionLabel,
    "Remix ngay",
  );
  assert.equal(
    getConfirmationMeta({ kind: "retry_intro" }).actionLabel,
    "Regenerate Dẫn thơ",
  );
});

test("buildRenderPayload includes chat_session_id only when provided", () => {
  const base = buildRenderPayload({
    poem: "Dòng một\nDòng hai",
    takes: 2,
  });
  assert.equal(base.ok, true);
  assert.equal("chat_session_id" in base.payload, false);

  const viaForm = buildRenderPayload({
    poem: "Dòng một\nDòng hai",
    takes: 2,
    chatSessionId: "sess-form-123",
  });
  assert.equal(viaForm.ok, true);
  assert.equal(viaForm.payload.chat_session_id, "sess-form-123");

  const viaOpts = buildRenderPayload(
    { poem: "Dòng một\nDòng hai", takes: 2 },
    { maxTakes: 5, chatSessionId: "sess-opt-456" },
  );
  assert.equal(viaOpts.ok, true);
  assert.equal(viaOpts.payload.chat_session_id, "sess-opt-456");
});
