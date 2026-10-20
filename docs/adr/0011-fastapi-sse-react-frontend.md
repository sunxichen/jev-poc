# 演示界面前后端分离：FastAPI + SSE，React 前端

后端用 FastAPI，通过 SSE 推送事件；前端是独立的 React + Vite + TypeScript 应用（Tailwind、shadcn/ui、Framer Motion、Recharts），视觉参考 kami 风格，文案通俗化。前端只订阅事件，不含业务逻辑。演示由剧本驱动：每一步的输入预先写好，演示者点击发送，系统真实执行，不回放录制结果。

## Considered Options

- Streamlit（v0.1 的建议）：开发最快，但每次交互都会重跑页面，难以做出两条通道同时实时刷新的效果，动画和设计感也不够汇报场景使用。
- 免构建单页 HTML：零配置，但组件一多就难以维护，交互和审美难以做精致。
