import { Badge } from "@/components/ui/badge"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { useHeartbeat } from "@/hooks/useHeartbeat"

export default function App() {
  const heartbeat = useHeartbeat()

  return (
    <main className="mx-auto flex min-h-svh max-w-2xl flex-col gap-6 p-8">
      <header className="flex flex-col gap-1">
        <h1 className="text-2xl font-semibold">HabitAgent</h1>
        <p className="text-sm text-muted-foreground">
          快慢双通道 Agent 演示（工程骨架，ticket 01）
        </p>
      </header>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            后端心跳
            <Badge variant={heartbeat.connected ? "default" : "secondary"}>
              {heartbeat.connected ? "已连接" : "未连接"}
            </Badge>
          </CardTitle>
          <CardDescription>由后端通过 SSE 每秒推送一次</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-2 text-sm">
          <div>
            已收到 <span className="font-semibold tabular-nums">{heartbeat.count}</span> 次心跳
          </div>
          <div className="text-muted-foreground">
            最新序号 {heartbeat.lastSeq ?? "—"} · 时间 {heartbeat.lastTs ?? "—"}
          </div>
          {heartbeat.lastError ? (
            <div className="text-destructive">{heartbeat.lastError}</div>
          ) : null}
        </CardContent>
      </Card>
    </main>
  )
}
