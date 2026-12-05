import hashlib

from fastapi.testclient import TestClient

import main


def test_app_update_latest_requires_admin_token(monkeypatch):
    token = "update-admin-token-" + ("x" * 40)
    monkeypatch.setenv("APP_CONFIG_TOKEN", token)
    monkeypatch.setattr(main, "_get_latest_android_release", lambda: {
        "version_code": 86,
        "version_name": "1.34.23",
        "release_notes": "Release notes",
        "asset": {"size": 1234567},
        "sha256": "a" * 64,
        "release": {"published_at": "2026-12-05T00:00:00Z"},
    })
    client = TestClient(main.app)

    denied = client.get("/app-update/latest")
    assert denied.status_code == 403

    allowed = client.get("/app-update/latest", headers={"X-Admin-Token": token})
    assert allowed.status_code == 200
    assert allowed.json()["version_code"] == 86
    assert allowed.json()["sha256"] == "a" * 64


def test_app_update_download_verifies_published_sha256(monkeypatch):
    token = "update-admin-token-" + ("y" * 40)
    monkeypatch.setenv("APP_CONFIG_TOKEN", token)
    apk = b"PK" + (b"test-apk-payload" * 80000)
    digest = hashlib.sha256(apk).hexdigest()
    monkeypatch.setattr(main, "_get_latest_android_release", lambda: {
        "asset": {"url": "https://api.github.com/repos/example/repo/releases/assets/1", "size": len(apk)},
        "sha256": digest,
    })

    class FakeResponse:
        content = apk

        def raise_for_status(self):
            return None

    monkeypatch.setattr(main.httpx, "get", lambda *args, **kwargs: FakeResponse())
    client = TestClient(main.app)
    response = client.get("/app-update/download", headers={"X-Admin-Token": token})

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/vnd.android.package-archive"
    assert response.content == apk
