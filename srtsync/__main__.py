import argparse
import logging

import uvicorn

from .engine import Engine
from .web import create_app


def main():
    ap = argparse.ArgumentParser(description="Time-align SRT camera feeds by embedded timecode and output NDI.")
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--sink", choices=["ndi", "test"], help="override output sink (test = no NDI, for checking)")
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--open", action="store_true", help="open the admin page in a browser once running")
    args = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    from .gstenv import find_ndi_runtime
    ndi = find_ndi_runtime()
    logging.getLogger("srtsync").info(
        "NDI runtime: %s", ndi or "not found (NDI output will fail; see README)")
    engine = Engine(args.config)
    if args.sink:
        engine.settings.sink = args.sink
    if args.open:
        import threading
        import webbrowser
        url = f"http://localhost:{args.port}"
        threading.Timer(1.5, webbrowser.open, (url,)).start()
    logging.getLogger("srtsync").info("Admin page: http://localhost:%d (Ctrl+C to stop)", args.port)
    uvicorn.run(create_app(engine), host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
