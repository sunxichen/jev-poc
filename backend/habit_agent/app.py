"""FastAPI 演示服务：自由请求、剧本下一步、反问回答、环境操作、开关、重置、后台评测，
以及 SSE 事件流（含心跳）。忙碌时拒绝新请求；后台评测不占用忙碌状态。"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator, model_validator

from habit_agent.agent import Request
from habit_agent.demo_runtime import (
    EVALS_DIR,
    build_demo_runtime,
    build_eval_runner,
    reset_demo_workdir,
)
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
from habit_agent.eval_service import (
    BackgroundEval,
    EvalNotFinished,
    EvalRunning,
    UnknownEvalRun,
    UnknownEvalSet,
)
from habit_agent.evals.cli import EVAL_SETS_DIR
from habit_agent.settings import Settings
from habit_agent.skill_catalog import (
    UnknownSkill,
    UnknownVersion,
    list_skills,
    skill_diff,
    skill_files,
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
    """没给的开关保持不变。"""

    fast_path: bool | None = None
    pruning: bool | None = None


class StartEvalBody(BaseModel):
    set: str | None = None
    """评测集名称（`backend/evals/sets/<名称>.jsonl`）；为空时用默认评测集。"""
    limit: int | None = Field(default=None, ge=1)
    """只跑前几条（小评测）；为空时跑全部。"""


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
    except EvalRunning as running:
        return JSONResponse(
            status_code=409,
            content={
                "error": "eval_running",
                "message": "已经有一次后台评测在跑，等它结束再启动",
                "run": running.run,
            },
        )
    except EvalNotFinished:
        return JSONResponse(
            status_code=409,
            content={"error": "eval_not_finished", "message": "评测还在运行，结束后才有报告"},
        )
    except (UnknownEvalSet, UnknownEvalRun) as exc:
        return JSONResponse(status_code=404, content={"error": "unknown", "message": exc.args[0]})


def create_app(
    settings: Settings | None = None,
    service: DemoService | None = None,
    evals: BackgroundEval | None = None,
) -> FastAPI:
    """`evals` 必须把事件发到 `service` 的事件流上（`publish=service.publish`）。"""
    settings = settings or Settings()
    resolved = settings
    service = service or DemoService(
        lambda: build_demo_runtime(resolved),
        script=load_demo_script(settings.demo_script_file),
        reset_environment=lambda: reset_demo_workdir(resolved),
        clarification_timeout=settings.clarification_timeout_seconds,
    )
    demo = service
    evals = evals or BackgroundEval(
        lambda on_case: build_eval_runner(resolved, on_case),
        sets_dir=EVAL_SETS_DIR,
        runs_dir=settings.runtime_dir / EVALS_DIR,
        publish=demo.publish,
        pricing=settings.pricing(),
    )
    background = evals

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        demo.close()

    app = FastAPI(title="HabitAgent", version="0.0.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.service = service
    app.state.evals = evals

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
        return demo.set_switches(fast_path=body.fast_path, pruning=body.pruning)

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

    @app.get("/api/skills/{name}/files", response_model=None)
    def files(name: str, version: int | None = None) -> Any:
        """某个版本快照的文件原文（默认当前版本）和 CHANGELOG，供界面查看技能内容。"""
        return _guarded(lambda: skill_files(demo.library(), name, version))

    # ---------------------------------------------------------------- 后台评测（回合 6）

    @app.get("/api/evals/sets")
    def eval_sets() -> list[dict[str, Any]]:
        return background.sets()

    @app.post("/api/evals", status_code=202, response_model=None)
    def start_eval(body: StartEvalBody | None = None) -> Any:
        """在后台启动一次评测运行（快通道组 + 基线组同时跑），进度经事件流推送。
        已经有一次在跑时返回 409，并带上进行中那次运行的状态。"""
        body = body or StartEvalBody()
        return _guarded(lambda: background.start(body.set, body.limit))

    @app.get("/api/evals/current")
    def current_eval() -> dict[str, Any]:
        """本进程最近一次后台评测的状态；还没启动过时 `status` 为 idle。"""
        return background.current() or {"status": "idle"}

    @app.get("/api/evals/runs")
    def eval_runs() -> list[dict[str, Any]]:
        """已有的评测运行（包括命令行跑出来的），新的在前；`featured` 标出默认展示的那次。"""
        return [
            {**run, "featured": run["run_id"] == settings.featured_eval_run}
            for run in background.runs()
        ]

    @app.get("/api/evals/runs/{run_id}", response_model=None)
    def eval_run(run_id: str) -> Any:
        """一次运行的完整记录：进度记录与实时推送的 eval_progress 相同，可以直接展示。"""
        return _guarded(lambda: background.snapshot(run_id))

    @app.get("/api/evals/runs/{run_id}/report", response_model=None)
    def eval_report(run_id: str) -> Any:
        return _guarded(lambda: background.report(run_id))

    @app.get("/api/evals/runs/{run_id}/report.md", response_model=None)
    def eval_report_markdown(run_id: str) -> Any:
        def run() -> PlainTextResponse:
            return PlainTextResponse(
                background.report_markdown(run_id), media_type="text/markdown; charset=utf-8"
            )

        return _guarded(run)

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
