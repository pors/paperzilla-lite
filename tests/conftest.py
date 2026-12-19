import os

import pytest

from paperzilla_lite.config import Profile, Settings
from paperzilla_lite.store import Store


@pytest.fixture(autouse=True)
def offline_encoder(monkeypatch):
    """CI never downloads weights. Set LITE_MODEL_DIR to repeat with real MiniLM."""
    if not os.getenv("LITE_MODEL_DIR"):
        from paperzilla_lite import embeddings

        class Fake:
            def encode(self, texts):
                import numpy as np

                return [np.eye(1, embeddings.DIM, dtype="<f4") for _ in texts]

        monkeypatch.setattr(embeddings, "encoder", Fake)


@pytest.fixture
def store(tmp_path):
    return Store(
        Settings(
            tmp_path / "data",
            tmp_path / "work",
            "https://lite.example",
            "https://provider.test/v1",
            "reader",
            "only-in-tests",
        )
    )


@pytest.fixture
def profile():
    return Profile(
        interests=["How do coding assistants change maintenance over weeks?"],
        exclusions=["single task leaderboards"],
        brief="Two highlights then methods",
        subjects=["cs.AI", "cs.SE"],
        timezone="Europe/Athens",
    )


@pytest.fixture
def paper(store):
    key = "2612.12000v1"
    with store.db(True) as db:
        db.execute(
            """INSERT INTO papers VALUES(?,?,?,?,?,?,?,0)""",
            (
                key,
                "An evaluation",
                "Sample Author",
                "We measured multi-week maintenance.",
                "cs.SE",
                "2026-12-17",
                "2026-12-18",
            ),
        )
    return key
