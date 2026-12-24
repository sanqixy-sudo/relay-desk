const scripts = new Map<string, Promise<void>>();
function script(src: string) {
  if (!scripts.has(src))
    scripts.set(
      src,
      new Promise<void>((resolve, reject) => {
        const tag = document.createElement('script');
        function fail() {
          clearTimeout(timer);
          scripts.delete(src);
          tag.remove();
          reject(Error('无法加载外部组件，请检查网络或浏览器拦截设置'));
        }
        const timer = window.setTimeout(fail, 15000);
        tag.onerror = fail;
        tag.onload = () => {
          clearTimeout(timer);
          resolve();
        };
        tag.src = src;
        document.head.appendChild(tag);
      }),
    );
  return scripts.get(src)!;
}
export async function telegram() {
  await script('https://telegram.org/js/telegram-web-app.js');
  const tg = (window as any).Telegram?.WebApp;
  if (!tg?.initData) throw Error('请从 Telegram 私聊中的最新按钮打开此页面');
  tg.ready();
  tg.expand?.();
  return tg;
}
export async function cloudflare() {
  await script(
    'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit',
  );
  const widget = (window as any).turnstile;
  if (!widget) throw Error('Cloudflare 组件未成功加载');
  return widget;
}
export function widgetError(code: string) {
  if (code === '110200')
    return '当前域名未获授权，请检查 Cloudflare 中的主机名列表';
  if (['110100', '110110', '110400', '400020', '400070'].includes(code))
    return 'Site Key 无效或已停用，请检查组件设置';
  return 'Cloudflare 组件验证失败，请检查网络及站点配置（' + code + '）';
}
