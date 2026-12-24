<script setup lang="ts">
import type { Component } from 'vue';
import { Bot, Send, X } from 'lucide-vue-next';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import {
  Sidebar,
  SidebarHeader,
  SidebarFooter,
  SidebarContent,
  SidebarGroup,
  SidebarGroupLabel,
  SidebarMenu,
  SidebarMenuItem,
  SidebarMenuButton,
  useSidebar,
} from '@/components/ui/sidebar';
const props = defineProps<{
  groups: { name: string; items: number[] }[];
  icons: Component[];
  tabs: string[];
  stats: any;
  page: number;
}>();
const emit = defineEmits<{ go: [page: number] }>();
const { setOpenMobile, openMobile } = useSidebar();
function close() {
  if (!openMobile.value) return false;
  setOpenMobile(false);
  return true;
}
defineExpose({ close });
function select(i: number) {
  close();
  emit('go', i);
}
function count(i: number) {
  return i === 1
    ? props.stats.unread
    : i === 3
      ? props.stats.held + props.stats.failed
      : 0;
}
</script>
<template>
  <Sidebar collapsible="icon">
    <SidebarHeader class="h-16 flex-row items-center">
      <button
        class="flex items-center gap-2.5 px-2 group-data-[collapsible=icon]:px-0"
        @click="select(0)"
        aria-label="Relay Desk 工作概览"
      >
        <span class="brand-mark"><Send /></span>
        <strong
          class="text-base tracking-tight group-data-[collapsible=icon]:hidden"
          >Relay Desk</strong
        >
      </button>
      <Button
        class="ml-auto md:hidden"
        variant="ghost"
        size="icon-sm"
        aria-label="关闭导航"
        @click="close"
        ><X
      /></Button>
    </SidebarHeader>
    <SidebarContent class="gap-1">
      <nav aria-label="主导航">
        <SidebarGroup v-for="group in groups" :key="group.name" class="pt-0">
          <SidebarGroupLabel>{{ group.name }}</SidebarGroupLabel>
          <SidebarMenu>
            <SidebarMenuItem v-for="i in group.items" :key="i">
              <SidebarMenuButton
                :aria-label="tabs[i]"
                :aria-current="page === i ? 'page' : undefined"
                :is-active="i === page"
                :tooltip="tabs[i]"
                @click="select(i)"
              >
                <component :is="icons[i]" /><span>{{ tabs[i] }}</span>
                <Badge
                  v-if="count(i)"
                  :variant="i === 3 ? 'outline' : 'default'"
                  class="ml-auto h-5 px-1.5 tabular-nums group-data-[collapsible=icon]:hidden"
                  >{{ count(i) }}</Badge
                >
              </SidebarMenuButton>
            </SidebarMenuItem>
          </SidebarMenu>
        </SidebarGroup>
      </nav>
    </SidebarContent>
    <SidebarFooter class="border-t">
      <SidebarMenuButton
        size="lg"
        tooltip="机器人设置"
        aria-label="查看机器人设置"
        @click="select(6)"
      >
        <span
          class="grid size-8 shrink-0 place-items-center rounded-lg border bg-background"
          ><Bot
        /></span>
        <span
          class="grid min-w-0 gap-0.5 text-left group-data-[collapsible=icon]:hidden"
        >
          <strong class="truncate">{{
            stats.name ? '@' + stats.name : 'Telegram Bot'
          }}</strong>
          <small
            ><em :class="{ on: stats.state === '运行中' }" />{{
              stats.state
            }}</small
          >
        </span>
      </SidebarMenuButton>
    </SidebarFooter>
  </Sidebar>
</template>
