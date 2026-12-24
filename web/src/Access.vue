<script setup lang="ts">
import { ref, onMounted } from 'vue';
import {
  Send,
  ArrowRight,
  UserRound,
  LockKeyhole,
  Fingerprint,
  ShieldCheck,
  KeyRound,
} from 'lucide-vue-next';
import { startAuthentication } from '@simplewebauthn/browser';
import { telegram, cloudflare, widgetError } from './widgets';
import { api, run, notify } from './api';
import { Input } from '@/components/ui/input';
import { Card } from '@/components/ui/card';
import Button from './components/ui/button/Button.vue';
const props = defineProps<{ info: any }>();
const form = ref({ name: '', password: '', code: '', otp: '' });
const busy = ref(false),
  ticket = ref(''),
  fallback = ref(false),
  verified = ref(false),
  error = ref('');
const verify = location.pathname === '/verify';
function login(method: string) {
  if (busy.value) return;
  busy.value = true;
  run(async () => {
    const otp = form.value.otp;
    if (method === 'passkey') {
      const options = await api('passkey/login', {});
      const credential = await startAuthentication({
        optionsJSON: options.options,
      });
      await api('passkey/login', { ticket: options.ticket, credential, otp });
    } else if (method === 'telegram') {
      ticket.value = (await api('telegram', {})).ticket;
      while (ticket.value) {
        await new Promise((r) => setTimeout(r, 2000));
        if (!ticket.value) return;
        if ((await api('telegram', { ticket: ticket.value, otp })).ok) break;
      }
    } else await api(props.info.initialized ? 'login' : 'setup', form.value);
    location.reload();
  }).finally(() => {
    ticket.value = '';
    busy.value = false;
  });
}
onMounted(async () => {
  if (!verify) return;
  try {
    const nonce = new URLSearchParams(location.search).get('nonce');
    if (!props.info.site_key || !nonce)
      throw Error('请从 Telegram 私聊中的最新验证按钮打开此页面。');
    const tg = await telegram();
    async function offline() {
      try {
        const status = await api('verify', {
          initData: tg.initData,
          nonce,
          load_failed: true,
        });
        if (status.fallback) {
          fallback.value = true;
          error.value = '';
          setTimeout(() => tg.close(), 1400);
        }
      } catch {
        error.value = '组件无法加载，请检查网络后重新打开验证页。';
      }
    }
    const widget = await cloudflare().catch(() => null);
    if (!widget) return offline();
    widget.render('#turnstile', {
      size: window.innerWidth < 370 ? 'compact' : 'normal',
      'error-callback': (code: string) => {
        error.value = widgetError(code);
        return true;
      },
      sitekey: props.info.site_key,
      action: 'relay',
      cData: nonce,
      callback: async (token: string) => {
        try {
          const status = await api('verify', {
            initData: tg.initData,
            nonce,
            token,
          });
          if (status.fallback) {
            fallback.value = true;
            setTimeout(() => tg.close(), 1400);
            return;
          }
          verified.value = true;
          setTimeout(() => tg.close(), 1200);
        } catch (e: any) {
          error.value = e.message;
          notify(e.message);
        }
      },
    });
  } catch (e: any) {
    error.value = e.message;
  }
});
</script>
<template>
  <div v-if="verify" class="grid min-h-screen place-items-center">
    <section
      class="panel text-center grid justify-items-center gap-3 max-w-full"
    >
      <ShieldCheck class="mx-auto text-emerald-600 mb-3" />
      <h2>
        {{
          fallback
            ? '已切换备用题，请返回聊天验证'
            : verified
              ? '验证通过，可以返回聊天'
              : '安全验证'
        }}
      </h2>
      <div id="turnstile" />
      <p>{{ error }}</p>
    </section>
  </div>
  <main v-else class="access">
    <div class="access-form">
      <div
        class="mb-6 flex items-center justify-center gap-2.5 text-lg font-semibold tracking-tight"
      >
        <span class="brand-mark"><Send /></span>Relay Desk
      </div>
      <Card class="gap-0 px-6 sm:px-8 sm:py-8">
        <form @submit.prevent="login('password')">
          <h1>{{ info.initialized ? '欢迎回来' : '初始化工作台' }}</h1>
          <p>
            {{
              info.initialized
                ? '登录你的私人客服工作台'
                : '创建唯一管理员账号，随后连接 Telegram 机器人。'
            }}
          </p>
          <label v-if="!info.initialized"
            >一次性安装码
            <div class="field">
              <KeyRound /><Input
                type="password"
                required
                v-model="form.code"
                placeholder="输入服务器生成的安装码"
              />
            </div>
            <small>在部署目录运行</small
            ><code
              >docker compose exec relay python store.py setup-code</code
            ></label
          >
          <label
            >管理员账号
            <div class="field">
              <UserRound /><Input
                required
                autocomplete="username"
                v-model="form.name"
                placeholder="输入账号"
              /></div
          ></label>
          <label
            >密码
            <div class="field">
              <LockKeyhole /><Input
                required
                minlength="12"
                type="password"
                :autocomplete="
                  info.initialized ? 'current-password' : 'new-password'
                "
                v-model="form.password"
                :placeholder="info.initialized ? '输入密码' : '至少 12 位字符'"
              /></div
          ></label>
          <label v-if="info.totp"
            >动态码或恢复码<Input
              v-model="form.otp"
              autocomplete="one-time-code"
          /></label>
          <Button type="submit" class="w-full mt-6" :disabled="busy"
            >{{ info.initialized ? '登录' : '创建工作台' }}<ArrowRight
          /></Button>
          <div class="flex gap-3 mt-3">
            <Button
              class="flex-1"
              type="button"
              v-if="info.passkey"
              variant="outline"
              :disabled="busy"
              @click="login('passkey')"
              ><Fingerprint />通行密钥</Button
            ><Button
              class="flex-1"
              type="button"
              v-if="info.telegram"
              variant="outline"
              :disabled="busy"
              @click="login('telegram')"
              ><Send />Telegram</Button
            >
          </div>
          <p v-if="ticket">
            请在 Telegram 中确认登录，核对 {{ ticket.slice(0, 6) }}
          </p>
        </form>
      </Card>
    </div>
  </main>
</template>
