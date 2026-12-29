import pytest


@pytest.fixture(autouse=True)
def isolated_report_folder(monkeypatch, tmp_path):
    monkeypatch.setenv("SPECULIX_REPORTS_DIR", str(tmp_path / "reports"))
