<script setup>
import { can } from '../../v2/store'
import { dt } from '../../src/utils'
defineProps({ r: Object })
defineEmits(['done'])
// Kontakt ist Freitext: nur eindeutige Nummern bzw. Adressen werden antippbar
function contact(r) {
  const c = (r.contact || '').trim()
  if (/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(c)) return { href: `mailto:${c}`, label: 'E-Mail' }
  if (/^\+?[\d\s/()-]{5,}$/.test(c)) return { href: `tel:${c.replace(/[^\d+]/g, '')}`, label: 'Anrufen' }
  return null
}
</script>

<template>
  <div class="more">
    <p v-if="r.details" class="details">{{ r.details }}</p>
    <div v-if="r.attachments?.length" class="shots"><a v-for="a in r.attachments" :key="a.id" :href="`/api/reports/${r.id}/attachments/${a.id}`" target="_blank" rel="noopener"><img :src="`/api/reports/${r.id}/attachments/${a.id}`" :alt="a.filename || 'Bild zum Ticket'" loading="lazy" /></a></div>
    <p v-if="r.contact" class="sub">Rückruf: {{ r.contact }}</p>
    <p v-if="r.status === 'done'" class="sub">Erledigt {{ dt(r.done_at) }} von {{ r.done_by }}{{ r.note ? `: ${r.note}` : '' }}</p>
    <router-link v-if="r.host_id" :to="`/hosts/${r.host_id}`" class="hostlink">{{ r.host }} ansehen</router-link>
    <div v-if="r.status === 'open'" class="acts">
      <a v-if="contact(r)" class="btn" :href="contact(r).href">{{ contact(r).label }}</a>
      <button v-if="can('operator')" class="btn main" @click="$emit('done')">Erledigt</button>
    </div>
  </div>
</template>

<style scoped>
.more { display: flex; flex-direction: column; gap: 10px; }
.details { white-space: pre-wrap; overflow-wrap: anywhere; }
.shots { display: flex; gap: 8px; overflow-x: auto; }
.shots img { height: 120px; max-width: 220px; object-fit: cover; border-radius: 10px; display: block; background: var(--s2); }
.hostlink { color: var(--link); font-weight: 600; min-height: 44px; display: flex; align-items: center; }
.acts { display: flex; gap: 8px; }
.acts .btn { flex: 1; min-height: 48px; font-size: 16px; }
</style>
