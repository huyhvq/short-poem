"""Tests phục vụ Console UI tĩnh (ticket #10)."""
from __future__ import annotations

from fastapi.testclient import TestClient

from pipeline.api import create_app
from pipeline.config import Config
from pipeline.fakes import FakeASRProvider, FakeTextProvider, FakeTTSProvider


def _make_client(tmp_path) -> TestClient:
    app = create_app(
        config=Config(),
        tts_provider=FakeTTSProvider(),
        asr_provider=FakeASRProvider(),
        text_provider=FakeTextProvider(),
        jobs_root=tmp_path / "jobs",
        cache_root=tmp_path / "cache",
        start_worker=False,
    )
    return TestClient(app)


def test_root_serves_console_html(tmp_path):
    with _make_client(tmp_path) as client:
        response = client.get("/")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    html = response.text

    # Zero build step, zero CDN, ES module entry + stylesheet
    assert "/static/styles.css" in html
    assert "/static/app.js" in html
    assert 'type="module"' in html
    assert "cdn." not in html.lower()
    assert "unpkg.com" not in html.lower()
    assert "jsdelivr" not in html.lower()

    # 3-column layout & core form / mount containers
    for expected_id in (
        'id="poem-input"',
        'id="title-input"',
        'id="author-input"',
        'id="voice-select"',
        'id="style-input"',
        'id="rhythm-select"',
        'id="mix-preset-select"',
        'id="takes-input"',
        'id="intro-enabled"',
        'id="intro-text"',
        'id="intro-style-input"',
        'id="suggest-intro-btn"',
        'id="intro-audio-row"',
        'id="intro-regenerate-row"',
        'id="regenerate-intro-btn"',
        'id="intro-audio-player"',
        'id="intro-audio-download"',
        'id="intro-audio-replace-btn"',
        'id="intro-audio-replace-input"',
        'id="preview-btn"',
        'id="render-btn"',
        'id="health-banner"',
        'id="preview-panel"',
        'id="progress-panel"',
        'id="takes-controls"',
        'id="takes-grid"',
        'id="final-player"',
        'id="download-raw-intro"',
        'id="download-raw-take"',
        'id="download-raw-take-label"',
        'id="cost-panel"',
        'id="errors-panel"',
        'id="recent-panel"',
        'id="chat-drawer-btn"',
        'id="chat-drawer"',
        'id="chat-messages"',
        'id="chat-input"',
    ):
        assert expected_id in html, f"Thiếu element {expected_id} trong index.html"


def test_static_assets_served(tmp_path):
    with _make_client(tmp_path) as client:
        css = client.get("/static/styles.css")
        js_files = [
            client.get(f"/static/{name}")
            for name in (
                "api.js",
                "core.js",
                "chat_core.js",
                "chat.js",
                "app.js",
                "waveform.js",
                "takes.js",
                "recent.js",
            )
        ]

    assert css.status_code == 200
    assert "text/css" in css.headers["content-type"]

    for resp in js_files:
        assert resp.status_code == 200
        assert "javascript" in resp.headers["content-type"]


def test_api_endpoints_remain_intact_with_ui_mounted(tmp_path):
    with _make_client(tmp_path) as client:
        health = client.get("/api/health")
        presets = client.get("/api/presets")

    assert health.status_code == 200
    assert presets.status_code == 200
