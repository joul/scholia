"""Start Scholia:  python -m scholia  [--port 8787] [--browser | --no-browser]"""
import argparse
import os
import threading
import webbrowser


def main():
    ap = argparse.ArgumentParser(description="Scholia: local academic research assistant")
    ap.add_argument("--port", type=int, default=int(os.environ.get("SCHOLIA_PORT", "8787")))
    ap.add_argument("--browser", action="store_true", help="Use your web browser instead of the app window")
    ap.add_argument("--no-browser", action="store_true", help="Headless: start the server only (used by tests)")
    a = ap.parse_args()
    url = f"http://127.0.0.1:{a.port}"          # fixed host: Scholia is never reachable from other machines
    if not a.browser and not a.no_browser:
        try:
            import webview  # noqa: F401
        except ImportError:
            print("pywebview is not installed; falling back to the browser (pip install pywebview).")
        else:
            from . import netguard
            netguard.install()
            print("Scholia starting in its own window (close the window to stop)")
            from . import window
            return window.run(a.port)
    if not a.no_browser:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    print(f"Scholia running at {url}  (Ctrl+C to stop)")
    from . import netguard
    netguard.install()
    import uvicorn
    uvicorn.run("scholia.app:app", host="127.0.0.1", port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
