<script setup>
import { computed } from 'vue'
import { showRun, store } from '../store'

const props = defineProps({ hostId: [Number, String] })
const a = computed(() => store.activity[props.hostId])
</script>

<template>
  <span v-if="a" class="badge running" style="cursor:pointer" :title="`${a.title || 'Aktion läuft'} – klicken für Details`"
    @click.stop="showRun(a.run_id)">
    <span class="spin" style="width:9px;height:9px"></span>
    {{ (a.progress?.phase || 'läuft') + (a.progress?.pct != null ? ` ${a.progress.pct}%` : '') }}
  </span>
</template>
