<script setup lang="ts">
import { ref, computed, onMounted, onErrorCaptured } from 'vue';
import {
  ChartNoAxesCombined,
  Shield,
  Terminal,
  SlidersHorizontal,
  ScrollText,
  CloudDownload,
  MailCheck,
  Megaphone,
  LayoutDashboard,
  MessagesSquare,
  UsersRound,
  ShieldAlert,
  ScanFace,
  BrainCircuit,
  Bot,
  LockKeyhole,
  Settings2,
  LogOut,
  Sun,
  Moon,
  ArrowUpRight,
  MailOpen,
  Activity,
  ChevronRight,
  Inbox,
} from 'lucide-vue-next';
import { api, toast, notify, run } from './api';
import Button from './components/ui/button/Button.vue';
import { telegram } from './widgets';
import Operations from './Operations.vue';
import {
  SidebarProvider,
  SidebarInset,
  SidebarTrigger,
} from '@/components/ui/sidebar';
import { Separator } from '@/components/ui/separator';
import { Card } from '@/components/ui/card';
import DeskSidebar from './DeskSidebar.vue';
import Access from './Access.vue';
import Config from './Config.vue';
import Conversations from './Conversations.vue';
import Security from './Security.vue';
const isMini = location.pathname === '/mini';
const miniError = ref(''),
  otp = ref(''),
  needOtp = ref(false),
  pending = ref(false);
const conversations = ref<InstanceType<typeof Conversations>>();
const launch = new URLSearchParams(location.search);
const entry = ref(isMini ? launch.get('page') || 'home' : 'home');
const target = Number(launch.get('uid'));
const pages: Record<string, number> = {
  home: 0,
  chat: 1,
  unread: 1,
  contacts: 2,
  contact: 2,
  review: 3,
  settings: 6,
  stats: 10,
};
let tg: any;
async function miniLogin() {
  if (pending.value) return;
  pending.value = true;
  miniError.value = '';
  try {
    tg = await telegram();
    const result = await api('mini', { initData: tg.initData, otp: otp.value });
    needOtp.value = !!result.need_otp;
    if (!result.ok) return;
    page.value = Object.hasOwn(pages, entry.value) ? pages[entry.value] : 0;
    await load();
    if (!info.value.logged)
      throw Error('请在 Telegram 客户端打开并允许保存登录状态');
    tg.BackButton?.onClick(() => {
      if (sidebar.value?.close()) return;
      else if (conversations.value?.back()) return;
      else if (page.value) go(0);
      else tg.close();
    });
    tg.BackButton?.show();
  } catch (e: any) {
    miniError.value = e.message;
  } finally {
    pending.value = false;
    otp.value = '';
  }
}
const isVerify = location.pathname === '/verify';
const info = ref<any>(),
  stats = ref<any>(),
  settings = ref<any>(),
  sidebar = ref<InstanceType<typeof DeskSidebar>>(),
  version = ref(0);
const tabs = [
  '工作概览',
  '在线客服',
  '联系人',
  '隔离与重试',
  '人机验证',
  '广告识别',
  '机器人设置',
  '安全中心',
  '数据备份',
  '黑白名单',
  '数据统计',
  '命令管理',
  '防骚扰策略',
  '服务检测',
  '运行日志',
  '版本更新',
  '消息与回执',
  '群发通知',
];
const icons = [
  LayoutDashboard,
  MessagesSquare,
  UsersRound,
  ShieldAlert,
  ScanFace,
  BrainCircuit,
  Bot,
  LockKeyhole,
  Settings2,
  Shield,
  ChartNoAxesCombined,
  Terminal,
  SlidersHorizontal,
  Activity,
  ScrollText,
  CloudDownload,
  MailCheck,
  Megaphone,
];
const groups = [
  { name: '工作台', items: [0, 1, 2, 3, 9, 10, 17] },
  { name: '机器人', items: [6, 16, 11, 4, 5, 12] },
  { name: '系统', items: [13, 7, 8, 14, 15] },
];
const page = ref(0),
  dark = ref(localStorage.theme === 'dark'),
  connected = ref(false);
