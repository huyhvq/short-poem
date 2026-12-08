"""Unit & integration tests cho `pipeline/chat_tools.py` (Phase 2b)."""
from __future__ import annotations

import pytest

from pipeline.chat_store import ChatStore
from pipeline.chat_tools import (
    CHAT_FUNCTION_DECLARATIONS,
    MAX_TOOL_ROUNDS,
    ChatOrchestrator,
    build_chat_system_prompt,
)
from pipeline.config import Config
from pipeline.fakes import FakeChatProvider
from pipeline.jobstore import JobStore
from pipeline.provider import ChatProvider
from pipeline.retry import ProviderHTTPError
from pipeline.types import ChatStreamChunk, ChatToolCall


POEM_LUC_BAT = (
    "Trăm năm trong cõi người ta\n"
    "Chữ tài chữ mệnh khéo là ghét nhau\n"
    "Trải qua một cuộc bể dâu\n"
    "Những điều trông thấy mà đau đớn lòng"
)


def _config_with_saved_voices() -> Config:
    return Config(
        takes_default=3,
        takes_max=5,
        voices={
            "selected": "vi-vn-csagent-2",
            "voices": [
                {
                    "voice_id": "vi-vn-csagent-2",
                    "label": "Call Center Agent 2 — nữ, trầm",
                    "gender": "female",
                    "pitch": "low",
                    "notes": "nữ trầm ấm",
                }
            ],
        },
    )


async def _collect_events(orchestrator: ChatOrchestrator, **kwargs) -> list[dict]:
    events: list[dict] = []
    async for ev in orchestrator.stream_turn(**kwargs):
        events.append(ev)
    return events


def test_declarations_and_system_prompt_glossary():
    names = {decl["name"] for decl in CHAT_FUNCTION_DECLARATIONS}
    assert names == {
        "get_studio_context",
        "search_voice_catalog",
        "preview_poem_settings",
        "update_composer_form",
        "request_render_confirmation",
        "request_job_action_confirmation",
    }
    for decl in CHAT_FUNCTION_DECLARATIONS:
        assert decl["parameters"]["type"] == "OBJECT"

    prompt = build_chat_system_prompt()
    for term in (
        "Bài thơ",
        "Dòng",
        "Khổ",
        "Tiếng",
        "Văn bản đọc",
        "Dẫn thơ",
        "Giọng",
        "Style",
        "Preset nhịp",
        "Preset mix",
        "Take",
        "Remix",
        "32 Dòng",
        "280 Tiếng",
    ):
        assert term in prompt


