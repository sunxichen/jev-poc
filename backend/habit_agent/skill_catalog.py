"""技能库面板与技能进化区域读到的数据：技能列表、版本时间线、两个版本之间的 diff。

全部现读技能库（每个技能的 meta.json 与 `versions/v<N>/` 快照，在技能库自己的 git 仓库
里，ADR-0008），不另存。技能工坊在工作线程里写技能库时，这里读到的是写之前或之后的
内容；界面在学习结束（忙碌结束）后会重新拉取。
"""

from __future__ import annotations

from typing import Any

from habit_agent.library import SkillLibrary


class UnknownSkill(KeyError):
    """技能库里没有这个技能。"""


class UnknownVersion(KeyError):
    """技能没有这个版本（或只有一个版本，没有可比较的上一个版本）。"""


def list_skills(library: SkillLibrary | None) -> list[dict[str, Any]]:
    """每个技能的当前版本、状态、全部版本号和使用统计（命中即被快通道选中的次数）。"""
    if library is None:
        return []
    return [_summary(library, name) for name in library.skill_names()]


def skill_history(library: SkillLibrary | None, name: str) -> dict[str, Any]:
    library = _require(library, name)
    meta = library.meta(name)
    return {
        "name": name,
        "version": int(meta["current_version"]),
        "status": meta["status"],
        "versions": library.versions(name),
        "history": [entry.to_dict() for entry in library.history(name)],
    }


def skill_diff(
    library: SkillLibrary | None,
    name: str,
    from_version: int | None = None,
    to_version: int | None = None,
) -> dict[str, Any]:
    """`to_version` 默认是当前版本，`from_version` 默认是它的上一个版本。"""
    library = _require(library, name)
    to = to_version if to_version is not None else int(library.meta(name)["current_version"])
    start = from_version if from_version is not None else to - 1
    versions = library.versions(name)
    for version in (start, to):
        if version not in versions:
            raise UnknownVersion(f"技能 {name} 没有版本 v{version}")
    return library.diff(name, start, to).to_dict()


def skill_files(
    library: SkillLibrary | None, name: str, version: int | None = None
) -> dict[str, Any]:
    """某个版本快照的全部文件原文（默认当前版本），外加整个技能的 CHANGELOG。"""
    library = _require(library, name)
    meta = library.meta(name)
    current = int(meta["current_version"])
    shown = version if version is not None else current
    versions = library.versions(name)
    if shown not in versions:
        raise UnknownVersion(f"技能 {name} 没有版本 v{shown}")
    files = library.version_files(name, shown)
    return {
        "name": name,
        "version": shown,
        "current_version": current,
        "status": meta["status"],
        "versions": versions,
        "files": [{"path": path, "content": content} for path, content in files.items()],
        "changelog": library.changelog(name),
    }


def _require(library: SkillLibrary | None, name: str) -> SkillLibrary:
    if library is None or name not in library.skill_names():
        raise UnknownSkill(f"技能库中没有技能：{name}")
    return library


def _summary(library: SkillLibrary, name: str) -> dict[str, Any]:
    meta = library.meta(name)
    stats = meta["stats"]
    current = library.get(name)
    review = meta.get("review") or {}
    return {
        "name": name,
        "version": int(meta["current_version"]),
        "status": meta["status"],
        "versions": library.versions(name),
        "when_to_use": current.when_to_use,
        "matched": stats["matched"],
        "succeeded": stats["succeeded"],
        "exec_error": stats["exec_error"],
        "verify_failed": stats["verify_failed"],
        "utility": meta.get("utility"),
        "last_used": stats.get("last_used"),
        "needs_review": bool(review.get("needed", False)),
        "cases": len(current.cases),
    }
