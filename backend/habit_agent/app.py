"""FastAPI 演示服务：自由请求、剧本下一步、反问回答、环境操作、开关、重置，以及 SSE
事件流（含心跳）。忙碌时拒绝新请求。"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator, model_validator

from habit_agent.agent import Request
from habit_agent.demo_runtime import build_demo_runtime, reset_demo_workdir
from habit_agent.demo_script import load_demo_script
from habit_agent.demo_service import (
    BUSY_MESSAGES,
    Busy,
    DemoService,
    NoPendingClarification,
    RuntimeUnavailable,
    ScriptFinished,
    UnknownEnvChange,
)
from habit_agent.settings import Settings
from habit_agent.skill_catalog import (
    UnknownSkill,
    UnknownVersion,
    list_skills,
    skill_diff,
    skill_history,
)


def _strip_required(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("内容不能为空")
    return value


class SubmitBody(BaseModel):
    text: str = Field(min_length=1)
    scenario: str | None = None
    """场景 id。与 `truth` 一起给出时，请求结束后判卷，判 pass 才会交给技能工坊。"""
    truth: Mapping[str, Any] | None = None

    @field_validator("text")
    @classmethod
    def _strip(cls, value: str) -> str:
        return _strip_required(value)

    @model_validator(mode="after")
    def _truth_needs_scenario(self) -> SubmitBody:
        if self.truth is not None and self.scenario is None:
            raise ValueError("提供 truth 时必须同时给出 scenario")
        return self


class NextBody(BaseModel):
    text: str | None = None
    """演示者改过的请求或回答；为空时用剧本预填的内容。"""

    @field_validator("text")
    @classmethod
    def _blank_is_none(cls, value: str | None) -> str | None:
        return value.strip() or None if value is not None else None


class AnswerBody(BaseModel):
    text: str

    @field_validator("text")
    @classmethod
    def _strip(cls, value: str) -> str:
        return _strip_required(value)


class EnvChangeBody(BaseModel):
    scenario: str
    change: str


class SwitchesBody(BaseModel):
    fast_path: bool


NO_CLARIFICATION = {"error": "no_clarification", "message": "现在没有等待回答的反问"}
SCRIPT_DONE = {"error": "script_done", "message": "剧本已经走完了，可以重置后从头开始"}


def _guarded(action: Callable[[], Any]) -> Any:
    """执行一个服务操作，把服务的业务异常换成带中文说明的 HTTP 错误。"""
    try:
        return action()
    except Busy as busy:
        return JSONResponse(
            status_code=409,
            content={
                "error": "busy",
                "activity": busy.activity,
                "message": BUSY_MESSAGES[busy.activity],
            },
        )
    except NoPendingClarification:
        return JSONResponse(status_code=409, content=NO_CLARIFICATION)
    except ScriptFinished:
        return JSONResponse(status_code=409, content=SCRIPT_DONE)
    except UnknownEnvChange as exc:
        return JSONResponse(status_code=404, content={"error": "unknown", "message": exc.args[0]})
    except RuntimeUnavailable as exc:
        return JSONResponse(status_code=503, content={"error": "unavailable", "message": str(exc)})
    except UnknownSkill as exc:
        return JSONResponse(
            status_code=404, content={"error": "unknown_skill", "message": exc.args[0]}
        )
    except UnknownVersion as exc:
        return JSONResponse(
            status_code=404, content={"error": "unknown_version", "message": exc.args[0]}
        )


def create_app(settings: Settings | None = None, service: DemoService | None = None) -> FastAPI:
    settings = settings or Settings()
    resolved = settings
    service = service or DemoService(
        lambda: build_demo_runtime(resolved),
        script=load_demo_script(settings.demo_script_file),
        reset_environment=lambda: reset_demo_workdir(resolved),
        clarification_timeout=settings.clarification_timeout_seconds,
    )
    demo = service

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        demo.close()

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
    def submit(body: SubmitBody) -> Any:
        request = Request(
            text=body.text,
            scenario=body.scenario,
            truth=dict(body.truth) if body.truth is not None else None,
        )

        def run() -> dict[str, bool]:
            demo.submit(request)
            return {"accepted": True}

        return _guarded(run)

    # ---------------------------------------------------------------- 剧本

    @app.get("/api/script")
    def script() -> dict[str, Any]:
        return demo.script_state()

    @app.post("/api/script/next", response_model=None)
    def script_next(body: NextBody | None = None) -> Any:
        """执行剧本的下一步：请求步骤提交请求，回答步骤回答正在等待的反问，环境步骤执行
        环境变化操作。成功后返回新的剧本状态。"""
        text = body.text if body is not None else None
        return _guarded(lambda: demo.run_next(text))

    @app.post("/api/script/skip", response_model=None)
    def script_skip() -> Any:
        return _guarded(demo.skip)

    @app.post("/api/reset", response_model=None)
    def reset() -> Any:
        """重置演示环境：新的空技能库 + 初始 mock 数据，剧本回到第一步。"""
        return _guarded(demo.reset)

    # ---------------------------------------------------------------- 反问

    @app.post("/api/clarification", response_model=None)
    def answer(body: AnswerBody) -> Any:
        def run() -> dict[str, bool]:
            demo.answer(body.text)
            return {"accepted": True}

        return _guarded(run)

    @app.post("/api/clarification/cancel", response_model=None)
    def cancel_clarification() -> Any:
        def run() -> dict[str, bool]:
            demo.cancel_clarification()
            return {"accepted": True}

        return _guarded(run)

    # ---------------------------------------------------------------- 环境与开关

    @app.post("/api/env-changes", response_model=None)
    def env_change(body: EnvChangeBody) -> Any:
        def run() -> dict[str, Any]:
            change = demo.apply_env_change(body.scenario, body.change)
            return {"id": change.id, "title": change.title, "applied": change.applied}

        return _guarded(run)

    @app.get("/api/switches")
    def switches() -> dict[str, bool]:
        return demo.switches()

    @app.put("/api/switches")
    def set_switches(body: SwitchesBody) -> dict[str, bool]:
        return demo.set_switches(fast_path=body.fast_path)

    # ---------------------------------------------------------------- 技能库

    @app.get("/api/skills", response_model=None)
    def skills() -> Any:
        """技能库面板：每个技能的当前版本、状态、版本号和命中 / 成功次数。"""
        return _guarded(lambda: {"skills": list_skills(demo.library())})

    @app.get("/api/skills/{name}/history", response_model=None)
    def history(name: str) -> Any:
        """版本时间线：归纳入库、每次升级、被棘轮拦下的升级、停用。"""
        return _guarded(lambda: skill_history(demo.library(), name))

    @app.get("/api/skills/{name}/diff", response_model=None)
    def diff(name: str, from_version: int | None = None, to_version: int | None = None) -> Any:
        """两个版本快照之间的 unified diff；默认比较上一个版本和当前版本。"""
        return _guarded(lambda: skill_diff(demo.library(), name, from_version, to_version))

    # ---------------------------------------------------------------- 事件流

    @app.get("/api/events")
    def events() -> StreamingResponse:
        """SSE：先补发历史事件，再实时推送；空闲时每隔一段时间发一次 heartbeat。"""
        return StreamingResponse(
            demo.stream(settings.heartbeat_interval_seconds),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    return app


app = create_app()