async def test_orchestrator_tool_loop_compose_preview_and_confirmation(tmp_path):
    jobs_root = tmp_path / "jobs"
    music_dir = tmp_path / "music"
    music_dir.mkdir(parents=True, exist_ok=True)
    default_music = music_dir / "default.m4a"
    default_music.write_bytes(b"fake-m4a")
    (music_dir / "rain.mp3").write_bytes(b"fake-mp3")

    async def fake_catalog_fetcher(*, gender=None, pitch=None):
        catalog = [
            {
                "id": "vi-vn-male-bass-1",
                "display_name": "Nam Trầm 1",
                "gender": "male",
                "pitch": "low",
                "description": "65yo warm deep male narrator",
            },
            {
                "id": "vi-vn-female-high-1",
                "display_name": "Nữ Cao 1",
                "gender": "female",
                "pitch": "high",
                "description": "bright young female",
            },
        ]
        # Thêm 30 giọng nam trầm giả để kiểm tra cap 25 items
        for i in range(30):
            catalog.append(
                {
                    "id": f"vi-vn-extra-{i}",
                    "display_name": f"Extra {i}",
                    "gender": "male",
                    "pitch": "low",
                    "description": "extra catalog voice",
                }
            )
        return catalog

    provider = FakeChatProvider(
        responses=[
            {
                "text": "",
                "tool_calls": [
                    {"name": "get_studio_context", "args": {}},
                    {
                        "name": "search_voice_catalog",
                        "args": {"gender": "male", "pitch": "low", "query": "bass"},
                    },
                ],
                "cost_usd": 0.0001,
                "input_tokens": 120,
                "output_tokens": 30,
            },
            {
                "text": "",
                "tool_calls": [
                    {
                        "name": "preview_poem_settings",
                        "args": {
                            "poem": POEM_LUC_BAT,
                            "title": "Truyện Kiều",
                            "author": "Nguyễn Du",
                            "rhythm": "tu_nhien",
                            "takes": 2,
                        },
                    },
                    {
                        "name": "update_composer_form",
                        "args": {
                            "poem": POEM_LUC_BAT,
                            "title": "Truyện Kiều",
                            "author": "Nguyễn Du",
                            "voice": "vi-vn-male-bass-1",
                            "voice_label": "Nam Trầm 1",
                            "voice_gender": "male",
                            "voice_pitch": "low",
                            "style": "deep nostalgic contemplative tone, slow deliberate recitation",
                            "rhythm": "tu_nhien",
                            "mix_preset": "thien_tram",
                            "music": "rain.mp3",
                            "takes": 2,
                            "intro_enabled": True,
                            "intro_text": "Kính mời quý vị lắng nghe trích đoạn Truyện Kiều.",
                            # Trường sai để kiểm tra ignore + báo lỗi cho Gemini tự sửa
                            "invalid_ignored": "nope",
                        },
                    },
                    {
                        "name": "request_render_confirmation",
                        "args": {
                            "summary": "Render 2 Take với giọng Nam Trầm 1, mix Thiền trầm, nhạc rain.mp3",
                            "estimated_cost_usd": 0.0042,
                        },
                    },
                ],
                "cost_usd": 0.0002,
                "input_tokens": 220,
                "output_tokens": 60,
            },
            {
                "chunks": ["Tôi đã chọn giọng **Nam Trầm 1** ", "và điền sẵn Form cho bạn. Bấm **Render ngay** khi sẵn sàng."],
                "cost_usd": 0.00015,
                "input_tokens": 300,
                "output_tokens": 45,
            },
        ]
    )

    orchestrator = ChatOrchestrator(
        config=_config_with_saved_voices(),
        chat_provider=provider,
        jobs_root=jobs_root,
        music_path=default_music,
        music_dir=music_dir,
        voice_catalog_fetcher=fake_catalog_fetcher,
    )

    events = await _collect_events(
        orchestrator,
        message="Đọc đoạn thơ Kiều bằng giọng nam trầm hồi tưởng, nhạc mưa",
        session_id="chat-test01",
        job_id=None,
        form_state={"poem": "", "takes": 3},
        user_owner={"sub": "u-1", "name": "Huy"},
    )

    event_types = [e["event"] for e in events]
    assert event_types[0] == "session"
    assert "tool_status" in event_types
    assert "delta" in event_types
    assert "ui_actions" in event_types
    assert "confirmation" in event_types
    assert event_types[-1] == "done"

    ui_ev = next(e for e in events if e["event"] == "ui_actions")
    actions = ui_ev["data"]["actions"]
    assert len(actions) == 1
    assert actions[0]["type"] == "apply_form_patch"
    patch = actions[0]["patch"]
    assert patch["voice"] == "vi-vn-male-bass-1"
    assert patch["voice_label"] == "Nam Trầm 1"
    assert patch["mix_preset"] == "thien_tram"
    assert patch["music"] == "music/rain.mp3"
    assert patch["takes"] == 2
    assert patch["intro_enabled"] is True

    conf_ev = next(e for e in events if e["event"] == "confirmation")
    conf = conf_ev["data"]["confirmation"]
    assert conf["kind"] == "render"
    assert conf["status"] == "pending"
    assert conf["id"].startswith("conf-")
    assert conf["payload"]["estimated_cost_usd"] == pytest.approx(0.0042)

    done_ev = events[-1]["data"]
    assert done_ev["session_id"] == "chat-test01"
    assert done_ev["job_id"] is None
    assert done_ev["cost_usd"] == pytest.approx(0.00045)
    assert done_ev["total_cost_usd"] == pytest.approx(0.00045)
    assert done_ev["usage"] == {"input_tokens": 640, "output_tokens": 135}

    # Kiểm tra kết quả tool đã truyền về Gemini ở round 2
    round2_msgs = provider.calls[1]["messages"]
    fn_resp_parts = round2_msgs[-1]["parts"]
    ctx_resp = fn_resp_parts[0]["functionResponse"]["response"]
    assert ctx_resp["form_state"] == {"poem": "", "takes": 3}
    assert any(t["name"] == "rain.mp3" for t in ctx_resp["music_tracks"])
    voice_resp = fn_resp_parts[1]["functionResponse"]["response"]
    assert voice_resp["voices"][0]["id"] == "vi-vn-male-bass-1"

    # Kiểm tra persistence trong ChatStore + multi-turn replay
    store = ChatStore(jobs_root)
    doc = store.load_session("chat-test01")
    assert doc["created_by"] == {"sub": "u-1", "name": "Huy"}
    assert len(doc["messages"]) == 2
    assert doc["messages"][1]["pending_confirmation"]["id"] == conf["id"]
    assert len(doc["messages"][1]["gemini_contents"]) == 5  # m1, u1, m2, u2, m3

    # Lượt 2: kiểm tra history replay
    provider.responses.append({"text": "Vâng, giữ nguyên cấu hình này nhé."})
    await _collect_events(
        orchestrator,
        message="OK giữ nguyên cấu hình",
        session_id="chat-test01",
    )
    next_call_msgs = provider.calls[-1]["messages"]
    assert next_call_msgs[0] == {
        "role": "user",
        "parts": [{"text": "Đọc đoạn thơ Kiều bằng giọng nam trầm hồi tưởng, nhạc mưa"}],
    }
    assert next_call_msgs[-1] == {
        "role": "user",
        "parts": [{"text": "OK giữ nguyên cấu hình"}],
    }
    assert any(
        any("functionCall" in p for p in m["parts"])
        for m in next_call_msgs
    )


