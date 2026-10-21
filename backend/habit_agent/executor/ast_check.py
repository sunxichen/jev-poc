"""技能脚本入库前的 AST 白名单检查（ADR-0007）。

import 只允许白名单内的标准库模块；禁止 open、exec、eval、__import__ 等能绕过 sdk
的内置函数；禁止访问下划线开头的属性和名字（挡住 `().__class__.__subclasses__()`
这类逃逸）；脚本必须在顶层定义 `run(params, sdk)`。
"""

from __future__ import annotations

import ast

ALLOWED_MODULES: frozenset[str] = frozenset(
    {
        "calendar",
        "collections",
        "copy",
        "dataclasses",
        "datetime",
        "decimal",
        "fractions",
        "functools",
        "itertools",
        "json",
        "math",
        "operator",
        "re",
        "statistics",
        "string",
        "typing",
    }
)

FORBIDDEN_NAMES: frozenset[str] = frozenset(
    {
        "__import__",
        "breakpoint",
        "compile",
        "delattr",
        "eval",
        "exec",
        "exit",
        "getattr",
        "globals",
        "help",
        "input",
        "locals",
        "memoryview",
        "open",
        "quit",
        "setattr",
        "vars",
    }
)


def check_script(source: str) -> list[str]:
    """返回违规说明（带行号）；空列表表示通过。"""
    try:
        tree = ast.parse(source, filename="run.py")
    except SyntaxError as exc:
        return [f"第 {exc.lineno} 行语法错误：{exc.msg}"]

    violations: list[str] = []
    for node in ast.walk(tree):
        line = getattr(node, "lineno", "?")
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] not in ALLOWED_MODULES:
                    violations.append(f"第 {line} 行：不允许 import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level or module.split(".")[0] not in ALLOWED_MODULES:
                violations.append(f"第 {line} 行：不允许 from {'.' * node.level}{module} import")
        elif isinstance(node, ast.Name):
            if node.id in FORBIDDEN_NAMES:
                violations.append(f"第 {line} 行：禁止使用 {node.id}")
            elif node.id.startswith("__"):
                violations.append(f"第 {line} 行：禁止使用双下划线名字 {node.id}")
        elif isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            violations.append(f"第 {line} 行：禁止访问下划线开头的属性 .{node.attr}")

    if not any(isinstance(node, ast.FunctionDef) and node.name == "run" for node in tree.body):
        violations.append("没有在顶层定义 run(params, sdk)")
    if violations:
        allowed = "、".join(sorted(ALLOWED_MODULES))
        violations.append(f"允许 import 的模块：{allowed}")
    return violations
