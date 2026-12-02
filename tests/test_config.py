from pipeline.config import Config


def test_voice_id_falls_back_to_voices_selected():
    c = Config(tts_voice="", voices={"selected": "vi-vn-csagent-2"})
    assert c.voice_id() == "vi-vn-csagent-2"


def test_voice_id_env_wins():
    c = Config(tts_voice="override", voices={"selected": "x"})
    assert c.voice_id() == "override"


def test_tts_pricing_lite():
    providers = {
        "gemini": {
            "tts": {"pricing": {"output_usd_per_1m": 9.0}},
            "tts_lite": {"pricing": {"output_usd_per_1m": 6.0}},
        }
    }
    c = Config(tts_model="gemini-3.8-flash-lite-tts", providers=providers)
    assert c.tts_pricing()["output_usd_per_1m"] == 6.0


def test_tts_pricing_flash():
    providers = {
        "gemini": {
            "tts": {"pricing": {"output_usd_per_1m": 9.0}},
            "tts_lite": {"pricing": {"output_usd_per_1m": 6.0}},
        }
    }
    c = Config(tts_model="gemini-3.8-flash-tts", providers=providers)
    assert c.tts_pricing()["output_usd_per_1m"] == 9.0


def test_text_config_reads_providers_yaml_and_env_overrides(tmp_path):
    providers_path = tmp_path / "providers.yaml"
    providers_path.write_text(
        """
gemini:
  text:
    model: gemini-custom-text
    max_output_tokens: 1024
    temperature: 0.4
    pricing:
      input_usd_per_1m: 0.1
      output_usd_per_1m: 0.2
    models:
      gemini-override:
        pricing:
          input_usd_per_1m: 0.5
          output_usd_per_1m: 1.5
""".strip(),
        encoding="utf-8",
    )

    from_yaml = Config.load(
        env_path=tmp_path / "missing.env", providers_path=providers_path
    )
    assert from_yaml.text_model == "gemini-custom-text"
    assert from_yaml.text_max_output_tokens == 1024
    assert from_yaml.text_temperature == 0.4
    assert from_yaml.text_pricing()["output_usd_per_1m"] == 0.2

    env_path = tmp_path / ".env"
    env_path.write_text(
        "TEXT_MODEL=gemini-override\nTEXT_TEMPERATURE=0.2\nTEXT_MAX_OUTPUT_TOKENS=2048\n",
        encoding="utf-8",
    )
    from_env = Config.load(env_path=env_path, providers_path=providers_path)
    assert from_env.text_model == "gemini-override"
    assert from_env.text_temperature == 0.2
    assert from_env.text_max_output_tokens == 2048
    assert from_env.text_pricing()["output_usd_per_1m"] == 1.5


def test_tts_and_asr_models_read_from_providers_yaml(tmp_path, monkeypatch):
    monkeypatch.delenv("TTS_MODEL", raising=False)
    monkeypatch.delenv("ASR_MODEL", raising=False)
    providers_path = tmp_path / "providers.yaml"
    providers_path.write_text(
        """
gemini:
  tts:
    model: gemini-tts-from-yaml
  asr:
    model: gemini-asr-from-yaml
""".strip(),
        encoding="utf-8",
    )
    cfg = Config.load(env_path=tmp_path / "missing.env", providers_path=providers_path)
    assert cfg.tts_model == "gemini-tts-from-yaml"
    assert cfg.asr_model == "gemini-asr-from-yaml"


def test_style_sanitization_and_intro_style_derivation():
    from pipeline.constants import (
        DEFAULT_INTRO_STYLE,
        DEFAULT_STYLE,
        derive_intro_style,
        sanitize_style_prompt,
    )

    assert DEFAULT_STYLE == (
        "Lyrical Northern Hanoi female voice, deep warm tone, slow deliberate recitation, "
        "tender and solemn emotion, long pauses between lines, calm studio recording."
    )
    assert DEFAULT_INTRO_STYLE == derive_intro_style(DEFAULT_STYLE)
    assert "northern hanoi female voice" in DEFAULT_INTRO_STYLE.lower()
    assert "recitation" not in DEFAULT_INTRO_STYLE.lower()
    assert "literary narration" in DEFAULT_INTRO_STYLE.lower()
    assert derive_intro_style(None) == DEFAULT_INTRO_STYLE

    cleaned, warnings = sanitize_style_prompt(
        "Northern Hanoi female voice, 39-year-old, deep warm poetic recitation, long pauses between lines"
    )
    assert "northern" not in cleaned.lower()
    assert "hanoi" not in cleaned.lower()
    assert "female" not in cleaned.lower()
    assert "long pauses between lines" not in cleaned.lower()
    assert "deep warm poetic recitation" in cleaned.lower()
    assert len(cleaned.split()) <= 16
    assert warnings

    intro_style = derive_intro_style("calm, warm poetic recitation, unhurried pacing")
    assert "recitation" not in intro_style.lower()
    assert "narration" in intro_style.lower()
    assert "calm, warm" in intro_style.lower()
