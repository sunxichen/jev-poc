"""快通道：技能匹配、前置检查、参数填充、执行技能脚本、结果确认（DESIGN 5.1、7）。"""

from habit_agent.fast_path.fast_path import FallbackReason, FastPath, FastPathReport
from habit_agent.fast_path.params import FilledParam, FillSource, ParamFill
from habit_agent.fast_path.questions import NO_MATCH, NOT_STATED

__all__ = [
    "NOT_STATED",
    "NO_MATCH",
    "FallbackReason",
    "FastPath",
    "FastPathReport",
    "FillSource",
    "FilledParam",
    "ParamFill",
]
