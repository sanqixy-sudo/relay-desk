<script setup lang="ts">
import { computed, onBeforeUnmount, ref, useId, watch } from 'vue';
import { useEventListener } from '@vueuse/core';
import { Copy, Eye, EyeOff, LoaderCircle } from 'lucide-vue-next';
import Button from './components/ui/button/Button.vue';
import { api, notify, run } from './api';

const props = defineProps<{
  field: 'token' | 'api_key' | 'fallback_key' | 'cf_secret' | 'remote_secret';
  label: string;
  saved: boolean;
  placeholder: string;
  hint: string;
}>();
const draft = defineModel<string>();
const id = useId();
const visible = ref('');
const loading = ref(false);
const name = computed(() =>
  props.field === 'token' ? '机器人 Token' : props.label,
);
const action = computed(() => (visible.value ? '隐藏' : '查看') + name.value);
let timer: number | undefined;
let generation = 0;

function hide() {
  generation++;
  window.clearTimeout(timer);
  visible.value = '';
  loading.value = false;
}
watch([draft, () => props.saved], hide);
useEventListener(document, 'visibilitychange', hide);
useEventListener(window, 'pagehide', hide);
onBeforeUnmount(hide);

async function toggle() {
  if (visible.value) return hide();
  const current = ++generation;
  loading.value = true;
  try {
    // Never put a revealed credential in the editable settings payload.
    const value =
      draft.value || (await api('settings/reveal/' + props.field, {})).value;
    if (current !== generation || document.hidden) return;
    visible.value = value;
    timer = window.setTimeout(hide, 30000);
  } finally {
    if (current === generation) loading.value = false;
  }
}
async function copy() {
  try {
    await navigator.clipboard.writeText(visible.value);
    notify('已复制' + name.value);
  } catch {
    notify('无法使用剪贴板，请选中下方内容手动复制');
  }
}
</script>

<template>
  <label :for="id">{{ label }}</label>
  <div class="flex items-end gap-2">
    <input
      :id="id"
      v-model="draft"
      type="password"
      autocomplete="off"
      spellcheck="false"
      :placeholder="saved ? '••••••••  已保存' : placeholder"
    />
    <Button
      type="button"
      size="icon"
      variant="outline"
      :disabled="loading || (!saved && !draft)"
      :title="action"
      :aria-label="action"
      :aria-expanded="!!visible"
      @click="run(toggle)"
    >
      <LoaderCircle v-if="loading" class="animate-spin" />
      <EyeOff v-else-if="visible" />
      <Eye v-else />
    </Button>
  </div>
  <p v-if="saved && !draft">{{ hint }}</p>
  <div v-if="visible" class="mt-2 min-w-0 rounded-md border bg-muted/40 p-3">
    <div class="flex items-center justify-between gap-2">
      <small>{{ draft ? '当前输入' : '已保存的值' }} · 30 秒后隐藏</small>
      <Button
        type="button"
        variant="outline"
        size="sm"
        :aria-label="'复制' + name"
        @click="copy"
      >
        <Copy />复制
      </Button>
    </div>
    <code class="mt-2 block select-all break-all whitespace-pre-wrap">{{
      visible
    }}</code>
  </div>
</template>
