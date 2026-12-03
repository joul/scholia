"""Native desktop window for Scholia (pywebview). The server still listens on 127.0.0.1 only."""
import socket
import sys
import threading
import time
from pathlib import Path

ICON = Path(__file__).resolve().parent.parent / "assets" / "Scholia.icns"


def free_port(preferred):
    for p in (preferred, 0):
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", p))
            return s.getsockname()[1]
        except OSError:
            continue
        finally:
            s.close()
    raise RuntimeError("No free local port")


def _brand_macos(title):
    """Dock name + icon (otherwise macOS shows the generic Python icon). Safe to fail."""
    if sys.platform != "darwin":
        return None
    try:
        from Foundation import NSBundle
        NSBundle.mainBundle().infoDictionary()["CFBundleName"] = title
    except Exception:
        pass

    def set_icon():
        try:
            from AppKit import NSApplication, NSImage
            img = NSImage.alloc().initWithContentsOfFile_(str(ICON))
            if img is not None:
                NSApplication.sharedApplication().setApplicationIconImage_(img)
        except Exception:
            pass

    def after_start():
        try:
            from PyObjCTools import AppHelper
            AppHelper.callAfter(set_icon)
        except Exception:
            pass
    return after_start


def run(port, title="Scholia"):
    import uvicorn
    import webview

    port = free_port(port)
    server = uvicorn.Server(uvicorn.Config("scholia.app:app", host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):                                   # wait until the server answers
        if server.started:
            break
        time.sleep(0.1)
    else:
        raise RuntimeError("Scholia server did not start")

    webview.settings["ALLOW_DOWNLOADS"] = True             # references / notes / matrix exports -> native save dialog
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = False   # never hand off to an external browser
    webview.create_window(title, f"http://127.0.0.1:{port}", width=1320, height=880, min_size=(980, 640),
                          text_select=True, confirm_close=False)
    try:
        webview.start(_brand_macos(title), private_mode=True)    # no cookies/cache kept by the web view
    finally:
        server.should_exit = True
        t.join(timeout=5)
