<script setup lang="ts">
import { ref, onMounted } from 'vue';
import { startRegistration } from '@simplewebauthn/browser';
import QRCode from 'qrcode';
import { api, notify } from './api';
import Button from './components/ui/button/Button.vue';
const user = ref<any>(),
  password = ref(''),
  otp = ref(''),
  secret = ref(''),
  qr = ref(''),
  codes = ref<string[]>([]),
  next = ref('');
async function load() {
  user.value = await api('account');
}
onMounted(load);
async function change(action: string, more: any = {}) {
  const r = await api('account/' + action, {
    password: password.value,
    otp: otp.value,
    ...more,
  });
  if (action === 'begin') {
    secret.value = r.secret;
    qr.value = await QRCode.toDataURL(r.uri);
    return;
  }
  codes.value = r.codes;
  secret.value = '';
  password.value = '';
  next.value = '';
  otp.value = '';
  notify('安全设置已更新');
  await load();
}
async function enroll() {
  const a = await api('passkey/add', { password: password.value });
  const credential = await startRegistration({ optionsJSON: a.options });
  await api('passkey/add', {
    password: password.value,
    ticket: a.ticket,
    credential,
  });
  password.value = '';
  await load();
  notify('通行密钥已添加');
}
</script>
<template>
  <div class="settings" v-if="user">
    <section class="panel">
      <h2>{{ user.name }} · 管理员</h2>
      <label
        >当前密码<input
          v-model="password"
          autocomplete="current-password"
          type="password"
          placeholder="修改安全设置前请填写"
      /></label>
      <label
        >新密码<input
          type="password"
          autocomplete="new-password"
          v-model="next"
          placeholder="至少 12 位字符"
      /></label>
      <div class="actions">
        <Button variant="outline" @click="change('password', { new: next })"
          >更换密码</Button
        >
      </div>
    </section>
    <section class="panel">
      <h2>动态二次验证</h2>
      <p>适用于密码、Telegram 和通行密钥登录。</p>
      <Button class="mt-4" v-if="!user.totp && !secret" @click="change('begin')"
        >配置验证器</Button
      >
      <div v-if="secret">
        <img :src="qr" /><code>{{ secret }}</code>
      </div>
      <template v-if="secret || user.totp"
        ><label>验证器动态码<input v-model.trim="otp" /></label
        ><Button
          class="mt-4"
          @click="change(user.totp ? 'disable' : 'enable')"
          >{{ user.totp ? '关闭二验' : '验证并开启' }}</Button
        ></template
      >
      <div v-if="codes.length">
        <h3>请立即离线保存以下一次性恢复码</h3>
        <code v-for="c in codes" :key="c" class="block">{{ c }}</code>
      </div>
    </section>
    <section class="panel">
      <h2>通行密钥</h2>
      <p>请先在机器人设置保存当前 HTTPS 公网地址。</p>
      <div class="row" v-for="key in user.keys" :key="key">
        {{ key.slice(0, 12) }}…<Button
          variant="destructive"
          @click="change('remove', { key })"
          >移除</Button
        >
      </div>
      <Button class="mt-4" @click="enroll">添加通行密钥</Button>
    </section>
    <section class="panel">
      <h2>登录设备</h2>
      <div v-for="s in user.sessions" :key="s.id" class="row">
        <div class="min-w-0">
          <strong>{{ s.ip }}</strong>
          <p class="truncate">{{ s.device }}</p>
        </div>
        <small v-if="s.current">当前设备</small
        ><Button
          v-else
          variant="destructive"
          @click="change('revoke', { id: s.id })"
          >注销</Button
        >
      </div>
    </section>
  </div>
</template>