async def test_search_voice_catalog_without_api_key_returns_saved_and_cap(tmp_path):
    provider = FakeChatProvider(
        responses=[
            {
                "tool_calls": [
                    {"name": "search_voice_catalog", "args": {"gender": "female"}}
                ]
            },
            {"text": "Đã tìm thấy giọng đã lưu."},
        ]
    )
    orchestrator = ChatOrchestrator(
        config=_config_with_saved_voices(),
        chat_provider=provider,
        jobs_root=tmp_path / "jobs",
    )
    await _collect_events(orchestrator, message="Tìm giọng nữ")
    fn_resp = provider.calls[1]["messages"][-1]["parts"][0]["functionResponse"]["response"]
    assert fn_resp["note"] == "Chưa có GEMINI_API_KEY để tải catalog giọng."
    assert len(fn_resp["voices"]) == 1
    assert fn_resp["voices"][0]["id"] == "vi-vn-csagent-2"
    assert fn_resp["voices"][0]["saved"] is True

    # Test cap 25 items khi fetcher trả 40 giọng
    async def big_fetcher(*, gender=None, pitch=None):
        return [
            {
                "id": f"vi-vn-gen-{i}",
                "display_name": f"Voice {i}",
                "gender": "male",
                "pitch": "low",
            }
            for i in range(40)
        ]

    provider2 = FakeChatProvider(
        responses=[
            {"tool_calls": [{"name": "search_voice_catalog", "args": {"gender": "male"}}]},
            {"text": "Xong"},
        ]
    )
    orch2 = ChatOrchestrator(
        config=_config_with_saved_voices(),
        chat_provider=provider2,
        jobs_root=tmp_path / "jobs2",
        voice_catalog_fetcher=big_fetcher,
    )
    await _collect_events(orch2, message="Tìm giọng nam")
    resp2 = provider2.calls[1]["messages"][-1]["parts"][0]["functionResponse"]["response"]
    assert len(resp2["voices"]) == 25
    assert resp2["total_matched"] == 40


