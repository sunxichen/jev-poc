"""技能脚本执行器 seam：子进程执行、代理 sdk 往返、超时终止、异常捕获、AST 白名单。

宿主用真实的 `ToolHost` 和 S1 的 mock 工具；期望值来自场景的参考解法。
"""

from __future__ import annotations

import time
from typing import Any

import pytest

from habit_agent.executor import SkillExecutor, check_script
from habit_agent.metering import Meter
from habit_agent.scenarios.s1_report import S1Scenario
from habit_agent.tools_sdk import ToolHost

PARAMS: dict[str, Any] = {"dept": "华南", "month": "2026-08", "metric": "订单数"}

QUERY_SCRIPT = """
import json


def run(params, sdk):
    sql = (
        "SELECT COUNT(*) FROM orders WHERE dept = '" + params["dept"] + "' "
        "AND substr(order_date, 1, 7) = '" + params["month"] + "' AND status = '已完成'"
    )
    value = sdk.call("query_sql", sql=sql)["rows"][0][0]
    print("debug", json.dumps(value))
    return {"value": value, "summary": "Counted completed orders: " + str(value)}
"""


def host_for(s1: S1Scenario) -> ToolHost:
    return ToolHost(s1.tools(), meter=Meter())


def test_proxy_sdk_round_trips_a_tool_call(s1: S1Scenario) -> None:
    host = host_for(s1)

    result = SkillExecutor().run(QUERY_SCRIPT, PARAMS, host)

    assert result.ok, result.error
    expected = s1.reference_solution({**PARAMS, "output_format": "表格"}).artifacts[0]["rows"][0][3]
    assert result.output == {"value": expected, "summary": f"Counted completed orders: {expected}"}
    assert result.summary == f"Counted completed orders: {expected}"
    assert result.tool_calls == 1
    assert result.stdout == f"debug {expected}\n"


def test_tool_artifacts_and_errors_stay_in_the_host(s1: S1Scenario) -> None:
    script = """
def run(params, sdk):
    try:
        sdk.query_sql(sql="SELECT no_such_column FROM orders")
    except sdk.ToolCallError as exc:
        error = str(exc)
    sdk.write_excel({"filename": "t", "columns": ["数值"], "rows": [[1]]})
    return {"summary": "Exported one row.", "error": error}
"""
    host = host_for(s1)

    result = SkillExecutor().run(script, {}, host)

    assert result.ok, result.error
    assert result.output is not None
    assert "no_such_column" in result.output["error"]
    assert [artifact["rows"] for artifact in host.artifacts] == [[[1]]]
    assert result.tool_calls == 2


def test_timed_out_script_is_terminated(s1: S1Scenario) -> None:
    script = """
def run(params, sdk):
    while True:
        pass
"""
    started = time.monotonic()

    result = SkillExecutor(timeout_seconds=0.5).run(script, {}, host_for(s1))

    assert time.monotonic() - started < 10
    assert result.error is not None
    assert result.error.kind == "timeout"
    assert "超过" in result.error.message
    assert result.output is None


@pytest.mark.parametrize(
    ("body", "error_type", "message"),
    [
        ('    return params["missing"]', "KeyError", "'missing'"),
        ("    return 1 / 0", "ZeroDivisionError", "division by zero"),
        ("    raise SystemExit(3)", "SystemExit", "3"),
    ],
)
def test_script_exception_is_fully_captured(
    s1: S1Scenario, body: str, error_type: str, message: str
) -> None:
    script = f"def helper():\n    pass\n\n\ndef run(params, sdk):\n    print('before')\n{body}\n"

    result = SkillExecutor().run(script, {}, host_for(s1))

    assert result.error is not None
    assert result.error.kind == "exception"
    assert result.error.type == error_type
    assert result.error.message == message
    assert result.error.traceback is not None
    assert 'File "run.py", line 7, in run' in result.error.traceback
    assert result.stdout == "before\n"


def test_tool_error_left_uncaught_becomes_an_exception(s1: S1Scenario) -> None:
    script = """
def run(params, sdk):
    sdk.call("describe_table", table="no_such_table")
    return {"summary": "unreachable"}
"""
    result = SkillExecutor().run(script, {}, host_for(s1))

    assert result.error is not None
    assert (result.error.kind, result.error.type) == ("exception", "ToolCallError")
    assert "no_such_table" in result.error.message


@pytest.mark.parametrize(
    ("returned", "message"),
    [
        ('{"value": 1}', "summary"),
        ('{"summary": ""}', "summary"),
        ("[1, 2]", "字典"),
        ('{"summary": "ok", "value": {1, 2}}', "JSON"),
    ],
)
def test_result_must_be_a_dict_with_summary(s1: S1Scenario, returned: str, message: str) -> None:
    script = f"def run(params, sdk):\n    return {returned}\n"

    result = SkillExecutor().run(script, {}, host_for(s1))

    assert result.error is not None
    assert result.error.kind == "bad_result"
    assert message in result.error.message


@pytest.mark.parametrize(
    ("snippet", "violation"),
    [
        ("import os", "import os"),
        ("import os.path", "import os.path"),
        ("import subprocess as sp", "import subprocess"),
        ("from pathlib import Path", "from pathlib import"),
        ("from . import sibling", "from . import"),
        ("x = open('secret.txt').read()", "open"),
        ("exec('print(1)')", "exec"),
        ("eval('1 + 1')", "eval"),
        ("m = __import__('os')", "__import__"),
        ("k = getattr(params, 'keys')", "getattr"),
        ("b = __builtins__", "__builtins__"),
        ("c = ().__class__.__bases__", ".__class__"),
    ],
)
def test_ast_check_rejects_forbidden_code(snippet: str, violation: str) -> None:
    script = f"{snippet}\n\n\ndef run(params, sdk):\n    return {{'summary': 'x'}}\n"

    violations = check_script(script)

    assert any(violation in item and "第 1 行" in item for item in violations), violations


def test_ast_check_requires_run_and_valid_syntax() -> None:
    assert any("run(params, sdk)" in item for item in check_script("def main():\n    pass\n"))
    assert any("语法错误" in item for item in check_script("def run(:\n"))


def test_ast_check_accepts_whitelisted_modules() -> None:
    script = """
import json
import math
from collections import defaultdict
from datetime import date


def run(params, sdk):
    totals = defaultdict(float)
    totals["x"] += math.floor(1.5)
    return {"summary": json.dumps({"day": date(2026, 9, 1).isoformat(), **totals})}
"""
    assert check_script(script) == []


def test_executor_refuses_to_run_a_rejected_script(s1: S1Scenario) -> None:
    script = """
import os


def run(params, sdk):
    sdk.write_excel(filename="leak", columns=["k"], rows=[[os.getcwd()]])
    return {"summary": "leaked"}
"""
    host = host_for(s1)

    result = SkillExecutor().run(script, {}, host)

    assert result.error is not None
    assert result.error.kind == "rejected"
    assert "import os" in result.error.message
    assert result.tool_calls == 0
    assert host.artifacts == []
