export type SubmitResult = { ok: true } | { ok: false; message: string }

/** 提交一条自由请求。忙碌（409）或服务不可用（503）时返回后端给出的说明。 */
export async function submitRequest(text: string): Promise<SubmitResult> {
  let response: Response
  try {
    response = await fetch("/api/requests", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
    })
  } catch {
    return { ok: false, message: "连不上后端服务" }
  }
  if (response.ok) return { ok: true }
  const body = (await response.json().catch(() => null)) as { message?: unknown } | null
  if (body && typeof body.message === "string") return { ok: false, message: body.message }
  return { ok: false, message: response.status === 422 ? "请求不能为空" : `提交失败（${response.status}）` }
}