async def test_long_poem_over_32_lines_returns_error_and_warning(tmp_path):
    long_poem = "\n".join(f"Dòng thơ thứ {i} bình yên" for i in range(1, 35))
    provider = FakeChatProvider(
        responses=[
            {
                "tool_calls": [
                    {"name": "preview_poem_settings", "args": {"poem": long_poem}},
                    {
                        "name": "update_composer_form",
                        "args": {
                            "poem": long_poem,
                            "rhythm": "khong_ton_tai",
                            "mix_preset": "sai_mix",
                            "takes": 99,
                            "voice": "../bad-voice",
                        },
                    },
                ]
            },
            {"text": "Bài thơ dài 34 Dòng vượt trần 32 Dòng; bạn nên chọn trích đoạn 4–8 Dòng."},
        ]
    )
    orchestrator = ChatOrchestrator(
        config=_config_with_saved_voices(),
        chat_provider=provider,
        jobs_root=tmp_path / "jobs",
    )
    events = await _collect_events(orchestrator, message="Đọc giúp tôi bài này")
    assert events[-1]["event"] == "done"

    fn_parts = provider.calls[1]["messages"][-1]["parts"]
    preview_resp = fn_parts[0]["functionResponse"]["response"]
    assert preview_resp["ok"] is False
    assert "32 Dòng" in preview_resp["error"]

    update_resp = fn_parts[1]["functionResponse"]["response"]
    assert update_resp["ok"] is False
    assert any("32 Dòng" in w for w in update_resp["warnings"])
    assert len(update_resp["errors"]) == 4  # rhythm, mix_preset, takes, voice bị từ chối


async def test_post_render_job_actions_and_active_job_context(tmp_path):
    jobs_root = tmp_path / "jobs"
    job_id = "job-abcd1234"
    store = JobStore(jobs_root / job_id)
    store.create(
        job_id=job_id,
        title="Tây Tiến",
        author="Quang Dũng",
        voice="vi-vn-csagent-2",
        rhythm="tu_nhien",
        mix_preset="san_khau",
        takes=[
            {
                "index": 0,
                "take_id": "t1",
                "selected": False,
                "score": {"total": 0.81},
                "hard_fail": False,
                "asr_status": "ok",
                "duration_s": 12.4,
            },
            {
                "index": 1,
                "take_id": "t2",
                "selected": True,
                "score": {"total": 0.89},
                "hard_fail": False,
                "asr_status": "ok",
                "duration_s": 11.9,
            },
        ],
        selected_take=1,
        selected_mode="auto",
        intro={"enabled": True, "text": "Dẫn cũ", "style": "warm", "audio": "intro.wav"},
        state="done",
    )

    provider = FakeChatProvider(
        responses=[
            {
                "tool_calls": [
                    {"name": "get_studio_context", "args": {}},
                    {
                        "name": "request_job_action_confirmation",
                        "args": {
                            "action": "select_take",
                            "take_index": 0,
                            "mix_preset": "thien_tram",
                            "summary": "Chọn Take 1 và remix với Preset Thiền trầm",
                        },
                    },
                ]
            },
            {"text": "Mình đã tạo thẻ xác nhận Chọn Take 1 & Remix."},
        ]
    )
    orchestrator = ChatOrchestrator(
        config=_config_with_saved_voices(),
        chat_provider=provider,
        jobs_root=jobs_root,
    )
    events = await _collect_events(
        orchestrator,
        message="Take 2 hơi nhanh, chọn Take 1 và đổi mix sang Thiền trầm",
        job_id=job_id,
    )

    ctx_resp = provider.calls[1]["messages"][-1]["parts"][0]["functionResponse"]["response"]
    assert ctx_resp["active_job"]["job_id"] == job_id
    assert len(ctx_resp["active_job"]["takes"]) == 2

    conf_ev = next(e for e in events if e["event"] == "confirmation")
    conf = conf_ev["data"]["confirmation"]
    assert conf["kind"] == "select_take"
    assert conf["payload"] == {
        "job_id": job_id,
        "take_index": 0,
        "mix_preset": "thien_tram",
    }

    # Test remix & retry_intro + invalid take_index
    provider2 = FakeChatProvider(
        responses=[
            {
                "tool_calls": [
                    {
                        "name": "request_job_action_confirmation",
                        "args": {"action": "select_take", "take_index": 9, "summary": "Bad take"},
                    },
                    {
                        "name": "request_job_action_confirmation",
                        "args": {
                            "action": "retry_intro",
                            "intro_text": "Lời dẫn mới sâu lắng hơn.",
                            "intro_style": "warm reflective tone",
                            "summary": "Tạo lại Dẫn thơ mới",
                        },
                    },
                ]
            },
            {"text": "Đã tạo xác nhận tạo lại Dẫn thơ."},
        ]
    )
    orch2 = ChatOrchestrator(
        config=_config_with_saved_voices(),
        chat_provider=provider2,
        jobs_root=jobs_root,
    )
    events2 = await _collect_events(orch2, message="Sửa lại dẫn thơ", job_id=job_id)
    parts2 = provider2.calls[1]["messages"][-1]["parts"]
    assert parts2[0]["functionResponse"]["response"]["ok"] is False
    conf2 = next(e for e in events2 if e["event"] == "confirmation")["data"]["confirmation"]
    assert conf2["kind"] == "retry_intro"
    assert conf2["payload"]["intro_text"] == "Lời dẫn mới sâu lắng hơn."


