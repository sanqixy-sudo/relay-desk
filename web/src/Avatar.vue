<script setup lang="ts">
import { ref, watch } from 'vue';
const props = defineProps<{ user: any }>();
const failed = ref(false);
watch(
  () => props.user.user_id,
  () => (failed.value = false),
);
</script>
<template>
  <i
    :data-hue="Number(user.user_id) % 4"
    class="avatar overflow-hidden relative"
    >{{ Array.from(String(user.first_name || user.note || user.user_id))[0] }}
    <img
      v-if="!failed"
      loading="lazy"
      alt=""
      class="absolute inset-0 size-full object-cover"
      :src="'/api/v1/avatar/' + user.user_id"
      @error="failed = true"
    />
  </i>
</template>
