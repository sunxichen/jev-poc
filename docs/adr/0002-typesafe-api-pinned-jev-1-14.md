# 决策后端使用 TypeSafe 官方 API，固定 jev-1.14.0

主决策后端是 TypeSafe 官方 API（`POST /v1/systemone`，Python SDK `typesafe-sdk`），模型固定为 `jev-1.14.0`，不使用 `jev-latest` 等会移动的别名，因为阈值是针对具体模型版本校准的。保留"大模型模拟打分"作为降级后端，仅在 Jev 不可用时启用并在账本中标记。

## Considered Options

- BeatAPI 免费模型 `jev-1.14-free`：接口与 TypeSafe 一致且免费，但首次充值前每分钟只允许 1 次成功调用，充值后也只有每分钟 10 次。快通道每条请求需要 2 到 3 次调用，50 条评测要跑两个多小时，"快决策耗时 < 1 秒"也无法实测。因此排除。
- 自部署 Kev：需要 GPU，PoC 阶段不值得。接口兼容，以后可以按配置切换。