async def test_max_tool_rounds_guard_and_provider_error(tmp_path):
    assert MAX_TOOL_ROUNDS == 12
    loop_provider = FakeChatProvider(
        tool_calls=[{"name": "get_studio_context", "args": {}}],
        text="",
    )
    orchestrator = ChatOrchestrator(
        config=_config_with_saved_voices(),
        chat_provider=loop_provider,
        jobs_root=tmp_path / "jobs",
    )
    assert orchestrator.max_tool_rounds == 12
    events = await _collect_events(orchestrator, message="Kiểm tra giúp")
    # 12 vòng gọi tool + 1 lượt tổng hợp cuối không kèm tools
    assert len(loop_provider.calls) == MAX_TOOL_ROUNDS + 1
    assert all(
        c["tools"] == CHAT_FUNCTION_DECLARATIONS
        for c in loop_provider.calls[:MAX_TOOL_ROUNDS]
    )
    assert loop_provider.calls[-1]["tools"] is None
    # Loop safety: lượt tổng hợp cuối không thực thi thêm tool dù provider vẫn trả tool_calls
    tool_done_events = [
        e for e in events if e["event"] == "tool_status" and e["data"]["status"] == "done"
    ]
    assert len(tool_done_events) == MAX_TOOL_ROUNDS
    assert events[-1]["event"] == "done"
    assert "giới hạn" in events[-1]["data"]["text"]
    assert f"{MAX_TOOL_ROUNDS} vòng công cụ" in events[-1]["data"]["text"]

    failing_provider = FakeChatProvider(
        fail_on={1: ProviderHTTPError(429, "quota exceeded", "quota exceeded")}
    )
    orch_err = ChatOrchestrator(
        config=_config_with_saved_voices(),
        chat_provider=failing_provider,
        jobs_root=tmp_path / "jobs2",
    )
    err_events = await _collect_events(orch_err, message="Xin chào")
    assert [e["event"] for e in err_events] == ["session", "error"]
    assert err_events[1]["data"]["code"] == "provider_429"


