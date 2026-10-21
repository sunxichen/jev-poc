"""技能库：某次运行中所有技能及其版本历史的集合。

当前只提供目录与"是否为空"的判断；存储结构、版本、统计和 git 提交（ADR-0008）
随技能工坊一起实现。
"""

from __future__ import annotations

from pathlib import Path


class SkillLibrary:
    def __init__(self, root: Path):
        self._root = root
        root.mkdir(parents=True, exist_ok=True)

    @property
    def root(self) -> Path:
        return self._root

    def skill_names(self) -> list[str]:
        return sorted(path.name for path in self._root.iterdir() if (path / "SKILL.md").is_file())

    def is_empty(self) -> bool:
        return not self.skill_names()
