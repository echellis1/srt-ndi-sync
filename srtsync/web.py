"""HTTP API + control page."""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response

from .engine import Engine

STATIC = Path(__file__).parent / "static"


def create_app(engine: Engine) -> FastAPI:
    app = FastAPI(title="SRT NDI Sync")

    @app.on_event("startup")
    def _start():
        engine.start()

    @app.on_event("shutdown")
    def _stop():
        engine.shutdown()

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/state")
    def state():
        return engine.state()

    @app.patch("/api/settings")
    def settings(changes: dict):
        engine.update_settings(changes)
        return engine.state()

    @app.post("/api/feeds")
    def add_feed(data: dict):
        try:
            return engine.add_feed(data)
        except (TypeError, ValueError) as e:
            raise HTTPException(400, str(e))

    @app.patch("/api/feeds/{feed_id}")
    def update_feed(feed_id: str, changes: dict):
        if feed_id not in engine.feeds:
            raise HTTPException(404)
        try:
            return engine.update_feed(feed_id, changes)
        except (TypeError, ValueError) as e:
            raise HTTPException(400, str(e))

    @app.get("/api/feeds/{feed_id}/preview.jpg")
    def preview(feed_id: str):
        feed = engine.feeds.get(feed_id)
        if feed is None:
            raise HTTPException(404)
        frame = feed.preview()
        if frame is None:
            return Response(status_code=204)
        jpeg, at = frame
        return Response(jpeg, media_type="image/jpeg",
                        headers={"Cache-Control": "no-store", "X-Frame-Time": f"{at:.3f}"})

    @app.delete("/api/feeds/{feed_id}")
    def remove_feed(feed_id: str):
        if feed_id not in engine.feeds:
            raise HTTPException(404)
        engine.remove_feed(feed_id)
        return {"ok": True}

    @app.post("/api/feeds/{feed_id}/resync")
    def resync(feed_id: str):
        if feed_id not in engine.feeds:
            raise HTTPException(404)
        engine.resync(feed_id)
        return {"ok": True}

    return app