async def test_multi_step_over_five_tool_rounds_succeeds_under_default_12(tmp_path):
    """Luồng 6 vòng gọi tool tuần tự hoàn tất tự nhiên dưới mặc định 12 vòng mà không chạm trần."""
    responses = [
        {"tool_calls": [{"name": "get_studio_context", "args": {}}], "text": ""}
        for _ in range(6)
    ] + [
        {"text": "Đã hoàn tất cả 6 bước chuẩn bị cấu hình cho bài thơ của bạn."}
    ]
    provider = FakeChatProvider(responses=responses)
    orchestrator = ChatOrchestrator(
        config=_config_with_saved_voices(),
        chat_provider=provider,
        jobs_root=tmp_path / "jobs",
    )
    events = await _collect_events(orchestrator, message="Chuẩn bị bài thơ nhiều bước")
    assert len(provider.calls) == 7
    assert all(c["tools"] == CHAT_FUNCTION_DECLARATIONS for c in provider.calls)
    done = events[-1]["data"]
    assert done["text"] == "Đã hoàn tất cả 6 bước chuẩn bị cấu hình cho bài thơ của bạn."
    assert "giới hạn" not in done["text"]


async def test_final_toolless_synthesis_when_hitting_max_tool_rounds(tmp_path):
    """Khi vòng công cụ cuối vẫn gọi tool, thực hiện 1 lượt gọi không truyền tools để tổng hợp phản hồi."""
    provider = FakeChatProvider(
        responses=[
            {
                "tool_calls": [{"name": "get_studio_context", "args": {}}],
                "text": "",
                "cost_usd": 0.0001,
                "input_tokens": 50,
                "output_tokens": 10,
            },
            {
                "tool_calls": [{"name": "get_studio_context", "args": {}}],
                "text": "",
                "cost_usd": 0.0001,
                "input_tokens": 60,
                "output_tokens": 12,
            },
            {
                "tool_calls": [{"name": "get_studio_context", "args": {}}],
                "text": "",
                "cost_usd": 0.0001,
                "input_tokens": 70,
                "output_tokens": 14,
            },
            {
                "chunks": ["Mình đã kiểm tra ngữ cảnh studio xong. ", "Bạn muốn chọn giọng nào tiếp?"],
                # Dù provider trả kèm tool_call lạc ở lượt tổng hợp, không được thực thi thêm tool
                "tool_calls": [{"name": "get_studio_context", "args": {}}],
                "cost_usd": 0.0002,
                "input_tokens": 90,
                "output_tokens": 25,
            },
        ]
    )
    cfg = _config_with_saved_voices()
    cfg.chat_max_tool_rounds = 3
    jobs_root = tmp_path / "jobs"
    orchestrator = ChatOrchestrator(
        config=cfg,
        chat_provider=provider,
        jobs_root=jobs_root,
    )
    assert orchestrator.max_tool_rounds == 3

    events = await _collect_events(
        orchestrator,
        message="Kiểm tra toàn bộ cài đặt",
        session_id="chat-synth01",
    )
    assert len(provider.calls) == 4
    assert all(c["tools"] == CHAT_FUNCTION_DECLARATIONS for c in provider.calls[:3])
    assert provider.calls[3]["tools"] is None

    tool_done_events = [
        e for e in events if e["event"] == "tool_status" and e["data"]["status"] == "done"
    ]
    assert len(tool_done_events) == 3

    done = events[-1]["data"]
    assert done["text"] == "Mình đã kiểm tra ngữ cảnh studio xong. Bạn muốn chọn giọng nào tiếp?"
    assert "giới hạn" not in done["text"]
    assert done["usage"] == {"input_tokens": 270, "output_tokens": 61}
    assert done["cost_usd"] == pytest.approx(0.0005)

    doc = ChatStore(jobs_root).load_session("chat-synth01")
    last_content = doc["messages"][1]["gemini_contents"][-1]
    assert last_content["role"] == "model"
    assert all("functionCall" not in p for p in last_content["parts"])
    assert last_content["parts"][-1]["text"] == done["text"]


