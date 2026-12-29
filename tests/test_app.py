from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health():
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_api_does_not_serve_frontend():
    for path in ("/", "/index.html", "/speculix.svg"):
        assert client.get(path).status_code == 404
