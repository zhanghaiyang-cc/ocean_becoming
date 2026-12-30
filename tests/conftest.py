import pytest

from ocean.config import ROOT


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("OCEAN_CONFIG", str(ROOT / "config.yaml"))
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    for name in (
        "ADMIN_TOKEN",
        "VIEWER_TOKEN",
        "CREATOR_TOKEN",
        "MODEL_KEY",
        "SEARCH_KEY",
        "EMBEDDING_KEY",
    ):
        monkeypatch.delenv("OCEAN_" + name, raising=False)