async def test_final_toolless_synthesis_empty_after_interim_text_appends_fallback(tmp_path):
    """Nếu vòng trước đã stream text tạm nhưng lượt tổng hợp cuối rỗng text, vẫn phát fallback."""
    provider = FakeChatProvider(
        responses=[
            {
                "text": "Đang kiểm tra ngữ cảnh...",
                "tool_calls": [{"name": "get_studio_context", "args": {}}],
            },
            {
                "text": "",
                "tool_calls": [{"name": "get_studio_context", "args": {}}],
            },
            {
                "text": "",
            },
        ]
    )
    orchestrator = ChatOrchestrator(
        config=_config_with_saved_voices(),
        chat_provider=provider,
        jobs_root=tmp_path / "jobs",
        max_tool_rounds=2,
    )
    events = await _collect_events(orchestrator, message="Kiểm tra")
    assert len(provider.calls) == 3
    assert provider.calls[-1]["tools"] is None
    done_text = events[-1]["data"]["text"]
    assert done_text.startswith("Đang kiểm tra ngữ cảnh...")
    assert "Đã đạt giới hạn 2 vòng công cụ" in done_text


def test_chat_max_tool_rounds_config_precedence_and_validation(tmp_path, monkeypatch):
    monkeypatch.delenv("CHAT_MAX_TOOL_ROUNDS", raising=False)

    # 1. Mặc định 12 khi không có cả env lẫn gemini.chat.max_tool_rounds trong YAML
    minimal_yaml = tmp_path / "minimal.yaml"
    minimal_yaml.write_text("gemini:\n  chat:\n    model: gemini-3.5-flash\n", encoding="utf-8")
    cfg_default = Config.load(env_path=tmp_path / "missing.env", providers_path=minimal_yaml)
    assert cfg_default.chat_max_tool_rounds == 12

    # 2. Đọc từ presets/providers.yaml mặc định của repo -> 12
    cfg_repo = Config.load(env_path=tmp_path / "missing.env")
    assert cfg_repo.chat_max_tool_rounds == 12

    # 3. Đọc từ gemini.chat.max_tool_rounds trong YAML
    custom_yaml = tmp_path / "providers.yaml"
    custom_yaml.write_text(
        "gemini:\n  chat:\n    model: gemini-3.5-flash\n    max_tool_rounds: 9\n",
        encoding="utf-8",
    )
    cfg_yaml = Config.load(env_path=tmp_path / "missing.env", providers_path=custom_yaml)
    assert cfg_yaml.chat_max_tool_rounds == 9

    # 4. .env CHAT_MAX_TOOL_ROUNDS override YAML
    env_file = tmp_path / ".env"
    env_file.write_text("CHAT_MAX_TOOL_ROUNDS=15\n", encoding="utf-8")
    cfg_dotenv = Config.load(env_path=env_file, providers_path=custom_yaml)
    assert cfg_dotenv.chat_max_tool_rounds == 15

    # 5. Biến môi trường thật (os.environ) override .env và YAML
    monkeypatch.setenv("CHAT_MAX_TOOL_ROUNDS", "20")
    cfg_env = Config.load(env_path=env_file, providers_path=custom_yaml)
    assert cfg_env.chat_max_tool_rounds == 20

    # 6. Kiểm tra giá trị không hợp lệ (< 1, không phải số nguyên, bool)
    for bad_env in ("0", "-3", "abc", "1.5"):
        monkeypatch.setenv("CHAT_MAX_TOOL_ROUNDS", bad_env)
        with pytest.raises(ValueError):
            Config.load(env_path=tmp_path / "missing.env", providers_path=custom_yaml)
    monkeypatch.delenv("CHAT_MAX_TOOL_ROUNDS", raising=False)

    for bad_yaml_val in ("0", "-2", "false", "true", "3.5", '"nope"'):
        bad_yaml = tmp_path / "bad.yaml"
        bad_yaml.write_text(
            f"gemini:\n  chat:\n    max_tool_rounds: {bad_yaml_val}\n",
            encoding="utf-8",
        )
        with pytest.raises(ValueError):
            Config.load(env_path=tmp_path / "missing.env", providers_path=bad_yaml)

    with pytest.raises(ValueError):
        Config(chat_max_tool_rounds=0)
    with pytest.raises(ValueError):
        Config(chat_max_tool_rounds=-1)
    with pytest.raises(ValueError):
        Config(chat_max_tool_rounds=False)  # type: ignore[arg-type]

    # 7. ChatOrchestrator tương thích ngược và kiểm tra max_tool_rounds >= 1
    orch_from_cfg = ChatOrchestrator(
        config=Config(chat_max_tool_rounds=7),
        chat_provider=FakeChatProvider(),
        jobs_root=tmp_path / "jobs-cfg",
    )
    assert orch_from_cfg.max_tool_rounds == 7

    orch_override = ChatOrchestrator(
        config=Config(chat_max_tool_rounds=7),
        chat_provider=FakeChatProvider(),
        jobs_root=tmp_path / "jobs-override",
        max_tool_rounds=4,
    )
    assert orch_override.max_tool_rounds == 4

    with pytest.raises(ValueError):
        ChatOrchestrator(
            config=Config(),
            chat_provider=FakeChatProvider(),
            jobs_root=tmp_path / "jobs-bad",
            max_tool_rounds=0,
        )


