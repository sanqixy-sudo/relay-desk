<script setup lang="ts">
import { ref, computed, onMounted, watch } from 'vue';
import { api, notify } from './api';
import Button from './components/ui/button/Button.vue';
import { Activity, RefreshCw, Download, Send } from 'lucide-vue-next';
const props = defineProps<{ page: number; stats: any; settings: any }>();
const days = ref(7),
  report = ref<any>(),
  hub = ref<any>(),
  tests = ref<any[]>([]),
  draft = ref<any>(),
  body = ref(''),
  password = ref(''),
  busy = ref(false),
  filter = ref('');
async function load() {
  if (props.page === 10) report.value = await api('report?days=' + days.value);
  else hub.value = await api('operations');
}
watch(days, load);
onMounted(load);
const trend = computed(() =>
  Array.from({ length: days.value }, (_, i) => {
    const date = new Date();
    date.setDate(date.getDate() + i - days.value + 1);
    const day = date.toLocaleDateString('sv-SE');
    return {
      day: day.slice(5),
      n: report.value.trend.find((d: any) => d.day === day)?.n || 0,
    };
  }),
);
function sum(key: string) {
  return report.value.usage.reduce((a: number, b: any) => a + (b[key] || 0), 0);
}
async function action(name: string, id?: string) {
  if (busy.value) return;
  const sensitive = ['confirm', 'cancel', 'rollback', 'export'].includes(name);
  if (sensitive && !password.value) return notify('请填写操作确认密码');
  if (
    name === 'rollback' &&
    !confirm(
      '确认重启容器并切换到 ' +
        hub.value.rollback +
        '？将先备份，已有会话会退出。',
    )
  )
    return;
  busy.value = true;
  try {
    const result = await api('operations/' + name, {
      body: name === 'draft' ? body.value : undefined,
      id,
      password: sensitive ? password.value : undefined,
      target: hub.value?.rollback,
    });
    if (sensitive) password.value = '';
    if (name === 'check') tests.value = result;
    if (name === 'draft') draft.value = result;
    if (name === 'confirm') {
      draft.value = null;
      body.value = '';
      notify('已确认，正在群发');
    }
    if (name === 'rollback') notify('已通知回滚助手，请稍后重新登录');
    if (name === 'export') {
      const link = document.createElement('a');
      link.href = URL.createObjectURL(result);
      link.download = 'relay.jsonl';
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 5000);
    }
    await load();
  } finally {
    busy.value = false;
  }
}
const states: Record<string, string> = {
  running: '发送中',
  done: '已完成',
  cancelled: '已取消',
};
</script>
<template>
  <div class="settings mb-5">
    <template v-if="page === 10 && report">
      <div class="flex justify-between items-center">
        <h2>消息与审核</h2>
        <select class="w-auto" v-model.number="days">
          <option :value="1">今天</option>
          <option :value="7">近 7 天</option>
          <option :value="30">近 30 天</option>
        </select>
      </div>
      <section class="panel">
        <h2>会话消息 · {{ trend.reduce((n, d) => n + d.n, 0) }} 条</h2>
        <div class="overflow-x-auto">
          <div class="chart" :style="{ minWidth: days * 44 + 'px' }">
            <div v-for="day in trend" :key="day.day">
              <small>{{ day.n }}</small><i
                :style="{
                  height:
                    Math.max(
                      2,
                      (day.n * 120) / Math.max(1, ...trend.map((d) => d.n)),
                    ) + 'px',
                }"
              /><small>{{ day.day }}</small>
            </div>
          </div>
        </div>
      </section>
      <section class="panel">
        <h2>AI 用量</h2>
        <div class="contact-stats">
          <div>
            <strong>{{ sum('calls') }}</strong><small>调用次数</small>
          </div>
          <div>
            <strong>{{ sum('input') + sum('output') }}</strong><small
              >Token</small
            >
          </div>
          <div>
            <strong>{{ sum('cost').toFixed(4) }}</strong><small>估算费用</small>
          </div>
        </div>
        <p>
          失败 {{ sum('faults') }} 次 · 当前等待重试 {{ report.retry }} 条。{{
            sum('unknown')
          }}
          次未返回完整用量，未计入费用。按调用时配置的单价估算。
        </p>
        <div class="overflow-x-auto">
          <table class="usage">
            <thead>
              <tr>
                <th>日期</th>
                <th>接口</th>
                <th>调用</th>
                <th>输入</th>
                <th>输出</th>
                <th>费用</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="r in report.usage" :key="r.day + r.provider">
                <td>{{ r.day }}</td>
                <td>{{ r.provider }}</td>
                <td>{{ r.calls }}</td>
                <td>{{ r.input ?? '—' }}</td>
                <td>{{ r.output ?? '—' }}</td>
                <td>{{ r.cost?.toFixed(5) ?? '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
      <section class="panel">
        <h2>广告分类</h2>
        <div class="row" v-for="r in report.ads" :key="r.category">
          <span>{{ r.category }}</span><strong>{{ r.n }}</strong>
        </div>
        <p v-if="!report.ads.length" class="mt-2">暂无广告隔离记录</p>
      </section>
      <section class="panel">
        <h2>验证与防骚扰</h2>
        <div class="row" v-for="r in report.verification" :key="r.event">
          {{ r.event }}<strong>{{ r.n }}</strong>
        </div>
        <p v-if="!report.verification.length" class="mt-2">暂无验证活动</p>
      </section>
    </template>
    <section v-if="page === 13" class="panel">
      <h2>服务检测</h2>
      <p class="mt-2">
        检查已保存的配置。模型接口会收到一条测试消息，可能产生少量费用。
      </p>
      <div class="actions">
        <Button :disabled="busy" @click="action('check')"
          ><Activity />{{ busy ? '检测中…' : '一键检测' }}</Button
        >
      </div>
      <div class="row" v-for="t in tests" :key="t.name">
        <span>{{ t.name }}</span><strong
          :class="
            t.ok ? 'text-emerald-600' : t.ok === false ? 'text-red-500' : ''
          "
          >{{
            t.ok === null ? '未配置' : t.ok ? '正常 · ' + t.ms + ' ms' : '异常'
          }}</strong
        >
      </div>
    </section>
    <section v-if="page === 14" class="panel">
      <h2>最近 100 条记录</h2>
      <input v-model="filter" class="my-3" placeholder="筛选事件或联系人 ID" />
      <div
        class="row"
        v-for="log in stats.logs.filter((l: any) =>
          (l.event + l.detail).includes(filter),
        )"
        :key="log.id"
      >
        <span>{{ log.event }}</span>
        <p class="grow truncate">{{ log.detail }}</p>
        <small>{{ log.created_at }}</small>
      </div>
    </section>
    <section v-if="page === 15 && hub" class="panel">
      <h2>Relay Desk · v{{ hub.version }}</h2>
      <p class="mt-2" v-if="hub.release">
        {{ hub.release.time }} ·
        <a target="_blank" rel="noopener noreferrer" :href="hub.release.url"
          >{{ hub.release.new ? '发现新版本' : '最近发布' }}
          {{ hub.release.tag }}</a
        >
      </p>
      <div class="actions">
        <Button variant="outline" :disabled="busy" @click="action('release')"
          ><RefreshCw />检查 GitHub 更新</Button
        >
      </div>
      <div class="row" v-for="r in hub.history" :key="r.time">
        v{{ r.version }}<small>{{ r.time }}</small>
      </div>
      <h2 class="mt-5">Docker 镜像回滚</h2>
      <p v-if="!hub.rollback">
        宿主机回滚助手未连接。请按部署文档预先指定本地旧镜像。
      </p>
      <template v-else>
        <p>目标镜像 · {{ hub.rollback }}</p>
        <label>操作确认密码<input type="password" v-model="password" /></label>
        <div class="actions">
          <Button
            variant="destructive"
            :disabled="hub.pending || busy"
            @click="action('rollback')"
            >回滚至上一版本</Button
          >
        </div>
      </template>
    </section>
    <section v-if="page === 8" class="panel">
      <h2>导出聊天记录</h2>
      <p>
        JSON Lines 格式，包含所有联系人消息及 ID，不含媒体文件。请妥善保管。
      </p>
      <label>导出确认密码<input v-model="password" type="password" /></label>
      <div class="actions">
        <Button variant="outline" :disabled="busy" @click="action('export')"
          ><Download />下载记录</Button
        >
      </div>
    </section>
    <section v-if="page === 17 && hub" class="panel">
      <div class="flex items-center justify-between">
        <h2>群发通知</h2>
        <Button variant="ghost" @click="load"><RefreshCw />刷新</Button>
      </div>
      <p v-if="!settings.config.broadcast">
        请先在下方开启群发并保存。仅向允许接收通知的联系人发送。
      </p>
      <template v-else>
        <label
          >通知内容<textarea
            v-model="body"
            rows="4"
            maxlength="4096"
            @input="draft = null"
          />
        </label>
        <div class="actions">
          <Button :disabled="busy || !body.trim()" @click="action('draft')"
            >生成预览</Button
          >
        </div>
        <label>操作确认密码<input type="password" v-model="password" /></label>
        <div class="inset" v-if="draft">
          <strong>将向 {{ draft.count }} 位未屏蔽联系人发送</strong>
          <p class="pre py-3">{{ draft.body }}</p>
          <Button :disabled="busy" @click="action('confirm', draft.id)"
            ><Send />确认群发</Button
          >
        </div>
      </template>
      <div v-for="job in hub.jobs" class="row flex-wrap" :key="job.id">
        <small>{{ job.created_at }}</small><span
          >{{ states[job.state] }} · 成功 {{ job.sent }} / {{ job.total }} ·
          失败或跳过 {{ job.failed }}</span
        ><Button
          variant="destructive"
          v-if="job.state === 'running'"
          @click="action('cancel', job.id)"
          >停止</Button
        >
      </div>
    </section>
  </div>
</template>
