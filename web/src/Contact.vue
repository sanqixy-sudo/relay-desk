<script setup lang="ts">
import { ref, onMounted, onBeforeUnmount } from 'vue';
import { Copy, X, ExternalLink } from 'lucide-vue-next';
import { api, notify, toast } from './api';
import Button from './components/ui/button/Button.vue';
import Avatar from './Avatar.vue';
const props = defineProps<{ uid: number }>();
const emit = defineEmits(['close', 'changed', 'chat']);
const person = ref<any>(),
  draft = ref<any>({}),
  busy = ref(false);
const dialog = ref<HTMLDialogElement>();
const flags = {
  pinned: '置顶',
  trusted: '广告白名单',
  verify_exempt: '免验证',
  blocked: '屏蔽',
};
async function fetchPerson() {
  const data = await api('users/' + props.uid);
  person.value = data;
  draft.value = { ...data };
}
onMounted(() => {
  dialog.value?.showModal();
  return fetchPerson();
});
onBeforeUnmount(() => dialog.value?.close());
async function update(change?: any) {
  const data = change || {};
  if (!change) {
    for (const field of ['note', 'tag', ...Object.keys(flags)]) {
      if (draft.value[field] !== person.value[field])
        data[field] = draft.value[field];
    }
    if (
      draft.value.verify_interval_minutes !==
      person.value.verify_interval_minutes
    )
      data.interval = draft.value.verify_interval_minutes;
  }
  if (data.reverify && !confirm('取消免验证并要求下次来信重新验证？')) return;
  if (data.blocked && !confirm('确认屏蔽此联系人？')) return;
  busy.value = true;
  try {
    await api('users/' + props.uid, data);
    await fetchPerson();
    emit('changed', person.value);
    notify('联系人已更新');
  } finally {
    busy.value = false;
  }
}
async function copy() {
  await navigator.clipboard.writeText(String(props.uid));
  notify('已复制 Telegram ID');
}
</script>
<template>
  <dialog
    ref="dialog"
    class="drawer"
    aria-label="联系人详情"
    @cancel.prevent="emit('close')"
    @click.self="emit('close')"
  >
    <div v-if="toast" class="toast" role="status">{{ toast }}</div>
    <div class="drawer-body">
      <div class="flex items-center justify-between">
        <h2>联系人详情</h2>
        <Button variant="ghost" aria-label="关闭详情" @click="emit('close')"
          ><X
        /></Button>
      </div>
      <template v-if="person">
        <div class="flex gap-3 items-center mt-4">
          <Avatar :user="person" />
          <div class="min-w-0 grow">
            <strong class="truncate block"
              >{{ person.first_name }} {{ person.last_name }}</strong
            >
            <a
              class="flex gap-1 items-center text-[var(--foreground)]"
              target="_blank"
              rel="noopener noreferrer"
              :href="
                person.username
                  ? 'https://t.me/' + person.username
                  : 'tg://user?id=' + uid
              "
              >{{ person.username ? '@' + person.username : 'Telegram 主页' }}
              <ExternalLink
            /></a>
          </div>
          <button class="flex gap-1 items-center" @click="copy">
            {{ uid }} <Copy />
          </button>
        </div>
        <div class="actions">
          <Button @click="emit('chat', person)">打开会话</Button
          ><span class="badge">{{ person.verification }}</span
          ><span v-if="person.trusted" class="badge">白名单</span>
        </div>
        <div class="actions" v-if="person.muted_until > Date.now() / 1000">
          <p>
            禁言至 {{ new Date(person.muted_until * 1000).toLocaleString() }}
          </p>
          <Button variant="outline" @click="update({ unmute: true })"
            >解除禁言</Button
          >
        </div>
        <div class="contact-stats">
          <div
            v-for="(label, k) in {
              messages: '消息',
              held: '隔离',
              mistakes: '误判',
            }"
            :key="k"
          >
            <strong>{{ person.counts[k] }}</strong><small>{{ label }}</small>
          </div>
        </div>
        <p>首次联系 · {{ person.created_at }}</p>
        <p>最近活动 · {{ person.last_time || person.updated_at }}</p>
        <p>
          最近验证 · {{ person.verified_at || '暂无' }} · 失败
          {{ person.failed_attempts || 0 }} 次
        </p>
        <p v-if="person.locked_until">锁定至 {{ person.locked_until }}</p>
        <div class="grid sm:grid-cols-2 gap-x-3">
          <label>备注<input maxlength="250" v-model="draft.note" /></label
          ><label>标签<input maxlength="250" v-model="draft.tag" /></label>
        </div>
        <label
          >验证间隔（分钟）<input
            type="number"
            min="0"
            max="43200"
            v-model="draft.verify_interval_minutes"
            placeholder="留空沿用全局设置"
        /></label>
        <div class="actions">
          <label v-for="(title, key) in flags" :key="key"
            ><input
              type="checkbox"
              v-model="draft[key]"
              :true-value="1"
              :false-value="0"
            />
            {{ title }}</label
          >
        </div>
        <div class="actions">
          <Button :disabled="busy" @click="update()">保存</Button>
          <Button
            :disabled="busy"
            variant="outline"
            @click="update({ unlock: true })"
            >解锁验证</Button
          >
          <Button
            :disabled="busy"
            variant="outline"
            @click="update({ reverify: true })"
            >要求重新验证</Button
          >
        </div>
        <details open>
          <summary>近期消息</summary>
          <p class="pre" v-for="m in person.recent" :key="m.created_at">
            <small
              >{{ m.created_at }} ·
              {{ m.direction === 'admin' ? '我' : '对方' }}</small
            ><br />{{ m.text || m.kind }}
          </p>
          <p v-if="!person.recent.length">暂无消息</p>
        </details>
        <details>
          <summary>广告复核记录</summary>
          <p class="pre" v-for="r in person.reviews" :key="r.mid">
            {{ r.created_at }} · {{ r.score }} 分 · {{ r.action }}<br />{{
              r.reason
            }}
          </p>
          <p v-if="!person.reviews.length">暂无复核</p>
        </details>
        <details>
          <summary>最近操作</summary>
          <p v-for="(e, i) in person.events" :key="i">
            {{ e.created_at }} · {{ e.event }}
          </p>
        </details>
      </template>
    </div>
  </dialog>
</template>
