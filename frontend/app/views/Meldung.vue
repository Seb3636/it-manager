<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { can } from '../../v2/store'
import { loadItem, markRead, parts, when } from '../feeds'
import Einstufung from '../components/Einstufung.vue'
import { layout } from '../layout'
import Ico from '../components/Ico.vue'

const id = Number(useRoute().params.id)
const router = useRouter()
const item = ref(null)
const failed = ref(false)
onMounted(async () => { try { item.value = await loadItem(id); markRead(item.value) } catch { failed.value = true } })
const p = computed(() => parts(item.value))
const link = computed(() => /^https?:\/\//i.test(item.value.link || '') ? item.value.link : null)
const source = computed(() => [item.value.feed, item.value.author, `${when(item.value).toLocaleString('de-DE', { dateStyle: 'long', timeStyle: 'short' })} Uhr`].filter(Boolean).join(', '))
function back() { window.history.state?.back ? router.back() : router.replace('/feeds') }
</script>

<template>
  <main class="page" :class="{ bar: item }">
    <header v-if="!layout.split" class="top"><button class="icon" aria-label="Zurück" @click="back"><Ico name="back" /></button></header>
    <p v-if="failed" class="empty">Diese Meldung ist nicht erreichbar oder wurde gelöscht.</p>
    <div v-else-if="!item" class="wait"><span class="spin"></span></div>
    <template v-else>
      <div class="title"><p v-if="p.level || p.kind" class="kind sub"><Einstufung :p="p" /></p><h1>{{ p.text }}</h1><p class="sub">{{ source }}</p></div>
      <p v-if="item.summary" class="text">{{ item.summary }}</p>
      <p v-else class="sub">Der Feed liefert zu dieser Meldung keine Zusammenfassung.</p>
      <section v-if="item.keywords.length" class="panel why"><h2>Passt zu deinen Schlüsselbegriffen</h2><p>{{ item.keywords.join(', ') }}</p></section>
      <p v-if="item.categories.length" class="sub">Kategorien: {{ item.categories.join(', ') }}</p>
      <div v-if="link || can('operator')" class="foot">
        <a v-if="link" class="btn big main" :href="link" target="_blank" rel="noopener noreferrer">Artikel öffnen</a>
        <router-link v-if="can('operator')" class="btn big" :to="{ path: '/tickets/new', query: { feed: item.id } }">Ticket daraus anlegen</router-link>
      </div>
    </template>
  </main>
</template>

<style scoped>
.page { padding-bottom: calc(24px + env(safe-area-inset-bottom)); }
.bar { padding-bottom: calc(170px + env(safe-area-inset-bottom)); }
.top { margin: 0 0 -10px -12px; }
.title { display: flex; flex-direction: column; gap: 10px; }
.title h1 { font-size: 25px; line-height: 1.18; }
.kind { display: flex; gap: 8px; }
.text { font-size: 17px; line-height: 1.5; overflow-wrap: anywhere; }
.why { padding: 14px 16px; }
.why h2 { font-size: 16px; margin-bottom: 4px; }
.why p { color: var(--link); font-weight: 600; }
.foot { position: fixed; inset: auto 0 0; padding: 12px 18px calc(14px + env(safe-area-inset-bottom)); background: var(--s1); border-top: 1px solid var(--line); display: flex; flex-direction: column; align-items: center; gap: 10px; }
.foot .btn { max-width: 604px; }
</style>
