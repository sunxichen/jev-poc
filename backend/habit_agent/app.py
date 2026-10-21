"""FastAPI 演示服务：提交自由请求、SSE 事件流（含心跳）、忙碌时拒绝新请求。"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator, model_validator

from habit_agent.agent import Request
from habit_agent.demo_runtime import build_demo_runtime
from habit_agent.demo_service import BUSY_MESSAGES, Busy, DemoService, RuntimeUnavailable
from habit_agent.settings import Settings


class SubmitBody(BaseModel):
    text: str = Field(min_length=1)
    scenario: str | None = None
    """场景 id。与 `truth` 一起给出时，请求结束后判卷，判 pass 才会交给技能工坊。"""
    truth: Mapping[str, Any] | None = None

    @field_validator("text")
    @classmethod
    def _strip(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("请求不能为空")
        return value

    @model_validator(mode="after")
    def _truth_needs_scenario(self) -> SubmitBody:
        if self.truth is not None and self.scenario is None:
            raise ValueError("提供 truth 时必须同时给出 scenario")
        return self


def create_app(settings: Settings | None = None, service: DemoService | None = None) -> FastAPI:
    settings = settings or Settings()
    service = service or DemoService(lambda: build_demo_runtime(settings))

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        service.close()

    app = FastAPI(title="HabitAgent", version="0.0.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.service = service

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/requests", status_code=202, response_model=None)
    def submit(body: SubmitBody) -> dict[str, bool] | JSONResponse:
        request = Request(
            text=body.text,
            scenario=body.scenario,
            truth=dict(body.truth) if body.truth is not None else None,
        )
        try:
            service.submit(request)
        except Busy as busy:
            return JSONResponse(
                status_code=409,
                content={
                    "error": "busy",
                    "activity": busy.activity,
                    "message": BUSY_MESSAGES[busy.activity],
                },
            )
        except RuntimeUnavailable as exc:
            return JSONResponse(
                status_code=503, content={"error": "unavailable", "message": str(exc)}
            )
        return {"accepted": True}

    @app.get("/api/events")
    def events() -> StreamingResponse:
        """SSE：先补发历史事件，再实时推送；空闲时每隔一段时间发一次 heartbeat。"""
        return StreamingResponse(
            service.stream(settings.heartbeat_interval_seconds),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    return app


app = create_app()
