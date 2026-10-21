"""FastAPI 演示服务。ticket 01 只提供健康检查和 SSE 心跳。"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from habit_agent.heartbeat import heartbeat_stream
from habit_agent.settings import Settings


def create_app(settings: Settings | None = None) -> FastAPI:
    app = FastAPI(title="HabitAgent", version="0.0.0")
    app.state.settings = settings or Settings()

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/events")
    def events() -> StreamingResponse:
        """SSE 事件流。ticket 01 只推心跳，后续 ticket 接入事件总线。"""
        interval = app.state.settings.heartbeat_interval_seconds
        return StreamingResponse(
            heartbeat_stream(interval),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    return app


app = create_app()
