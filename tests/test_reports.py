import pytest
from fastapi.testclient import TestClient

from app.main import app

student = dict(name="Asha", roll="001", grade="8", scores=[0, 100, 45, 60, 90, 35, 10], next_step="")
batch = dict(event="Sports Day", source="CSV", style="minimal",
             students=[student, dict(student, name="Ravi", roll="002")])


def test_history(tmp_path, monkeypatch):
    monkeypatch.setenv("SPECULIX_DB", str(tmp_path / "test.db"))
    with TestClient(app) as client:
        response = client.post("/api/reports", json=batch)
        assert response.status_code == 201
        url = "/api/reports/" + str(response.json()["id"])
    with TestClient(app) as client:
        saved = client.get(url).json()
        assert all(saved[k] == v for k, v in batch.items())
        for q in ["002", "ravi", "Sports"]:
            data = client.get("/api/reports", params={"q": q}).json()
            assert data["reports"] == data["items"][0]["size"] == 2
        assert client.get("/api/reports?q=missing").json()["total"] == 0
        assert client.delete(url).status_code == 204
        assert client.get(url).status_code == 404
        assert client.get("/api/reports").json()["reports"] == 0


@pytest.mark.parametrize("scores", [[0]*6, [101]*7, [-1]*7, [True]*7])
def test_invalid_batch(tmp_path, monkeypatch, scores):
    monkeypatch.setenv("SPECULIX_DB", str(tmp_path / "test.db"))
    with TestClient(app) as client:
        invalid = dict(batch, students=[student, dict(student, scores=scores)])
        assert client.post("/api/reports", json=invalid).status_code == 422
        assert client.get("/api/reports").json()["total"] == 0
