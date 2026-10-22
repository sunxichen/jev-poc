"""解析并校验技能工坊模型给出的技能草稿。错误信息会原样交还模型重试。"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, TypeGuard

from habit_agent.library import FILL_BY_VALUES, SKILL_NAME_PATTERN

_JSON_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "array": (list,),
}
_CJK = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
_LATIN = re.compile(r"[A-Za-z]")
_FENCED = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


@dataclass(frozen=True)
class SkillDraft:
    name: str
    description: str
    when_to_use: str
    not_for: str
    preconditions: tuple[str, ...]
    params_schema: dict[str, Any]
    script: str
    case_params: dict[str, Any]


def parse_draft(content: str | None) -> tuple[SkillDraft | None, list[str]]:
    data, error = load_json_object(content or "")
    if data is None:
        return None, [error]

    errors: list[str] = []
    name = data.get("name")
    if not isinstance(name, str) or not SKILL_NAME_PATTERN.fullmatch(name):
        errors.append("name 必须是 3–64 位、小写字母开头、只含小写字母数字下划线的字符串")
    for key in ("description", "script"):
        if not non_empty_str(data.get(key)):
            errors.append(f"{key} 必须是非空字符串")
    for key in ("when_to_use", "not_for"):
        value = data.get(key)
        if not non_empty_str(value):
            errors.append(f"{key} 必须是非空的英文字符串")
        elif not is_mostly_english(value):
            errors.append(f"{key} 必须用英文书写（ADR-0003）")
    preconditions = data.get("preconditions")
    if not isinstance(preconditions, list) or not all(non_empty_str(p) for p in preconditions):
        errors.append("preconditions 必须是英文是非问题组成的列表")
        preconditions = []
    else:
        errors += [
            f"前置条件必须用英文书写：{item}"
            for item in preconditions
            if not is_mostly_english(item)
        ]
    schema = data.get("params_schema")
    schema_problems = schema_errors(schema)
    errors += schema_problems
    case_params = data.get("case_params")
    if not isinstance(case_params, dict):
        errors.append("case_params 必须是对象")
    elif not schema_problems and isinstance(schema, dict):
        errors += [
            f"case_params 不满足 params_schema：{e}" for e in params_errors(schema, case_params)
        ]

    if errors:
        return None, errors
    assert isinstance(schema, dict) and isinstance(case_params, dict)
    return (
        SkillDraft(
            name=str(name),
            description=str(data["description"]),
            when_to_use=str(data["when_to_use"]),
            not_for=str(data["not_for"]),
            preconditions=tuple(str(item) for item in preconditions),
            params_schema=schema,
            script=str(data["script"]),
            case_params=case_params,
        ),
        [],
    )


def schema_errors(schema: Any) -> list[str]:
    if not isinstance(schema, dict) or schema.get("type") != "object":
        return ['params_schema 必须是 "type": "object" 的 JSON Schema']
    properties = schema.get("properties")
    if not isinstance(properties, dict) or not properties:
        return ["params_schema.properties 必须列出至少一个参数"]
    errors: list[str] = []
    required = schema.get("required", [])
    if not isinstance(required, list) or not all(isinstance(key, str) for key in required):
        errors.append("params_schema.required 必须是参数名列表")
    else:
        errors += [
            f"required 中的 {key} 没有在 properties 中定义"
            for key in required
            if key not in properties
        ]
    for key, spec in properties.items():
        if not isinstance(spec, dict):
            errors.append(f"参数 {key} 的定义必须是对象")
            continue
        param_type = spec.get("type")
        if not isinstance(param_type, str) or param_type not in _JSON_TYPES:
            errors.append(f"参数 {key} 的 type 必须是 {'、'.join(_JSON_TYPES)} 之一")
        fill_by = spec.get("x-fill-by")
        if not isinstance(fill_by, str) or fill_by not in FILL_BY_VALUES:
            errors.append(f"参数 {key} 的 x-fill-by 必须是 {'、'.join(FILL_BY_VALUES)} 之一")
        if fill_by == "jev_choice" and not _choice_values(spec):
            errors.append(
                f"参数 {key} 由 jev_choice 填充，必须给出非空的 enum（多选用 items.enum）"
            )
    return errors


def _choice_values(spec: Mapping[str, Any]) -> list[Any]:
    """枚举参数的取值域：单选用 `enum`，多选（type: array）用 `items.enum`。"""
    values = spec.get("enum")
    if isinstance(values, list) and values:
        return list(values)
    if spec.get("type") == "array":
        items = spec.get("items")
        if isinstance(items, Mapping):
            nested = items.get("enum")
            if isinstance(nested, list) and nested:
                return list(nested)
    return []


def params_errors(schema: Mapping[str, Any], params: Mapping[str, Any]) -> list[str]:
    """按 params_schema 校验参数值（只覆盖技能参数用到的 JSON Schema 子集）。"""
    properties: Mapping[str, Any] = schema.get("properties", {})
    errors = [f"缺少必填参数 {key}" for key in schema.get("required", []) if key not in params]
    for key, value in params.items():
        spec = properties.get(key)
        if spec is None:
            errors.append(f"参数 {key} 没有在 params_schema 中定义")
            continue
        if not _type_matches(value, spec.get("type")):
            errors.append(f"参数 {key} 应为 {spec.get('type')}，实际为 {value!r}")
            continue
        errors += [
            f"参数 {key} 的取值 {bad} 不在 {label} {values} 中"
            for bad, label, values in _enum_violations(spec, value)
        ]
        pattern = spec.get("pattern")
        if isinstance(pattern, str) and isinstance(value, str) and not re.search(pattern, value):
            errors.append(f"参数 {key} 的取值 {value!r} 不匹配 pattern {pattern}")
    return errors


def _enum_violations(spec: Mapping[str, Any], value: Any) -> list[tuple[list[Any], str, list[Any]]]:
    """取值域的违规项：多选参数逐个元素检查，`enum` 和 `items.enum` 都检查。"""
    violations: list[tuple[list[Any], str, list[Any]]] = []
    top = spec.get("enum")
    if isinstance(top, list) and top:
        if isinstance(value, list):
            bad = [item for item in value if item not in top]
        else:
            bad = [] if value in top else [value]
        if bad:
            violations.append((bad, "enum", top))
    if spec.get("type") == "array":
        items = spec.get("items")
        nested = items.get("enum") if isinstance(items, Mapping) else None
        if isinstance(nested, list) and nested and isinstance(value, list):
            bad = [item for item in value if item not in nested]
            if bad:
                violations.append((bad, "items.enum", nested))
    return violations


def is_mostly_english(text: str) -> bool:
    """英文为主：有拉丁字母，且中日韩字符不超过字母总数的三成（枚举取值允许保留中文）。"""
    latin = len(_LATIN.findall(text))
    cjk = len(_CJK.findall(text))
    return latin > 0 and cjk <= 0.3 * (latin + cjk)


def load_json_object(content: str) -> tuple[dict[str, Any] | None, str]:
    """模型输出里的 JSON 对象（允许 ```json 代码块或前后有杂文）；失败时返回原因。"""
    text = content.strip()
    fenced = _FENCED.search(text)
    if fenced:
        text = fenced.group(1).strip()
    elif not text.startswith("{") and "{" in text:
        text = text[text.index("{") : text.rindex("}") + 1]
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        return None, f"输出不是合法的 JSON：{exc}"
    if not isinstance(data, dict):
        return None, "输出必须是一个 JSON 对象"
    return data, ""


def _type_matches(value: Any, type_name: Any) -> bool:
    expected = _JSON_TYPES.get(type_name) if isinstance(type_name, str) else None
    if expected is None:
        return True
    # bool 是 int 的子类，JSON Schema 里 true/false 不算 integer / number
    if isinstance(value, bool):
        return type_name == "boolean"
    return isinstance(value, expected)


def non_empty_str(value: Any) -> TypeGuard[str]:
    return isinstance(value, str) and bool(value.strip())
