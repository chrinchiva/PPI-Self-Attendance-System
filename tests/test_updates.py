import io
import httpx
from app.services import updates as upd
from tests.test_web import client  # noqa: F401


def test_version_compare():
    assert upd.parse("v3.10.0") > upd.parse("3.9.9")
    assert upd.parse("v3.2.0") == upd.parse("3.2.0")
    assert not upd.parse("v3.2.0") > upd.parse("3.2.0")


def fake_get(status, payload):
    def f(url, **kw):
        return httpx.Response(status, json=payload, request=httpx.Request("GET", url))
    return f


def test_fetch_newer_and_errors(monkeypatch):
    rel = {"tag_name": "v9.0.0", "html_url": "https://github.com/o/r/releases/tag/v9.0.0", "body": "notes",
           "published_at": "2030-01-01T00:00:00Z",
           "assets": [{"name": "PPI-Attendance-Setup-9.0.0.exe", "browser_download_url": "https://x/y.exe", "size": 52428800}]}
    monkeypatch.setattr(httpx, "get", fake_get(200, rel))
    r = upd.fetch("o/r", "3.2.0")
    assert r["ok"] and r["newer"] and r["asset_url"].endswith(".exe") and r["asset_mb"] == 50.0
    assert upd.fetch("o/r", "9.0.0")["newer"] is False
    monkeypatch.setattr(httpx, "get", fake_get(404, {}))
    assert "No release" in upd.fetch("o/r")["error"]
    assert "owner/name" in upd.fetch("not a repo")["error"]

    def boom(*a, **k):
        raise httpx.ConnectError("offline")
    monkeypatch.setattr(httpx, "get", boom)
    assert "No internet" in upd.fetch("o/r")["error"]


def test_settings_about_logo_token(client, monkeypatch, tmp_path):
    from app import paths
    monkeypatch.setattr(paths, "BRAND_DIR", tmp_path / "brand")
    monkeypatch.setattr(paths, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setenv("BOT_TOKEN", "")  # restored after the test
    assert "About & Updates" in client.get("/settings").text
    assert client.post("/settings/about", data={"repo": "https://github.com/me/ppi-attendance", "auto": "1"}).status_code == 303
    assert "me/ppi-attendance" in client.get("/settings").text
    # update check through the API (mocked GitHub)
    monkeypatch.setattr(httpx, "get", fake_get(200, {"tag_name": "v99.0.0", "assets": []}))
    j = client.post("/api/update/check").json()
    assert j["ok"] and j["newer"]
    assert client.get("/api/status").json()["update"] == {"newer": True, "latest": "99.0.0"}
    # logo: default svg, rejects non-image, accepts png
    assert client.get("/brand/logo").headers["content-type"].startswith("image/svg")
    client.post("/settings/logo", files={"file": ("x.png", io.BytesIO(b"<script>alert(1)</script>"), "image/png")})
    assert client.get("/brand/logo").headers["content-type"].startswith("image/svg")
    png = open("app/web/static/logo.png", "rb").read()
    client.post("/settings/logo", files={"file": ("x.png", io.BytesIO(png), "image/png")})
    assert client.get("/brand/logo").headers["content-type"] == "image/png"
    client.post("/settings/logo/reset")
    assert client.get("/brand/logo").headers["content-type"].startswith("image/svg")
    # bot token validation + write to .env, never echoed back
    client.post("/settings/bot-token", data={"token": "bad"})
    assert not (tmp_path / ".env").exists()
    tok = "123456789:" + "A" * 35
    client.post("/settings/bot-token", data={"token": tok})
    assert "BOT_TOKEN=" + tok in (tmp_path / ".env").read_text()
    assert tok not in client.get("/settings").text
    assert client.get("/favicon.ico").status_code == 200


def test_settings_in_nas_mode(client, monkeypatch):
    from app import paths
    monkeypatch.setattr(paths, "HEADLESS", True)
    client.post("/settings/about", data={"repo": "Me/PPI-Attendance", "auto": "1"})
    monkeypatch.setattr(httpx, "get", fake_get(200, {"tag_name": "v99.0.0", "assets": [{"name": "S.exe", "browser_download_url": "https://x/s.exe", "size": 1}]}))
    client.post("/api/update/check")
    page = client.get("/settings").text
    assert "Running on a NAS/server" in page and "ghcr.io/me/ppi-attendance:latest" in page and "Download installer" not in page
