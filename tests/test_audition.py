from pipeline.audition import filter_candidates


def test_filter_candidates():
    voices = [
        {"id": "a", "gender": "female", "pitch": "low", "persona": "Narrator"},
        {"id": "b", "gender": "male", "pitch": "low", "persona": "Narrator"},
        {"id": "c", "gender": "female", "pitch": "high", "persona": "Narrator"},
        {"id": "d", "gender": "female", "pitch": "low", "persona": "Warm, Friendly"},
    ]
    # persona "Narrator" không tồn tại trong catalog vi-VN thật → chỉ lọc nữ + trầm.
    assert [v["id"] for v in filter_candidates(voices)] == ["a", "d"]
