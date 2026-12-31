"""WebDAV backup copy: a real server must work, a web page must never be reported as OK."""
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.services import backup


@pytest.fixture()
def server():
    class H(BaseHTTPRequestHandler):
        mode, files, hits = "dav", {}, []

        def _send(self, code, body=b"", ctype="application/octet-stream", **extra):
            self.send_response(code)
            for k, v in {"Content-Type": ctype, "Content-Length": str(len(body)), **extra}.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def do_PUT(self):
            data = self.rfile.read(int(self.headers["Content-Length"]))
            self.hits.append(self.path)
            if self.mode == "page":
                return self._send(200, b"<html>share</html>", "text/html")
            if self.mode == "redirect":
                return self._send(302, Location="/login")
            if self.mode.isdigit():
                return self._send(int(self.mode))
            if self.mode == "dav":
                self.files[self.path] = data
            self._send(201)

        def do_GET(self):
            self._send(200, self.files[self.path]) if self.path in self.files else self._send(404)

        def log_message(self, *a):
            pass
    H.files, H.hits = {}, []
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    H.url = f"http://127.0.0.1:{srv.server_port}/home/PPI_Attendance%20backup"
    yield H
    srv.shutdown()
    srv.server_close()


@pytest.fixture()
def src(tmp_path):
    p = tmp_path / "ppi_test.zip"
    p.write_bytes(b"PK" + b"x" * 5000)
    return str(p)


def test_real_webdav_is_ok_and_verified(server, src):
    assert backup._push_webdav(src, server.url, "u", verify=True) == (True, "uploaded")
    assert list(server.files) == ["/home/PPI_Attendance%20backup/ppi_test.zip"]


@pytest.mark.parametrize("mode,word", [("page", "web page"), ("redirect", "redirects"), ("401", "password"),
                                       ("409", "folder not found"), ("413", "large"), ("lost", "read back")])
def test_not_saved_is_never_ok(server, src, mode, word):
    server.mode = mode
    ok, msg = backup._push_webdav(src, server.url, "u", verify=True)
    assert not ok and word in msg


@pytest.mark.parametrize("url", ["http://gofile.me/abc/def", "https://gofile-1.sg3.quickconnect.to/sharing/x",
                                 "https://name.quickconnect.to", "http://192.168.1.5:5000/sharing/x"])
def test_share_links_refused_without_sending_anything(monkeypatch, src, url):
    monkeypatch.setattr(backup.httpx, "put", lambda *a, **k: pytest.fail("password must not be sent to a share link"))
    ok, msg = backup._push_webdav(src, url, "u")
    assert not ok and "share" in msg
