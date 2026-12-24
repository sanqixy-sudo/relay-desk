<script setup lang="ts">
import TelegramIdentity from './TelegramIdentity.vue';
import Avatar from './Avatar.vue';
import Contact from './Contact.vue';
import { ref, watch, nextTick, onMounted } from 'vue';
import { api, notify } from './api';
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { Input } from '@/components/ui/input';
import Button from './components/ui/button/Button.vue';
import {
  Paperclip,
  Send,
  ArrowLeft,
  Inbox,
  Pin,
  Search,
  Undo2,
  Reply,
  MessageCircle,
  ShieldAlert,
  X,
} from 'lucide-vue-next';
const props = defineProps<{
  page: number;
  version: number;
  quick: string;
  entry: string;
  target: number;
}>();
const emit = defineEmits(['go']);
const users = ref<any[]>([]),
  messages = ref<any[]>([]),
  queue = ref<any[]>([]),
  selected = ref<any>(),
  reply = ref<any>(),
  file = ref<File>();
const offset = ref(0),
  history = ref<HTMLElement>(),
  upload = ref<HTMLInputElement>(),
  search = ref(''),
  text = ref(''),
  busy = ref(false);
const detail = ref(0);
const view = ref(
  props.page === 9 ? 'blocked' : props.entry === 'unread' ? 'unread' : 'all',
);
const tag = ref(''),
  tags = ref<string[]>([]),
  picked = ref<number[]>([]),
  keyword = ref(''),
  zoom = ref(''),
  filterOpen = ref(false);
