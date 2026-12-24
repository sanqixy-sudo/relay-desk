import { ref } from 'vue'
export const toast = ref('')
let timer: number
export function notify(text: string) {
  toast.value = text
  clearTimeout(timer)
  timer = window.setTimeout(() => (toast.value = ''), 4200)
}
export async function api(path: string, data?: any) {
  const form = data instanceof FormData
  const r = await fetch(
    '/api/v1/' + path,
    data === undefined
      ? {}
      : {
          method: 'POST',
          headers: form
            ? { 'X-Relay': '1' }
            : { 'X-Relay': '1', 'Content-Type': 'application/json' },
          body: form ? data : JSON.stringify(data),
        },
  )
  if (r.status === 401) location.reload()
  if (!r.ok) {
    const e = await r.json().catch(() => ({}))
    throw new Error(e.detail || '连接失败，请稍后重试')
  }
  return r.headers.get('content-type')?.includes('application/octet-stream')
    ? r.blob()
    : r.json()
}
export const run = async (fn: () => Promise<any>) => {
  try {
    await fn()
  } catch (e: any) {
    notify(e.message || '请求失败')
  }
}
export const modes: Record<string, string> = {
  off: '不验证',
  turnstile: 'Cloudflare Turnstile',
  random: '随机题库',
  image: '图片字符',
  emoji_count: '表情计数',
  shape_count: '图形计数',
  odd_emoji: '找不同',
  emoji_sequence: '表情规律',
  add3: '加法',
  sub: '减法',
  mul: '乘法',
  mixed: '混合计算',
  sequence: '数字规律',
  second_max: '第二大数字',
}