async def test_orchestrator_preserves_thought_signature_across_tool_rounds(tmp_path):
    """Gemini thinking models require thoughtSignature preserved verbatim on functionCall parts."""

    class ThoughtSigChatProvider(ChatProvider):
        def __init__(self):
            self.name = "gemini"
            self.model = "gemini-3.5-flash"
            self.capabilities = FakeChatProvider().capabilities
            self.calls = []

        async def stream_chat(
            self,
            messages,
            *,
            system_instruction=None,
            tools=None,
            **options,
        ):
            self.calls.append(messages)
            if len(self.calls) == 1:
                raw_part = {
                    "functionCall": {
                        "id": "fc-ctx",
                        "name": "get_studio_context",
                        "args": {},
                    },
                    "thoughtSignature": "opaque-sig-xyz",
                }
                yield ChatStreamChunk(
                    delta_text="",
                    tool_calls=[
                        ChatToolCall(
                            id="fc-ctx",
                            name="get_studio_context",
                            arguments={},
                            thought_signature="opaque-sig-xyz",
                            raw_part=raw_part,
                        )
                    ],
                    model_parts=[
                        {"thought": True, "text": "hidden thought"},
                        raw_part,
                    ],
                    usage={"promptTokenCount": 40, "candidatesTokenCount": 10},
                )
            else:
                yield ChatStreamChunk(
                    delta_text="Đã kiểm tra ngữ cảnh xong.",
                    model_parts=[{"text": "Đã kiểm tra ngữ cảnh xong."}],
                    usage={"promptTokenCount": 80, "candidatesTokenCount": 8},
                    finish_reason="STOP",
                )

    provider = ThoughtSigChatProvider()
    jobs_root = tmp_path / "jobs"
    orchestrator = ChatOrchestrator(
        config=_config_with_saved_voices(),
        chat_provider=provider,
        jobs_root=jobs_root,
    )
    events = await _collect_events(
        orchestrator, message="Kiểm tra giúp", session_id="chat-sig01"
    )
    done = next(e for e in events if e["event"] == "done")["data"]
    assert done["text"] == "Đã kiểm tra ngữ cảnh xong."

    round2_msgs = provider.calls[1]
    assert round2_msgs[1] == {
        "role": "model",
        "parts": [
            {"thought": True, "text": "hidden thought"},
            {
                "functionCall": {
                    "id": "fc-ctx",
                    "name": "get_studio_context",
                    "args": {},
                },
                "thoughtSignature": "opaque-sig-xyz",
            },
        ],
    }
    assert round2_msgs[2]["parts"][0]["functionResponse"]["id"] == "fc-ctx"

    doc = ChatStore(jobs_root).load_session("chat-sig01")
    saved_model_parts = doc["messages"][1]["gemini_contents"][0]["parts"]
    assert saved_model_parts[1]["thoughtSignature"] == "opaque-sig-xyz"
