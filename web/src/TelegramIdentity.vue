<script setup lang="ts">
import { computed } from 'vue';
import { Copy, ExternalLink } from 'lucide-vue-next';
import { notify } from './api';

const props = defineProps<{
  user: {
    user_id: number;
    username?: string | null;
    blocked?: boolean | number;
  };
  name: string;
}>();
const username = computed(() => {
  const raw = (props.user.username || '').replace(/^@/, '');
  return /^[a-zA-Z0-9_]{1,32}$/.test(raw) ? raw : '';
});
const url = computed(() => 'https://t.me/' + username.value);
function openProfile(event: MouseEvent) {
  const app = (window as any).Telegram?.WebApp;
  if (
    location.pathname !== '/mini' ||
    !app?.openTelegramLink ||
    event.ctrlKey ||
    event.metaKey ||
    event.shiftKey
  )
    return;
  try {
    app.openTelegramLink(url.value);
    event.preventDefault();
  } catch {
    // Older Telegram clients can still follow the normal HTTPS link.
  }
}
async function copyId() {
  const id = String(props.user.user_id);
  try {
    await navigator.clipboard.writeText(id);
    notify('已复制 Telegram ID');
  } catch {
    window.prompt('请手动复制 Telegram ID', id);
  }
}
</script>
<template>
  <div class="min-w-0 grow">
    <div class="flex min-w-0 items-center gap-2">
      <slot
        ><strong class="truncate" :title="name">{{ name }}</strong></slot
      >
      <a
        v-if="username"
        :href="url"
        target="_blank"
        rel="noopener noreferrer"
        :title="'在 Telegram 打开 @' + username"
        class="inline-flex min-w-0 max-w-[60%] shrink-[0.5] items-center gap-1 text-[13px] text-sky-700 hover:underline dark:text-sky-400"
        @click="openProfile"
      >
        <span class="truncate">@{{ username }}</span
        ><ExternalLink class="hidden size-3 sm:block" />
      </a>
    </div>
    <div class="flex items-center gap-1.5 text-xs text-muted-foreground">
      <button
        class="inline-flex items-center gap-1.5 py-0.5 whitespace-nowrap tabular-nums hover:text-foreground"
        @click="copyId"
        title="复制 Telegram ID"
        :aria-label="'复制 Telegram ID ' + user.user_id"
      >
        TG ID {{ user.user_id }} <Copy class="size-3" />
      </button>
      <span v-if="user.blocked" class="truncate text-destructive">已屏蔽</span>
    </div>
  </div>
</template>
