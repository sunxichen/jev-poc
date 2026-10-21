"""技能库自己的 git 仓库（ADR-0008）：由技能库初始化，每次入库或升级自动提交。"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

# 技能库仓库的提交者是程序本身，不借用开发者的身份；签名关掉，免得全局配置让自动提交卡住。
_REPO_CONFIG = {
    "user.name": "HabitAgent",
    "user.email": "habit-agent@localhost",
    "commit.gpgsign": "false",
}


class LibraryGitError(RuntimeError):
    pass


@dataclass(frozen=True)
class Commit:
    sha: str
    message: str


class LibraryRepo:
    def __init__(self, root: Path):
        self._root = root

    def ensure(self) -> None:
        if (self._root / ".git").exists():
            return
        self._git("init", "-q", "--initial-branch=main")
        for key, value in _REPO_CONFIG.items():
            self._git("config", key, value)

    def commit_all(self, message: str) -> Commit:
        self._git("add", "-A")
        self._git("commit", "-q", "-m", message)
        return Commit(sha=self._git("rev-parse", "HEAD"), message=message)

    def _git(self, *args: str) -> str:
        try:
            completed = subprocess.run(
                ["git", "-C", str(self._root), *args],
                check=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
        except subprocess.CalledProcessError as exc:
            detail = (exc.stderr or exc.stdout or "").strip()
            raise LibraryGitError(f"git {' '.join(args)} 失败：{detail}") from exc
        return completed.stdout.strip()
