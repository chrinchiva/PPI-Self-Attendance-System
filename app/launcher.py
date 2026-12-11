"""Installed-app entry point: web dashboard + Telegram bot in ONE program, with a system-tray icon.
Double-click the shortcut -> browser opens at http://127.0.0.1:8000. Closing the browser does not stop it;
use the tray icon -> Quit."""
import asyncio
import logging
import os
import socket
import sys
import threading
import time
import webbrowser

from . import paths

paths.ensure_home()
if sys.stdout is None:  # windowed build: no console
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")

from .config import config  # noqa: E402
from .logging_setup import setup as setup_logging  # noqa: E402
from .version import VERSION  # noqa: E402

HEADLESS = os.getenv("PPI_HEADLESS") == "1"  # Docker / NAS: no browser, no tray, listen on the network
HOST = os.getenv("HOST", "0.0.0.0" if HEADLESS else "127.0.0.1")
PORT = int(os.getenv("PORT", "8000"))
URL = f"http://127.0.0.1:{PORT}"
log = logging.getLogger("ppi.launcher")
_stop = threading.Event()


def port_in_use() -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def run_web():
    import uvicorn
    from .web.main import app
    server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=PORT, log_config=None))
    server.install_signal_handlers = lambda: None
    server.run()


def run_bot():
    """Keeps trying: waits for a token to be entered in Settings, retries after network errors."""
    from .bot import main as botmain
    while not _stop.is_set():
        try:
            asyncio.run(botmain.run(handle_signals=False))
        except botmain.NoToken:
            _stop.wait(10)
        except Exception:
            log.exception("bot stopped, retrying in 30 s")
            _stop.wait(30)


def wait_ready(timeout=40) -> bool:
    t = time.time()
    while time.time() - t < timeout:
        if port_in_use():
            return True
        time.sleep(0.3)
    return False


def tray():
    try:
        import pystray
        from PIL import Image
    except Exception:
        return False
    icon_path = paths.resource("app", "web", "static", "logo.png")
    img = Image.open(icon_path)

    def quit_(icon, item):
        _stop.set()
        icon.stop()

    def open_data(icon, item):
        if hasattr(os, "startfile"):
            os.startfile(str(paths.DATA_DIR))  # type: ignore[attr-defined]

    menu = pystray.Menu(
        pystray.MenuItem("Open dashboard", lambda i, it: webbrowser.open(URL), default=True),
        pystray.MenuItem("Check for updates", lambda i, it: webbrowser.open(URL + "/settings#about")),
        pystray.MenuItem("Open data folder", open_data),
        pystray.MenuItem(f"PPI Attendance {VERSION}", None, enabled=False),
        pystray.MenuItem("Quit", quit_))
    pystray.Icon("ppi-attendance", img, f"PPI Attendance {VERSION}", menu).run()
    return True


def main():
    setup_logging("app")
    if port_in_use():  # already running -> just open it
        if not HEADLESS:
            webbrowser.open(URL)
        return
    log.info("PPI Attendance %s starting, data in %s", VERSION, paths.DATA_ROOT)
    threading.Thread(target=run_web, daemon=True, name="web").start()
    threading.Thread(target=run_bot, daemon=True, name="bot").start()
    if HEADLESS:
        _stop.wait()
        return
    if wait_ready():
        webbrowser.open(URL)
    if not tray():
        _stop.wait()
    os._exit(0)  # stop daemon threads immediately


if __name__ == "__main__":
    main()
