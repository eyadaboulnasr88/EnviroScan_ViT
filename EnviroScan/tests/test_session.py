import json

import numpy as np
import pytest

from enviroscan import detector, session
from tests.test_core import ground, view


class FakeDetector:
    m = {"name": "fake", "conf": 0.1}

    def detect(self, frame, cm_px):          # one piece that stays put, float32 like the real one
        return np.float32([[300, 300, 330, 320, 0.8]])


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(session, "ROOT", tmp_path)
    monkeypatch.setattr(session, "get_detector", lambda _: FakeDetector())


def test_session_saves_counts_and_reviews(store):
    s = session.Session("video", "clip.mp4", "R2", 3.5, {"lat": 30, "lon": 31, "heading": 0})
    f = view(ground(), 1500, 1500)
    for i in range(12):
        json.dumps(s.process(f, i / 10, 0.7))
    s.close()
    d = session.load(s.id)
    assert d["stats"]["total"] == 1 and d["findings"][0]["size_cm"] == 21.0
    assert (session.ROOT / s.id / "annotated.mp4").stat().st_size > 1000
    assert (session.ROOT / s.id / "thumbs/1.jpg").exists()
    assert session.review(s.id, 1, "rejected")["total"] == 0
    assert session.load(s.id)["stats"]["rejected"] == 1
    assert session.review(s.id, 99, "rejected") is None
    assert session.delete(s.id) and session.load(s.id) is None


def test_ids_cannot_leave_the_folder(store):
    assert session.load("../../../etc/passwd") is None and not session.delete("..")