function theme() {
  document.documentElement.classList.toggle('dark', dark.value);
  localStorage.theme = dark.value ? 'dark' : 'light';
}
theme();
function go(i: number) {
  entry.value = 'home';
  page.value = i;
  sidebar.value?.close();
  window.scrollTo(0, 0);
}
async function refresh() {
  stats.value = await api('overview');
  version.value++;
}
function socket() {
  const ws = new WebSocket(
    (location.protocol === 'https:' ? 'wss://' : 'ws://') +
      location.host +
      '/api/v1/live',
  );
  ws.onopen = () => (connected.value = true);
  ws.onmessage = () => run(refresh);
  ws.onclose = () => {
    connected.value = false;
    setTimeout(
      () =>
        run(async () => {
          await refresh();
          socket();
        }),
      5000,
    );
  };
}
async function load() {
  info.value = await api(isVerify ? 'verify' : 'status');
  if (!info.value.logged || location.pathname === '/verify') return;
  settings.value = await api('settings');
  await refresh();
  if (!stats.value.admin) page.value = 6;
  socket();
}
onMounted(() => (isMini ? miniLogin() : run(load)));
onErrorCaptured((e) => {
  notify(e.message);
  return false;
});
const trend = computed(() =>
  Array.from({ length: 7 }, (_, i) => {
    const date = new Date();
    date.setDate(date.getDate() + i - 6);
    const day = date.toLocaleDateString('sv-SE');
    return {
      day: day.slice(5),
      n: stats.value.trend.find((d: any) => d.day === day)?.n || 0,
    };
  }),
);
const cards = computed(
  () =>
    [
      ['今日消息', stats.value.today, MessagesSquare, 1],
      ['未读消息', stats.value.unread, MailOpen, 1],
      ['全部联系人', stats.value.contacts, UsersRound, 2],
      ['待复核', stats.value.held, ShieldAlert, 3],
    ] as const,
);
function rate(a: string, b: string) {
  const x = stats.value.events[a] || 0,
    y = stats.value.events[b] || 0;
  return x + y ? Math.round((100 * x) / (x + y)) + '%' : '—';
}
async function logout() {
  await api('logout', {});
  if (isMini) {
    tg.close();
    location.replace('/mini');
    return;
  }
  location.reload();
}
</script>
<template>
  <div v-if="toast" class="toast" role="status">{{ toast }}</div>
  <div v-if="isMini && !stats" class="grid min-h-screen place-items-center p-5">
    <form class="panel grid gap-4 max-w-sm" @submit.prevent="miniLogin">
      <h2>Relay Desk · 管理员验证</h2>
      <p v-if="miniError" role="alert">{{ miniError }}</p>
      <label v-if="needOtp"
        >动态码或恢复码<input
          v-model="otp"
          autocomplete="one-time-code"
          required
      /></label>
      <p v-if="pending">正在验证 Telegram 身份…</p>
      <Button v-else-if="needOtp" type="submit">继续登录</Button>
    </form>
  </div>
  <Access v-else-if="info && (!info.logged || isVerify)" :info="info" />
  <SidebarProvider v-else-if="stats" class="shell" :class="{ mini: isMini }">
    <DeskSidebar
      ref="sidebar"
      :groups="groups"
      :icons="icons"
      :tabs="tabs"
      :page="page"
      :stats="stats"
      @go="go"
    />
    <SidebarInset class="min-w-0">
      <header class="topbar">
        <SidebarTrigger aria-label="切换导航" class="size-8" />
        <Separator
          orientation="vertical"
          class="mx-2 data-[orientation=vertical]:h-4"
        />
        <div class="hidden items-center gap-2 text-muted-foreground sm:flex">
          {{ groups.find((g) => g.items.includes(page))?.name
          }}<ChevronRight class="size-3.5" />
        </div>
        <strong>{{ tabs[page] }}</strong>
        <div class="grow" />
        <small class="hidden items-center pr-3 sm:flex"
          ><em :class="{ on: connected }" />{{
            connected ? '实时同步' : '连接中'
          }}</small
        >
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label="切换主题"
          @click="
            dark = !dark;
            theme();
          "
          ><Sun v-if="dark" /><Moon v-else
        /></Button>
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label="退出登录"
          title="退出登录"
          @click="logout"
          ><LogOut
        /></Button>
      </header>
      <div class="content" :class="{ 'inbox-page': page === 1 }">
        <template v-if="page === 0">
          <div class="intro">
            <div>
              <h1>工作概览</h1>
              <p>
                {{
                  new Date().toLocaleDateString('zh-CN', { dateStyle: 'full' })
                }}
              </p>
            </div>
            <Button @click="go(stats.admin ? 1 : 6)"
              >{{ stats.admin ? '进入客服台' : '连接机器人' }}<ArrowUpRight
            /></Button>
          </div>
          <button
            class="alert"
            v-if="stats.events['AI 故障放行']"
            @click="go(5)"
          >
            今日有 {{ stats.events['AI 故障放行'] }} 条消息因 AI
            请求异常自动放行，请检查接口。<ChevronRight />
          </button>
          <div class="metrics">
            <button
              v-for="[title, value, icon, target] in cards"
              class="panel metric"
              @click="
                go(target);
                if (title === '未读消息') entry = 'unread';
              "
              :key="title"
            >
              <div>
                <p>{{ title }}</p>
                <strong>{{ value }}</strong>
              </div>
              <i class="avatar"><component :is="icon" /></i>
            </button>
          </div>
          <div class="columns">
            <Card class="panel gap-0">
              <div class="flex items-center justify-between">
                <h2>消息趋势</h2>
                <small>近 7 天</small>
              </div>
              <div v-if="trend.some((d) => d.n)" class="chart">
                <div v-for="day in trend" :key="day.day">
                  <small>{{ day.n }}</small><i
                    :style="{
                      height:
                        Math.max(
                          2,
                          (day.n / Math.max(...trend.map((d) => d.n), 1)) * 125,
                        ) + 'px',
                    }"
                  /><small>{{ day.day }}</small>
                </div>
              </div>
              <p v-else class="empty"><MessagesSquare />近七天暂无消息</p>
            </Card>
            <Card class="panel gap-0">
              <h2>今日安全概览</h2>
              <div
                v-for="[title, n] in [
                  ['验证通过率', rate('验证通过', '验证失败')],
                  ['广告拦截率', rate('广告隔离', '送达')],
                  ['AI 调用', stats.events['AI 调用'] || 0],
                  ['标记误判', stats.events['标记误判'] || 0],
                ]"
                class="row"
                :key="title"
              >
                <p>{{ title }}</p>
                <strong>{{ n }}</strong>
              </div>
            </Card>
          </div>
          <Card class="panel gap-0">
            <div class="flex justify-between">
              <h2 class="flex items-center gap-2"><Activity />最近活动</h2>
              <Button variant="ghost" @click="go(14)"
                >查看全部<ChevronRight
              /></Button>
            </div>
            <div
              v-for="log in stats.logs.slice(0, 6)"
              :key="log.id"
              class="row"
            >
              <span>{{ log.event }}</span>
              <p class="min-w-0 flex-1 wrap-anywhere">{{ log.detail }}</p>
              <small>{{ log.created_at }}</small>
            </div>
            <p v-if="!stats.logs.length" class="empty"><Inbox />暂无活动</p>
          </Card>
        </template>
        <Conversations
          ref="conversations"
          :entry="entry"
          :target="target"
          v-if="[1, 2, 3, 9].includes(page)"
          :page="page"
          :version="version"
          :quick="settings.config.quick"
          @go="go"
        />
        <Operations
          v-if="[8, 10, 13, 14, 15, 17].includes(page)"
          :key="page"
          :stats="stats"
          :page="page"
          :settings="settings"
        />
        <Config
          v-if="[4, 5, 6, 8, 11, 12, 13, 15, 16, 17].includes(page)"
          :page="page"
          :stats="stats"
          :settings="settings"
          @update="
            settings = $event;
            refresh();
          "
          @go="go"
        />
        <Security v-if="page === 7" />
      </div>
    </SidebarInset>
  </SidebarProvider>
  <p v-else class="empty">正在载入工作台…</p>
</template>
