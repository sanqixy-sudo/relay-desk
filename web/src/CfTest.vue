<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue';
import { ShieldCheck, CircleAlert, LoaderCircle } from 'lucide-vue-next';
import Button from './components/ui/button/Button.vue';
import { api } from './api';
import { cloudflare, widgetError } from './widgets';
const props = defineProps<{ config: any }>();
const container = ref<HTMLElement>();
const message = ref('');
const stage = ref<'idle' | 'running' | 'ok' | 'error'>('idle');
let generation = 0,
  widget: any,
  id: string | undefined,
  timer: number;
function reset() {
  generation++;
  clearTimeout(timer);
  if (id !== undefined) widget.remove(id);
  id = undefined;
  container.value?.replaceChildren();
  stage.value = 'idle';
  message.value = '';
}
watch(
  () => [
    props.config.public_url,
    props.config.site_key,
    props.config.cf_secret,
  ],
  reset,
);
onBeforeUnmount(reset);
async function test() {
  reset();
  const current = generation;
  stage.value = 'running';
  message.value = '正在检查域名并加载 Cloudflare…';
  function finish(text: string, ok = false) {
    if (current !== generation) return;
    reset();
    stage.value = ok ? 'ok' : 'error';
    message.value = text;
  }
  const { public_url, site_key, cf_secret } = props.config;
  const draft = { public_url, site_key, cf_secret };
  timer = window.setTimeout(() => finish('测试超时，请重新测试'), 300000);
  try {
    const probe = await api('cf-test', draft);
    if (current !== generation) return;
    widget = await cloudflare();
    if (current !== generation) return;
    message.value = '请完成下方人机验证';
    id = widget.render(container.value, {
      sitekey: probe.site_key,
      action: 'desk_test',
      cData: probe.nonce,
      retry: 'never',
      size: container.value!.clientWidth < 300 ? 'compact' : 'normal',
      'error-callback': (code: string) => {
        finish(widgetError(code));
        return true;
      },
      'timeout-callback': () => finish('验证超时，请重新测试'),
      'expired-callback': () => finish('验证已过期，请重新测试'),
      callback: async (token: string) => {
        if (current !== generation) return;
        message.value = '组件验证完成，正在由服务器核验…';
        try {
          const result = await api('cf-test', {
            ...draft,
            nonce: probe.nonce,
            token,
          });
          if (!result.ok) throw Error('服务器未确认验证结果');
          finish(
            '测试通过 · ' +
              result.hostname +
              ' 的组件与服务端核验均正常。修改配置后请保存。',
            true,
          );
        } catch (e: any) {
          finish(e.message);
        }
      },
    });
  } catch (e: any) {
    finish(e.message || '无法加载验证组件');
  }
}
</script>
<template>
  <div class="actions">
    <Button variant="outline" @click="test" :disabled="stage === 'running'">
      <LoaderCircle
        v-if="stage === 'running'"
        class="animate-spin"
      /><ShieldCheck v-else /> 测试 CF 验证
    </Button>
    <Button v-if="stage === 'running'" variant="ghost" @click="reset"
      >取消</Button
    >
  </div>
  <p>可在保存前测试当前填写的配置。测试不会放行访客或发送消息。</p>
  <div
    v-if="message"
    role="status"
    class="flex items-center gap-2 mt-3"
    :class="{
      'text-red-500': stage === 'error',
      'text-emerald-600': stage === 'ok',
    }"
  >
    <CircleAlert v-if="stage === 'error'" /><ShieldCheck
      v-if="stage === 'ok'"
    />{{ message }}
  </div>
  <div ref="container" class="mt-3"></div>
</template>
