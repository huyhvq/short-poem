"""ADR-0008: cùng một fixture chạy qua ít nhất hai adapter, cùng shape kết quả."""
import base64

import httpx
import pytest

from pipeline.asr import GeminiASRProvider
from pipeline.audio import pcm_to_wav_bytes
from pipeline.fakes import FakeASRProvider, FakeTTSProvider
from pipeline.tts import GeminiTTSProvider


async def _noop_sleep(_: float) -> None:
    return None


def _wav_b64(seconds: float = 0.2, sample_rate: int = 24000) -> str:
    pcm = bytes(int(seconds * sample_rate) * 2)
    return base64.b64encode(pcm_to_wav_bytes(pcm, sample_rate, 1, 2)).decode()


async def test_tts_adapters_return_same_shape():
    fixture = {"text": "Trăm năm", "voice": "vi-vn-csagent-2", "style": "slow"}
    fake = FakeTTSProvider(duration_s=0.2)
    fake_result = await fake.synthesize(**fixture)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"steps": [{"content": [{"type": "audio", "data": _wav_b64(0.2)}]}]}
        )

    gemini = GeminiTTSProvider(
        "test-key",
        pricing={"output_usd_per_1m": 9.0},
        transport=httpx.MockTransport(handler),
        sleep_fn=_noop_sleep,
    )
    gemini_result = await gemini.synthesize(**fixture)

    for result in (fake_result, gemini_result):
        assert result.format == "pcm"
        assert result.sample_rate == 24000
        assert result.channels == 1
        assert result.sampwidth == 2
        assert result.audio
        assert result.cost.source == "estimated-from-usage"
    assert fake_result.duration_s == pytest.approx(gemini_result.duration_s, abs=0.05)


async def test_asr_adapters_return_same_shape():
    pcm = bytes(24000 * 2)  # 1s
    fake = FakeASRProvider(transcript="trăm năm")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"steps": [{"content": [{"text": "trăm năm", "annotations": []}]}]},
        )

    gemini = GeminiASRProvider(
        "test-key",
        pricing={"input_usd_per_1m": 2.0},
        transport=httpx.MockTransport(handler),
        sleep_fn=_noop_sleep,
    )
    fake_result = await fake.transcribe(pcm, 24000)
    gemini_result = await gemini.transcribe(pcm, 24000)

    for result in (fake_result, gemini_result):
        assert isinstance(result.text, str)
        assert isinstance(result.words, list)
