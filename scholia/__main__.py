"""Start Scholia:  python -m scholia  [--port 8787] [--no-browser]"""
import argparse
import os
import threading
import webbrowser


def main():
    ap = argparse.ArgumentParser(description="Scholia: local academic research assistant")
    ap.add_argument("--port", type=int, default=int(os.environ.get("SCHOLIA_PORT", "8787")))
    ap.add_argument("--no-browser", action="store_true", help="Start the server only (used by tests)")
    a = ap.parse_args()
    url = f"http://127.0.0.1:{a.port}"          # fixed host: Scholia is never reachable from other machines
    if not a.no_browser:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    print(f"Scholia running at {url}  (Ctrl+C to stop)")
    import uvicorn
    uvicorn.run("scholia.app:app", host="127.0.0.1", port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
