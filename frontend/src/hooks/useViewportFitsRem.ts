import { useEffect, useState } from "react"

/** 视口宽度按 rem 计（跟随字号档位与大屏自动放大）是否至少有 `minRem`。 */
export function useViewportFitsRem(minRem: number): boolean {
  const [fits, setFits] = useState(() => measure(minRem))
  useEffect(() => {
    const update = () => setFits(measure(minRem))
    window.addEventListener("resize", update)
    // 字号档位改的是 html 的 style（根字号），窗口大小不变，resize 不会触发
    const observer = new MutationObserver(update)
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["style"] })
    update()
    return () => {
      window.removeEventListener("resize", update)
      observer.disconnect()
    }
  }, [minRem])
  return fits
}

function measure(minRem: number): boolean {
  if (typeof window === "undefined") return true
  const rem = Number.parseFloat(getComputedStyle(document.documentElement).fontSize) || 16
  return window.innerWidth / rem >= minRem
}