const groups = {
  blocked: '黑名单',
  trusted: '白名单',
  muted: '禁言',
  exempt: '免验证',
};
const filters = {
  all: '全部',
  unread: '未读',
  pinned: '置顶',
  blocked: '屏蔽',
};
async function batch(field: string, value: any) {
  if (field === 'tag') value = prompt('设置标签，留空清除');
  if (
    value === null ||
    !picked.value.length ||
    !confirm('确认更新 ' + picked.value.length + ' 位联系人？')
  )
    return;
  await api('bulk', { ids: picked.value, field, value });
  picked.value = [];
  tags.value = await api('tags');
  await refresh();
  notify('已批量更新');
}
function toggleAll() {
  picked.value =
    picked.value.length === users.value.length
      ? []
      : users.value.map((u) => u.user_id);
}
onMounted(async () => {
  tags.value = await api('tags');
});
onMounted(async () => {
  if (!Number.isSafeInteger(props.target) || props.target <= 0) return;
  if (props.entry === 'contact') detail.value = props.target;
  if (props.entry === 'chat') await choose(await api('users/' + props.target));
});
function back() {
  if (zoom.value) {
    zoom.value = '';
    return true;
  }
  if (filterOpen.value) {
    filterOpen.value = false;
    keyword.value = '';
    return true;
  }
  if (detail.value) {
    detail.value = 0;
    return true;
  }
  if (selected.value && props.page === 1) {
    choose(null);
    return true;
  }
  return false;
}
defineExpose({ back });
async function changed(u: any) {
  if (selected.value?.user_id === u.user_id) selected.value = u;
  tags.value = await api('tags');
  await refresh();
}
function openChat(u: any) {
  detail.value = 0;
  return choose(u);
}
function name(u: any) {
  return (
    u.note ||
    [u.first_name, u.last_name].filter(Boolean).join(' ') ||
    u.username ||
    String(u.user_id)
  );
}
async function scroll() {
  await nextTick();
  if (history.value) history.value.scrollTop = history.value.scrollHeight;
}
let revision = 0;
async function refresh() {
  const request = ++revision;
  if (props.page === 3) {
    queue.value = await api('queue?offset=' + offset.value);
    return;
  }
  const nextUsers = await api(
    'users?tag=' +
      encodeURIComponent(tag.value) +
      '&view=' +
      view.value +
      '&q=' +
      encodeURIComponent(search.value) +
      '&offset=' +
      offset.value,
  );
  if (request !== revision) return;
  users.value = nextUsers;
  const u = selected.value;
  if (!u || props.page !== 1) return;
  const updated = nextUsers.find((item: any) => item.user_id === u.user_id);
  if (updated) Object.assign(u, updated);
  const items = await api(
    keyword.value.trim()
      ? 'search/' + u.user_id + '?q=' + encodeURIComponent(keyword.value.trim())
      : 'messages/' + u.user_id,
  );
  if (request !== revision || u !== selected.value) return;
  if (
    messages.value.at(-1)?.id !== items.at(-1)?.id ||
    messages.value.length === 0
  ) {
    messages.value = items;
    await scroll();
  } else if (items.length) {
    const start =
      items.length < 100
        ? 0
        : messages.value.findIndex((m) => m.id >= items[0].id);
    messages.value.splice(Math.max(0, start), messages.value.length, ...items);
  }
  if (users.value.find((x) => x.user_id === u.user_id)?.unread_count)
    await edit(u, { read: true }, false);
}
watch(() => props.version, refresh, { immediate: true });
watch(
  () => props.page,
  () => {
    offset.value = 0;
    view.value = props.page === 9 ? 'blocked' : 'all';
    tag.value = '';
    picked.value = [];
    refresh();
  },
);
watch(keyword, () => {
  messages.value = [];
  refresh();
});
watch([search, view, tag, offset], () => {
  picked.value = [];
});
watch([search, view, tag], () => {
  offset.value = 0;
  refresh();
});
async function choose(u: any) {
  if (selected.value?.user_id !== u?.user_id) {
    filterOpen.value = false;
    keyword.value = '';
    text.value = '';
    file.value = undefined;
    reply.value = null;
    messages.value = [];
  }
  selected.value = u;
  if (u?.unread_count) await edit(u, { read: true }, false);
  if (props.page !== 1) emit('go', 1);
  else await refresh();
}
async function edit(u: any, data: any, reload = true) {
  await api('users/' + u.user_id, data);
  if (reload) {
    notify('已更新联系人');
    await refresh();
  }
}
async function more() {
  const older = await api(
    'messages/' + selected.value.user_id + '?before=' + messages.value[0].id,
  );
  if (!older.length) notify('已到最早的记录');
  messages.value.unshift(...older);
}
async function send() {
  if (busy.value || (!file.value && !text.value.trim())) return;
  busy.value = true;
  try {
    const data = new FormData();
    data.set('text', text.value);
    if (reply.value) data.set('reply', reply.value.id);
    if (file.value) data.set('file', file.value);
    await api('send/' + selected.value.user_id, data);
    text.value = '';
    file.value = undefined;
    reply.value = null;
    if (upload.value) upload.value.value = '';
    await refresh();
  } finally {
    busy.value = false;
  }
}
async function retract(id: number) {
  if (confirm('撤回这条消息？')) {
    const result = await api('retract/' + id, {});
    messages.value = messages.value.filter((m) => m.id !== id);
    if (reply.value?.id === id) reply.value = null;
    notify(result.clean ? '已撤回' : '对方消息已撤回，管理员端可能仍有副本');
    await refresh();
  }
}
async function review(item: any, action: string) {
  if (
    ['delete', 'block'].includes(action) &&
    !confirm('确认删除这条消息' + (action === 'block' ? '并屏蔽用户？' : '？'))
  )
    return;
  await api('queue/' + item.uid + '/' + item.mid + '/' + action, {});
  await refresh();
  notify('已处理');
}
function media(m: any) {
  return '/api/v1/media/' + m.id;
}
</script>
<template>
  <Contact
    v-if="detail"
    :key="detail"
    :uid="detail"
    @close="detail = 0"
    @changed="changed"
    @chat="openChat"
  />
  <button
    v-if="zoom"
    aria-label="关闭图片"
    class="fixed inset-0 z-50 bg-black/80 flex items-center justify-center"
    @click="zoom = ''"
    @keydown.esc="zoom = ''"
  >
    <img class="max-h-[95dvh] max-w-full object-contain" :src="zoom" />
  </button>
  <template v-if="page === 3">
    <div class="intro">
      <div>
        <h2>待处理消息</h2>
        <p>放行后会重新投递给 Telegram 管理员。标记误判同时放行。</p>
      </div>
    </div>
    <section
      v-for="item in queue"
      :key="item.uid + '-' + item.mid"
      class="panel mb-4"
    >
      <div class="row">
        <button
          class="min-w-0 truncate text-[var(--foreground)]"
          @click="detail = item.uid"
        >
          {{ item.note || item.first_name || '用户' }} · {{ item.uid }} · 详情</button
        ><b class="badge">{{
          item.status === 'held'
            ? item.category === '待人工审核'
              ? item.category
              : item.category +
                ' · ' +
                item.score +
                ' 分 · ' +
                (item.score >= 90
                  ? '高风险'
                  : item.score >= 60
                    ? '中风险'
                    : '低风险')
            : '投递失败'
        }}</b
        ><small>{{ item.created_at }}</small>
      </div>
      <p v-if="item.tag || item.username || item.kind !== 'text'">
        {{ item.username ? '@' + item.username : '' }} {{ item.tag }} ·
        {{ item.kind }}
      </p>
      <img
        v-if="item.photo"
        loading="lazy"
        class="rounded-xl max-h-48 my-3 cursor-zoom-in"
        :src="'/api/v1/photo/' + item.uid + '/' + item.photo"
        @click="zoom = '/api/v1/photo/' + item.uid + '/' + item.photo"
      />
      <p v-if="item.recall" class="my-2">{{ item.recall }}</p>
      <p v-if="item.size > 1" class="badge">
        共 {{ item.size }} 条连续消息，以下操作处理整组
      </p>
      <div class="pre my-4">{{ item.text }}</div>
      <p>{{ item.reason }}</p>
      <div class="actions">
        <Button @click="review(item, 'release')">{{
          item.status === 'held' ? '放行补发' : '重试'
        }}</Button><Button
          variant="outline"
          v-if="item.status === 'held'"
          @click="review(item, 'mistake')"
          >误判并放行</Button
        >
        <Button
          v-if="item.status === 'held'"
          variant="outline"
          @click="review(item, 'whitelist')"
          >加入白名单并放行</Button
        ><Button variant="ghost" @click="review(item, 'delete')">删除</Button
        ><Button variant="destructive" @click="review(item, 'block')"
          >拉黑</Button
        >
      </div>
    </section>
    <section class="panel empty" v-if="!queue.length">
      <ShieldAlert />没有待处理消息
    </section>
  </template>
  <template v-else>
    <div
      class="chat panel"
      :class="{ directory: page !== 1, chosen: selected && page === 1 }"
    >
      <section class="contacts">
        <div class="relative">
          <Search
            class="pointer-events-none absolute left-3 top-2.5 text-muted-foreground"
          /><Input
            class="pl-9"
            v-model="search"
            aria-label="搜索联系人"
            placeholder="搜索姓名、ID、备注"
          />
        </div>
        <Tabs v-model="view" class="my-3">
          <TabsList class="filters w-full max-w-sm">
            <TabsTrigger
              v-for="(label, k) in page === 9 ? groups : filters"
              :key="k"
              :value="k"
              >{{ label }}</TabsTrigger
            >
          </TabsList>
        </Tabs>
        <template v-if="page !== 1">
          <div class="actions">
            <select v-model="tag">
              <option value="">全部标签</option>
              <option v-for="label in tags" :key="label">{{ label }}</option>
            </select>
            <Button variant="outline" @click="toggleAll">{{
              picked.length === users.length ? '取消全选' : '选择本页'
            }}</Button>
          </div>
          <div class="actions inset" v-if="picked.length">
            <strong>已选 {{ picked.length }}</strong>
            <Button variant="outline" @click="batch('tag', '')">标签</Button>
            <Button
              variant="outline"
              @click="batch('trusted', view !== 'trusted')"
              >{{ view === 'trusted' ? '移出' : '加入' }}白名单</Button
            >
            <Button
              variant="outline"
              @click="batch('verify_exempt', view !== 'exempt')"
              >{{ view === 'exempt' ? '恢复验证' : '免验证' }}</Button
            >
            <Button
              variant="outline"
              v-if="view === 'muted'"
              @click="batch('unmute', true)"
              >解除禁言</Button
            >
            <Button
              variant="destructive"
              @click="batch('blocked', view !== 'blocked')"
              >{{ view === 'blocked' ? '解除屏蔽' : '屏蔽' }}</Button
            >
          </div>
        </template>
        <div class="empty" v-if="!users.length"><Inbox />暂无联系人</div>
        <div
          v-for="u in users"
          :key="u.user_id"
          class="person"
          :class="{ current: selected?.user_id === u.user_id }"
        >
          <input
            v-if="page !== 1"
            type="checkbox"
            v-model="picked"
            :value="u.user_id"
            :aria-label="'选择 ' + name(u)"
          />
          <button
            @click="choose(u)"
            class="flex items-center gap-3 text-left min-w-0 w-full"
          >
            <Avatar :user="u" />
            <div class="grow min-w-0">
              <div class="flex items-center gap-2">
                <strong class="truncate grow">{{ name(u) }}</strong><small
                  v-if="u.last_time"
                  >{{ u.last_time.slice(11, 16) }}</small
                >
              </div>
              <small
                v-if="u.blocked || u.trusted || u.username || u.tag"
                class="block truncate"
                >{{ u.blocked ? '已屏蔽 ' : '' }}{{ u.trusted ? '白名单 ' : ''
                }}{{ u.username ? '@' + u.username : '' }} {{ u.tag }}</small
              >
              <p class="truncate">
                {{
                  page === 1
                    ? u.preview || u.kind || u.user_id
                    : [
                        u.user_id,
                        u.username ? '@' + u.username : '',
                        u.tag,
                      ].join(' ')
                }}
              </p>
            </div>
            <Pin v-if="u.pinned" /><b v-if="u.unread_count">{{
              u.unread_count
            }}</b
            ><MessageCircle v-if="page !== 1" />
          </button>
          <Button
            variant="outline"
            v-if="page !== 1"
            @click="detail = u.user_id"
            >详情</Button
          >
        </div>
        <div class="actions" v-if="users.length === 100 || offset">
          <Button
            variant="outline"
            :disabled="!offset"
            @click="
              offset -= 100;
              refresh();
            "
            >上一页</Button
          ><Button
            variant="outline"
            :disabled="users.length < 100"
            @click="
              offset += 100;
              refresh();
            "
            >下一页</Button
          >
        </div>
      </section>
      <section class="thread" v-if="page === 1">
        <template v-if="selected">
          <div class="thread-title">
            <Button
              variant="ghost"
              class="mobile"
              size="icon"
              aria-label="返回列表"
              @click="choose(null)"
              ><ArrowLeft
            /></Button>
            <button
              class="shrink-0"
              aria-label="打开联系人详情"
              @click="detail = selected.user_id"
            >
              <Avatar :user="selected" />
            </button>
            <TelegramIdentity :user="selected" :name="name(selected)">
              <button
                class="min-w-0 truncate font-semibold"
                :title="name(selected)"
                @click="detail = selected.user_id"
              >
                {{ name(selected) }}
              </button>
            </TelegramIdentity>
            <Button
              variant="ghost"
              aria-label="搜索消息"
              size="icon-sm"
              @click="
                filterOpen = !filterOpen;
                keyword = '';
              "
              ><Search
            /></Button>
            <Button
              variant="outline"
              size="sm"
              @click="detail = selected.user_id"
              >详情</Button
            >
          </div>
          <div v-if="filterOpen" class="p-2">
            <input
              v-model="keyword"
              maxlength="250"
              placeholder="搜索本会话，最多展示最近 100 条"
            />
          </div>
          <div class="history" ref="history">
            <p v-if="keyword && !messages.length" class="empty">
              未找到相关消息
            </p>
            <Button
              v-if="!keyword && messages.length >= 100"
              variant="outline"
              @click="more"
              >更早消息</Button
            >
            <template v-for="(m, index) in messages" :key="m.id">
              <div
                v-if="
                  !index ||
                  messages[index - 1].created_at.slice(0, 10) !==
                    m.created_at.slice(0, 10)
                "
                class="date-marker"
              >
                <small>{{ m.created_at.slice(0, 10) }}</small>
              </div>
              <div :class="['bubble', { own: m.direction === 'admin' }]">
                <div v-if="m.retracted_at">已撤回</div>
                <div v-else class="pre">
                  <template v-if="m.file_id"
                    ><img
                      v-if="['photo', 'sticker'].includes(m.kind)"
                      loading="lazy"
                      class="cursor-zoom-in"
                      @click="zoom = media(m)"
                      :src="media(m)"
                    /><audio
                      v-else-if="['voice', 'audio'].includes(m.kind)"
                      controls
                      preload="none"
                      :src="media(m)"
                    /><video
                      v-else-if="m.kind === 'video'"
                      :src="media(m)"
                      controls
                      preload="none"
                    /><a v-else :href="media(m)" download>下载文件</a></template
                  >{{ m.text || (!m.file_id ? m.kind : '') }}
                </div>
                <small
                  ><time :title="m.created_at">{{
                    m.created_at.slice(11, 16)
                  }}</time>
                  {{ m.assessment }}
                  <button
                    v-if="m.retry"
                    @click="
                      review(
                        { uid: selected.user_id, mid: m.user_message_id },
                        'release',
                      )
                    "
                  >
                    重试
                  </button>
                  {{ m.delivery_status === 'failed' ? '投递失败' : ''
                  }}<button
                    v-if="!m.retracted_at"
                    title="引用"
                    @click="reply = m"
                  >
                    <Reply /></button
                  ><button
                    v-if="m.direction === 'admin' && !m.retracted_at"
                    title="撤回"
                    @click="retract(m.id)"
                  >
                    <Undo2 /></button
                ></small></div
            ></template>
          </div>
          <p v-if="selected.blocked" class="p-4">
            此用户已屏蔽，可在详情中解除。
          </p>
          <div v-else class="composer">
            <p
              v-if="reply"
              @click="reply = null"
              class="truncate cursor-pointer"
            >
              取消引用 · {{ reply.text || reply.kind }}
            </p>
            <button v-if="file" @click="file = undefined">
              {{ file.name }} <X />
            </button>
            <textarea
              v-model="text"
              rows="2"
              placeholder="输入消息，Enter 发送，Shift + Enter 换行"
              @keydown.enter.exact="
                (e) => {
                  if (!e.isComposing) {
                    e.preventDefault();
                    send();
                  }
                }
              "
            />
            <div class="flex items-center gap-2">
              <input
                type="file"
                hidden
                ref="upload"
                @change="file = upload?.files?.[0]"
              /><Button
                variant="ghost"
                size="icon"
                aria-label="添加附件"
                @click="upload?.click()"
                ><Paperclip /></Button
              ><select
                class="min-w-0"
                @change="
                  (e) => {
                    const s = e.target as HTMLSelectElement;
                    text = s.value;
                    s.value = '';
                  }
                "
              >
                <option value="">快捷回复</option>
                <option v-for="q in quick.split('\n')" :key="q">
                  {{ q }}
                </option></select
              ><Button :disabled="busy" @click="send"><Send />发送</Button>
            </div>
          </div>
        </template>
        <div v-else class="empty h-full">
          <MessageCircle />选择联系人开始对话
        </div>
      </section>
    </div>
  </template>
  <div v-if="page === 3 && (queue.length === 100 || offset)" class="actions">
    <Button
      :disabled="!offset"
      @click="
        offset -= 100;
        refresh();
      "
      >上一页</Button
    ><Button
      :disabled="queue.length < 100"
      @click="
        offset += 100;
        refresh();
      "
      >下一页</Button
    >
  </div>
</template>
