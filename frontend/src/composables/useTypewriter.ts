// 打字机：收到的文字先进缓冲，再按帧一点点放到界面上。
// 上游有时把整段回答一次发到（一个 SSE 分片），直接拼接会一次性蹦出全文，看不出逐字效果。
import { onBeforeUnmount, ref, type Ref } from 'vue'

/** 一批文字大致在这个时间里摊开显示完：太快看不出逐字，太慢又要等，一千多字约一秒多。 */
const REVEAL_MS = 1200
/** 每帧至少露出几个字：只有一个字到达时也要立刻可见。 */
const MIN_STEP = 2

export interface Typewriter {
  text: Ref<string>
  push(more: string): void
  flush(): void
  reset(): void
}

/** onReveal 在每次真的往界面上加字之后调用，用来跟着滚动。 */
export function useTypewriter(onReveal?: () => void): Typewriter {
  const text = ref('')
  // 系统开启“减少动态效果”时不逐字显示，直接给全文。
  const still = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  let backlog = ''
  /** 这一轮要显示的字数：新文字到达时一起算进来，按同一个速度摊开。 */
  let burst = 0
  /** 这一轮已经显示出去的字数。 */
  let shown = 0
  let started = 0
  let frame = 0

  function step(now: number): void {
    frame = 0
    if (!backlog) return
    const progress = Math.min(1, (now - started) / REVEAL_MS)
    const size = Math.min(backlog.length, Math.max(MIN_STEP, Math.ceil(burst * progress) - shown))
    if (size > 0) {
      text.value += backlog.slice(0, size)
      backlog = backlog.slice(size)
      shown += size
      onReveal?.()
    }
    if (backlog) frame = window.requestAnimationFrame(step)
  }

  function push(more: string): void {
    if (!more) return
    if (still) {
      text.value += more
      onReveal?.()
      return
    }
    backlog += more
    burst = shown + backlog.length
    if (!frame) {
      started = performance.now()
      frame = window.requestAnimationFrame(step)
    }
  }

  function stop(): void {
    if (!frame) return
    window.cancelAnimationFrame(frame)
    frame = 0
  }

  /** 一次补齐还没显示完的部分（回答已经完整到达，不必再等动画）。 */
  function flush(): void {
    stop()
    if (!backlog) return
    text.value += backlog
    backlog = ''
    shown = burst
    onReveal?.()
  }

  function reset(): void {
    stop()
    backlog = ''
    burst = 0
    shown = 0
    text.value = ''
  }

  onBeforeUnmount(reset)
  return { text, push, flush, reset }
}
