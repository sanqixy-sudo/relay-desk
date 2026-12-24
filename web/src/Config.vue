<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import {
  Bot,
  ShieldCheck,
  BrainCircuit,
  Database,
  Save,
  RefreshCw,
} from 'lucide-vue-next';
import CfTest from './CfTest.vue';
import SecretField from './SecretField.vue';
const origin = location.origin;
import { Switch } from '@/components/ui/switch';
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs';
import Button from './components/ui/button/Button.vue';
import { api, notify, modes } from './api';
const props = defineProps<{ page: number; settings: any; stats: any }>();
const emit = defineEmits(['update', 'go']);
const token = ref(''),
  uid = ref(props.settings.admin || ''),
  ticket = ref(''),
  days = ref('30');
const text = ref('上次你问的东西到了，还买吗？'),
  verdict = ref<any>(),
  source = ref(''),
  c = ref<any>({});
const busy = ref(false);
const connected = computed(() =>
  ['待绑定', '运行中'].includes(props.stats.state),
);
const idLink = computed(() =>
  connected.value && props.stats.name
    ? 'https://t.me/' + props.stats.name + '?start=myid'
    : '',
);
const snapshot = ref('');
function restore() {
  if (props.settings.restore) return submit('restore', { name: null });
  if (
    snapshot.value &&
    confirm(
      '下次启动将恢复所选快照，包含账号、机器人、密钥与聊天记录，当前会话全部退出。确认？',
    )
  )
    return submit('restore', { name: snapshot.value });
}
watch(
  () => props.settings.config,
  () => {
    c.value = {
      ...props.settings.config,
      pool: [...props.settings.config.pool],
    };
  },
  { immediate: true },
);
watch(
  () => c.value.api_base,
  (base, old) => {
    if (
      base &&
      !old &&
      !props.settings.config.api_base &&
      c.value.level === 'off'
    )
      c.value.level = 'light';
  },
);
async function submit(path: string, extra: any = {}) {
  if (busy.value) return;
  busy.value = true;
  try {
    const result = await api(path, extra);
    if (path === 'bot/bind') {
      ticket.value = result.ticket;
      notify('请在 Telegram 中点击确认');
      return;
    }
    if (path === 'backup') {
      const link = document.createElement('a');
      link.href = URL.createObjectURL(result);
      link.download =
        'relay-' + new Date().toISOString().slice(0, 10) + '.sqlite';
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 5000);
      emit('update', await api('settings'));
      return;
    }
    if (path === 'cleanup') {
      notify('已清理 ' + result.deleted + ' 条记录');
      return;
    }
    if (path.startsWith('bot/')) {
      result.config = props.settings.config;
      if (path !== 'bot/commands') {
        token.value = '';
        ticket.value = '';
      }
    }
    emit('update', result);
    notify(
      path === 'bot/commands'
        ? result.commands.sync.message
        : result.state === '连接异常'
          ? '连接异常，请查看系统日志'
          : '设置已更新',
    );
  } finally {
    busy.value = false;
  }
}
async function ai(fallback = false) {
  busy.value = true;
  verdict.value = null;
  source.value = fallback ? '备用接口' : '主接口';
  try {
    verdict.value = await api('ai/test', {
      config: c.value,
      text: text.value,
      fallback,
    });
  } finally {
    busy.value = false;
  }
}
function cleanup() {
  if (confirm('永久删除选定的历史消息？建议先下载备份。'))
    submit('cleanup', { days: days.value });
}
</script>
<template>
  <div class="settings">
    <section v-if="page === 6 && (!stats.admin || !c.public_url)" class="panel">
      <h2>首次配置向导</h2>
      <div class="steps">
        <span :class="{ done: stats.name }">1 · 连接 Bot</span
        ><span :class="{ done: stats.admin }">2 · 绑定 ID</span
        ><span :class="{ done: settings.config.public_url }">3 · 保存域名</span>
      </div>
      <p>
        {{
          !stats.name
            ? '从 @BotFather 获取 Token，填入下方并点击「校验并连接」。'
            : !stats.admin
              ? '私聊机器人发送 /myid，将返回的数字填入第 2 步，并在 Telegram 确认。'
              : '在下方填写 HTTPS 域名并保存，再前往人机验证和广告识别设置。'
        }}
      </p>
    </section>
    <section class="panel" v-if="[4, 5, 6, 8].includes(page)">
      <h2 class="flex items-center gap-2">
        <component
          :is="
            page === 6
              ? Bot
              : page === 5
                ? BrainCircuit
                : page === 4
                  ? ShieldCheck
                  : Database
          "
        />{{
          (
            {
              4: '访客验证',
              5: '广告过滤策略',
              6: '连接 Telegram',
              8: '数据维护',
            } as any
          )[page]
        }}
      </h2>
      <template v-if="page === 6">
        <p class="mt-2">
          当前状态 · {{ stats.state }} {{ stats.name ? '@' + stats.name : '' }}
          {{ stats.admin ? ' · 管理员 ' + stats.admin : '' }}
        </p>
        <SecretField
          v-model.trim="token"
          field="token"
          label="1. 机器人 Token"
          :saved="settings.secrets.token"
          placeholder="从 @BotFather 获取"
          hint="填写新令牌后点「校验并连接」更换。"
        />
        <div class="actions">
          <Button
            :disabled="busy || !token"
            @click="submit('bot/token', { token })"
            >校验并连接</Button
          ><Button
            variant="outline"
            :disabled="busy"
            @click="submit('bot/restart')"
            ><RefreshCw />重新连接</Button
          >
        </div>
        <label
          >2. 管理员 Telegram ID<input
            v-model.trim="uid"
            inputmode="numeric"
            placeholder="只填自己的数字 ID，不含 @"
        /></label>
        <p>
          <a
            v-if="idLink"
            :href="idLink"
            target="_blank"
            rel="noopener noreferrer"
            class="underline underline-offset-4"
            >打开 @{{ stats.name }} 查询 ID</a
          >
          <span v-else>连接后打开机器人私聊</span>，点击「开始」或手动发送
          <code>/myid</code>。复制回复中的数字填到上方，再发送绑定请求。
        </p>
        <div class="actions">
          <Button
            :disabled="
              busy || !connected || !/^[1-9][0-9]{0,15}$/.test(String(uid))
            "
            @click="submit('bot/bind', { uid })"
            >发送绑定请求</Button
          ><Button
            v-if="ticket"
            :disabled="busy"
            @click="submit('bot/finish', { ticket })"
            >已确认，完成绑定</Button
          >
        </div>
        <p v-if="ticket">
          请在 Telegram 核对
          {{
            ticket.slice(0, 6)
          }}，点击「本人确认」，两分钟内回到这里点「已确认，完成绑定」。
        </p>
      </template>
      <template v-if="page === 4">
        <label
          >验证提示<textarea rows="2" v-model="c.verification_text" />
        </label>
        <p>通过后自动删除验证提示和按钮，保留访客原消息。</p>
        <label>验证通过回复<input v-model="c.verify_success" /></label>
        <p>仅在没有待转发的消息时发送这条回复。</p>
        <label
          ><Switch v-model="c.smart_verify" /> 延长活跃联系人的验证间隔</label
        >
        <div class="grid sm:grid-cols-2 gap-x-4" v-if="c.smart_verify">
          <label
            >近 30 天活跃天数<input
              v-model.number="c.active_days"
              type="number"
              min="1"
              max="30"
          /></label>
          <label
            >活跃用户间隔（分钟）<input
              v-model.number="c.active_interval"
              type="number"
              min="1"
          /></label>
        </div>
        <label
          >验证方式<select v-model="c.captcha">
            <option v-for="(title, k) in modes" :key="k" :value="k">
              {{ title }}
            </option>
          </select></label
        >
        <div v-if="c.captcha === 'random'" class="actions">
          <label v-for="k in Object.keys(modes).slice(3)" :key="k"
            ><input type="checkbox" v-model="c.pool" :value="k" />
            {{ modes[k] }}</label
          >
        </div>
        <template
          v-if="
            c.captcha === 'turnstile' ||
            settings.secrets.cf_secret ||
            c.site_key
          "
        >
          <p v-if="c.captcha !== 'turnstile'">
            以下为 Cloudflare 配置。当前验证方式未启用 Turnstile。
          </p>
          <label
            >本站域名（HTTPS）<input
              v-model.trim="c.public_url"
              placeholder="https://relay.example.com"
          /></label>
          <div class="actions">
            <Button variant="outline" @click="c.public_url = origin"
              >使用当前域名</Button
            >
          </div>
          <p>
            与机器人设置共用同一地址。请在 Cloudflare Turnstile 中允许该主机名。
          </p>
          <p v-if="c.public_url" class="break-all">
            访客验证页 · {{ c.public_url.replace(/\/+$/, '') }}/verify
          </p>
          <label>Site Key<input v-model.trim="c.site_key" /></label
          ><SecretField
            v-model.trim="c.cf_secret"
            field="cf_secret"
            label="Secret Key"
            :saved="settings.secrets.cf_secret"
            placeholder="填写私钥"
            hint="留空沿用已保存的私钥。"
          />
          <CfTest :config="c" />
          <label
            ><Switch v-model="c.cf_fallback" /> Cloudflare 服务异常时在 Telegram
            发送备用计算题</label
          >
        </template>
        <div class="grid sm:grid-cols-3 gap-4">
          <label
            >验证间隔（分钟）<input
              type="number"
              min="0"
              v-model.number="c.interval" /></label
          ><label
            >失败次数上限<input
              type="number"
              min="1"
              v-model.number="c.attempts" /></label
          ><label
            >锁定小时数<input
              type="number"
              min="1"
              v-model.number="c.lock_hours"
          /></label>
        </div>
        <p>更改题型后，未豁免联系人需要重新验证。首条咨询暂存 5 分钟。</p>
      </template>
      <template v-if="page === 5">
        <Tabs v-model="c.level" class="mt-5"
          ><TabsList class="w-full">
            <TabsTrigger
              v-for="[k, title] in [
                ['off', '无'],
                ['light', '轻'],
                ['medium', '中'],
                ['high', '高'],
              ]"
              :key="k"
              :value="k"
            >
              {{ title }}
            </TabsTrigger>
          </TabsList></Tabs
        >
        <p>
          达到风险分后隔离并通知发送者。个人交易建议选轻度。关闭时不会调用 AI。
        </p>
        <div class="grid grid-cols-3 gap-4">
          <label
            v-for="[k, title] in [
              ['light', '轻'],
              ['medium', '中'],
              ['high', '高'],
            ]"
            :key="k"
            >{{ title }}度阈值<input
              min="1"
              max="100"
              type="number"
              v-model.number="c[k]"
          /></label>
        </div>
        <label
          >关键词直接拦截 · 每行一项<textarea
            rows="3"
            v-model="c.keywords"
            placeholder="慎用通用词，以免误拦正常交易"
          />
        </label>
        <label
          >主接口地址（OpenAI 兼容）<input
            v-model.trim="c.api_base"
            placeholder="https://api.example.com/v1"
        /></label>
        <SecretField
          v-model.trim="c.api_key"
          field="api_key"
          label="主接口 API Key"
          :saved="settings.secrets.api_key"
          placeholder="输入密钥"
          hint="更换主接口地址时请重新填写。"
        />
        <label
          >主接口模型 ID<input
            v-model.trim="c.model"
            placeholder="手动填写主接口模型 ID"
            autocomplete="off"
        /></label>
        <div class="grid sm:grid-cols-2 gap-x-4">
          <label
            >输入单价<input
              type="number"
              min="0"
              step="any"
              v-model.number="c.price_in"
          /></label>
          <label
            >输出单价<input
              type="number"
              min="0"
              step="any"
              v-model.number="c.price_out"
          /></label>
        </div>
        <p>
          单价按每百万 Token 计算。主备请使用相同币种，填 0 不估算该项费用。
        </p>
        <label
          ><Switch v-model="c.fallback_enabled" />
          主接口异常时切换到备用接口</label
        >
        <div
          v-if="
            c.fallback_enabled ||
            settings.secrets.fallback_key ||
            c.fallback_base
          "
          class="inset"
        >
          <p v-if="!c.fallback_enabled">
            备用接口已关闭，以下配置不会参与自动审核。
          </p>
          <label
            >备用接口地址<input
              v-model.trim="c.fallback_base"
              placeholder="https://backup.example.com/v1"
          /></label>
          <SecretField
            v-model.trim="c.fallback_key"
            field="fallback_key"
            label="备用 API Key"
            :saved="settings.secrets.fallback_key"
            placeholder="输入备用接口密钥"
            hint="更换备用接口地址时请重新填写。"
          />
          <label
            >备用接口模型 ID<input
              v-model.trim="c.fallback_model"
              placeholder="手动填写备用接口模型 ID"
              autocomplete="off"
          /></label>
          <div class="grid sm:grid-cols-2 gap-x-4">
            <label
              >备用输入单价<input
                type="number"
                min="0"
                step="any"
                v-model.number="c.fallback_price_in"
            /></label>
            <label
              >备用输出单价<input
                type="number"
                min="0"
                step="any"
                v-model.number="c.fallback_price_out"
            /></label>
          </div>
        </div>
        <div class="grid sm:grid-cols-2 gap-x-4">
          <label
            >单次超时（秒）<input
              type="number"
              v-model.number="c.timeout"
              min="1"
              max="30"
          /></label>
          <label
            >同时审核的会话数<input
              type="number"
              v-model.number="c.parallel"
              min="1"
              max="12"
          /></label>
        </div>
        <label
          >所有接口不可用时<select v-model="c.ai_failure">
            <option value="allow">放行并记录告警</option>
            <option value="review">转人工复核</option>
            <option value="retry">等待重试，耗尽后转人工</option>
          </select></label
        >
        <div
          v-if="c.ai_failure === 'retry'"
          class="grid sm:grid-cols-2 gap-x-4"
        >
          <label
            >额外重试次数<input
              type="number"
              v-model.number="c.retries"
              min="1"
              max="5"
          /></label>
          <label
            >间隔秒数<input
              type="number"
              v-model.number="c.retry_seconds"
              min="1"
              max="600"
          /></label>
        </div>
        <label>系统提示词<textarea v-model="c.prompt" rows="9" /></label>
        <div class="actions">
          <Button variant="outline" @click="c.prompt = settings.default_prompt"
            >恢复默认</Button
          ><select
            v-if="settings.revisions.length"
            @change="
              (e) => {
                const s = e.target as HTMLSelectElement;
                if (s.value) c.prompt = s.value;
                s.value = '';
              }
            "
          >
            <option value="">历史版本</option>
            <option
              v-for="r in settings.revisions"
              :key="r.id"
              :value="r.prompt"
            >
              {{ r.created_at }}
            </option>
          </select>
        </div>
        <label>测试内容<input v-model="text" /></label>
        <p>
          测试会调用当前接口，仅提交测试文本。启用后自动审核文字、Telegram
          照片和说明，照片会压缩后提交给所配置的模型。请告知访客。
        </p>
        <div class="actions">
          <Button variant="outline" :disabled="busy" @click="ai()"
            >测试主接口</Button
          >
          <Button
            v-if="c.fallback_enabled"
            variant="outline"
            :disabled="busy"
            @click="ai(true)"
            >测试备用接口</Button
          ><span v-if="verdict"
            >{{ source }} · {{ verdict.score }} 分 · {{ verdict.category }} ·
            {{ verdict.reason }}</span
          >
        </div>
      </template>
      <template v-if="page === 8">
        <label
          >异地备份<select v-model="c.remote">
            <option value="off">仅本地备份</option>
            <option value="webdav">WebDAV</option>
            <option value="s3">S3 兼容存储</option>
          </select></label
        >
        <div v-if="c.remote !== 'off'" class="inset">
          <label
            >远端目录 HTTPS 地址<input
              v-model.trim="c.remote_url"
              :placeholder="
                c.remote === 's3'
                  ? 'https://bucket.s3.example.com/backups'
                  : 'https://dav.example.com/backups'
              "
          /></label>
          <label v-if="c.remote === 's3'"
            >区域<input v-model.trim="c.region"
          /></label>
          <label
            >{{ c.remote === 's3' ? 'Access Key ID' : '用户名'
            }}<input v-model.trim="c.remote_user"
          /></label>
          <SecretField
            v-model="c.remote_secret"
            field="remote_secret"
            :label="c.remote === 's3' ? 'Secret Access Key' : '应用密码'"
            :saved="settings.secrets.remote_secret"
            placeholder="输入凭据"
            hint="更换备份目标时请重新填写。"
          />
          <p>
            先保存，再下载一次备份即可触发上传。每日自动备份也会上传。远端文件用
            master.key 加密，请单独保管密钥。
          </p>
          <p v-if="settings.upload">
            上次上传 · {{ settings.upload.time }} ·
            {{ settings.upload.ok ? '成功' : '失败，请检查凭据与路径' }}
          </p>
        </div>
        <p>Relay Desk · v2.2.4 · SQLite WAL</p>
        <label
          ><Switch v-model="c.backup" /> 每日备份，手动及自动合计保留 7
          份</label
        >
        <label
          >历史保留天数（0 为永久）<input
            v-model.number="c.retention"
            type="number"
            min="0"
        /></label>
        <div class="actions">
          <Button :disabled="busy" variant="outline" @click="submit('backup')"
            >下载数据库备份</Button
          ><select v-model="days">
            <option v-for="n in ['30', '90', '180', 'all']" :key="n" :value="n">
              {{ n === 'all' ? '全部历史' : n + ' 天前' }}
            </option></select
          ><Button :disabled="busy" variant="destructive" @click="cleanup"
            >清理历史</Button
          >
        </div>
        <p>备份含私人聊天，请安全存放并单独保留原 master.key。</p>
        <div class="actions" v-if="settings.backups.length">
          <select v-if="!settings.restore" v-model="snapshot">
            <option value="">选择服务器备份</option>
            <option v-for="name in settings.backups" :key="name">
              {{ name }}
            </option>
          </select>
          <span v-else>下次重启时恢复 {{ settings.restore }}</span>
          <Button
            :disabled="busy || (!snapshot && !settings.restore)"
            variant="destructive"
            @click="restore"
            >{{ settings.restore ? '取消恢复' : '安排恢复' }}</Button
          >
        </div>
        <p v-if="settings.restore">
          请在面板重启容器以完成恢复。恢复前会自动保存一份当前快照。
        </p>
      </template>
    </section>
    <section v-if="page === 6" class="panel">
      <h2>3. 本站域名</h2>
      <p>
        管理员通过 /web 打开管理台、访客使用 Cloudflare 验证时需要。只收发
        Telegram 消息可留空。
      </p>
      <label
        >本站域名（HTTPS）<input
          v-model.trim="c.public_url"
          placeholder="https://relay.example.com"
      /></label>
      <div v-if="origin.startsWith('https://')" class="actions">
        <Button variant="outline" @click="c.public_url = origin"
          >使用当前域名</Button
        >
      </div>
      <p>请从实际使用的 HTTPS 域名打开本页，填好后点击「保存设置」。</p>
    </section>
    <section v-if="page === 6" class="panel">
      <h2>可选设置</h2>
      <details open class="mt-4 border-t pt-4">
        <summary>机器人名称与转发来源</summary>
        <label
          >机器人显示名称<input
            maxlength="64"
            v-model.trim="c.bot_name"
            placeholder="保存后同步到 Telegram"
        /></label>
        <p>只修改显示名称，@用户名保持不变。</p>
        <label
          ><Switch v-model="c.anonymous_media" /> 复制媒体和长消息，隐藏
          Telegram 转发来源</label
        >
        <p>管理卡片仍显示联系人身份。媒体内容本身可能含有个人信息。</p>
      </details>
      <details open class="mt-4 border-t pt-4">
        <summary>访客欢迎语与联系方式</summary>
        <label>欢迎语<textarea rows="3" v-model="c.welcome" /></label>
        <p>访客发送 /start 时收到这段话。留空可关闭欢迎语。</p>
        <label
          >联系方式按钮链接<input
            v-model.trim="c.contact"
            placeholder="https://t.me/…"
        /></label>
        <p>
          访客可点击欢迎语下方的「联系方式」打开此链接。留空隐藏按钮，不想公开个人账号时请留空。
        </p>
      </details>
      <details open class="mt-4 border-t pt-4">
        <summary>
          快捷回复与离线自动回复 · 离线回复{{ c.offline ? '已开启' : '已关闭' }}
        </summary>
        <label
          >快捷回复 · 每行一条<textarea rows="4" v-model="c.quick" />
        </label>
        <p>在「在线客服」选一句填入输入框，可编辑后手动发送。</p>
        <label><Switch v-model="c.offline" /> 离线自动回复</label>
        <p>
          需手动开关。开启后，消息转交成功时自动回复，每位访客每小时最多一次。
        </p>
        <label>离线回复内容<textarea v-model="c.away" /></label>
      </details>
    </section>
    <section class="panel" v-if="page === 11">
      <h2>Telegram 管理台与命令</h2>
      <label
        ><Switch
          v-model="c.mini_enabled"
          @update:model-value="!$event && (c.menu = 'commands')"
        />
        允许管理员从 /web 打开管理台</label
      >
      <p>
        仅限已绑定的管理员，需填写本站 HTTPS 域名。普通用户的网页入口仅用于
        Cloudflare 验证。
      </p>
      <label
        >管理员聊天菜单<select v-model="c.menu">
          <option value="commands">命令列表</option>
          <option value="web" :disabled="!c.mini_enabled">打开管理台</option>
        </select></label
      >
      <label
        ><Switch v-model="c.auto_commands" />
        连接、绑定或更改菜单后自动推送命令</label
      >
      <div class="actions">
        <Button
          variant="outline"
          :disabled="busy || !connected"
          @click="submit('bot/commands')"
          ><RefreshCw />
          {{ stats.admin ? '重新推送命令' : '推送 /myid 命令' }}</Button
        >
        <Button
          v-if="!connected || !stats.admin"
          variant="outline"
          @click="emit('go', 6)"
          >{{ connected ? '去绑定管理员' : '去连接机器人' }}</Button
        >
      </div>
      <p v-if="!connected">
        请先在「机器人设置」连接机器人。当前状态 · {{ stats.state }}
      </p>
      <p v-else-if="!stats.admin">
        绑定前只推送 /myid。也可以直接
        <a
          :href="idLink"
          target="_blank"
          rel="noopener noreferrer"
          class="underline underline-offset-4"
          >私聊 @{{ stats.name }}</a
        >
        发送 /myid，再到「机器人设置」填入返回的数字。绑定后可推送完整菜单。
      </p>
      <p v-else-if="!settings.config.auto_commands">
        自动推送已关闭，仍可手动推送访客和管理员命令。
      </p>
      <p>
        按已保存的配置推送。{{ settings.commands.sync.time || '尚未同步' }}
        {{ settings.commands.sync.message }}
      </p>
      <details
        open
        v-for="(role, k) in { public: '访客', admin: '管理员' }"
        :key="k"
        class="mt-3"
      >
        <summary>
          {{ stats.admin ? '' : '绑定后 · ' }}{{ role }}命令预览
        </summary>
        <div
          class="row"
          v-for="(label, cmd) in settings.commands[k]"
          :key="cmd"
        >
          <code>/{{ cmd }}</code
          >{{ label }}
        </div>
      </details>
    </section>
    <section v-if="page === 16" class="panel">
      <h2>审核提示与回执</h2>
      <label><Switch v-model="c.show_progress" /> 调用 AI 时提示发送者</label>
      <template v-if="c.show_progress">
        <label>审核中<input maxlength="250" v-model="c.progress_text" /></label>
        <label
          ><Switch v-model="c.remove_progress" /> 审核结束自动删除提示</label
        >
      </template>
      <label
        >成功转交管理员后<select v-model="c.receipt">
          <option value="reaction">给原消息打 👌</option>
          <option value="reply">引用原消息回复</option>
        </select></label
      >
      <label
        >{{ c.receipt === 'reaction' ? '无法添加表情时的备用回复' : '送达回复'
        }}<input v-model="c.delivered_text" maxlength="250"
      /></label>
      <label
        >拦截表情<select v-model="c.held_reaction">
          <option
            v-for="emoji in ['🤔', '👎', '👀', '']"
            :key="emoji"
            :value="emoji"
          >
            {{ emoji || '不添加' }}
          </option>
        </select></label
      >
      <label
        >拦截提示<textarea v-model="c.held_text" rows="3" maxlength="1000" />
      </label>
      <label
        ><Switch v-model="c.notify_held" /> 有疑似广告时另行通知管理员</label
      >
      <div class="rounded-xl mt-4 p-4 bg-[var(--soft)] pre">
        <small>回执预览 · 已送达</small>
        <div>{{ c.receipt === 'reaction' ? '👌' : c.delivered_text }}</div>
        <small>待复核</small>
        <div>{{ c.held_reaction }} {{ c.held_text }}</div>
      </div>
      <div class="actions">
        <Button variant="outline" @click="Object.assign(c, settings.defaults)"
          >恢复默认提示与回执</Button
        >
      </div>
    </section>
    <section v-if="page === 12" class="panel">
      <h2>消息频率</h2>
      <div class="grid sm:grid-cols-2 gap-x-4">
        <label
          v-for="(title, k) in {
            limit: '每分钟消息上限',
            duplicate: '每分钟相同文本',
            media_limit: '每分钟媒体上限',
            burst: '每 5 秒消息上限',
          }"
          :key="k"
          >{{ title
          }}<input
            type="number"
            :min="k === 'limit' ? 1 : 0"
            v-model.number="c[k]"
        /></label>
      </div>
      <p>按联系人分别计算。总消息上限至少为 1，其余设为 0 即停用该限制。</p>
      <label
        ><Switch v-model="c.force_on_flood" /> 触发限流后要求重新验证</label
      >
      <label
        ><Switch v-model="c.auto_trust" /> 管理员回复成功后加入广告白名单</label
      >
      <p>白名单仅免广告审核。永久免验证可在联系人详情中单独设置。</p>
    </section>
    <section v-if="page === 12" class="panel">
      <h2>分条引流识别</h2>
      <label
        ><Switch v-model="c.campaign_filter" />
        拦截推销网络服务并附带引流账号或试用入口的组合话术</label
      >
      <label
        >合并等待时间（秒，0 关闭）<input
          type="number"
          min="0"
          max="10"
          v-model.number="c.merge_seconds"
      /></label>
      <p>
        同一访客连续发言时合并审核，最多等 12 秒。开启后会参考其最近一分钟内的 5
        条来信摘要。正常咨询不会因提及 VPN 单独触发该规则。
      </p>
      <h2 class="mt-6">命中广告后回撤前文</h2>
      <label
        ><Switch v-model="c.recall_ads" />
        自动撤回同一访客刚送达的关联消息</label
      >
      <template v-if="c.recall_ads">
        <div class="grid sm:grid-cols-3 gap-x-4">
          <label
            >回看秒数<input
              type="number"
              min="5"
              max="300"
              v-model.number="c.recall_seconds"
          /></label>
          <label
            >最多回撤条数<input
              type="number"
              min="1"
              max="10"
              v-model.number="c.recall_limit"
          /></label>
          <label
            >最低广告分<input
              type="number"
              min="60"
              max="100"
              v-model.number="c.recall_score"
          /></label>
        </div>
        <p>
          只回撤最近一次管理员回复之后的自动投递，保留人工放行的消息。回撤成功的前文会并入同一复核项，误判放行后按顺序补发。Telegram
          可能已显示通知。
        </p>
      </template>
      <h2 class="mt-6">重复广告与处罚</h2>
      <label
        ><Switch v-model="c.repeat_ads" />
        拦截其他账号重复发送的已隔离内容</label
      >
      <label v-if="c.repeat_ads"
        >比对最近天数<input
          v-model.number="c.repeat_days"
          type="number"
          min="1"
          max="90"
      /></label>
      <label
        >连续广告处罚<select v-model="c.penalty">
          <option value="off">仅隔离消息</option>
          <option value="mute">限时禁言</option>
          <option value="block">加入黑名单</option>
        </select></label
      >
      <label v-if="c.penalty !== 'off'"
        >连续命中次数<input type="number" min="2" v-model.number="c.strikes"
      /></label>
      <label v-if="c.penalty === 'mute'"
        >禁言时长（分钟）<input
          type="number"
          min="1"
          v-model.number="c.mute_minutes"
      /></label>
      <p>仅在广告识别开启时生效。故障转人工不计入连续命中次数。</p>
    </section>
    <section class="panel" v-if="page === 13">
      <h2>管理员告警</h2>
      <label><Switch v-model="c.alerts" /> 通过 Telegram 通知运行异常</label>
      <label><Switch v-model="c.login_alert" /> 同时通知登录失败</label>
      <p>同类告警十分钟内合并。机器人断连时会在恢复后补发。</p>
    </section>
    <section class="panel" v-if="page === 15">
      <label
        ><Switch v-model="c.update_check" /> 每天检查 GitHub 稳定版本</label
      >
    </section>
    <section class="panel" v-if="page === 17">
      <label><Switch v-model="c.broadcast" /> 允许管理员群发</label>
      <label
        >每秒发送人数<input
          v-model.number="c.broadcast_rate"
          min="1"
          max="20"
          type="number"
      /></label>
      <p>关闭后保存会取消未完成的群发任务。</p>
    </section>
    <Button :disabled="busy" @click="submit('settings', { config: c })"
      ><Save />保存设置</Button
    >
  </div>
</template>
