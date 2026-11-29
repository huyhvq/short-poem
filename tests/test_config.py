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
