<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { post, upload } from '../../v2/api'
import { restricted, store, toast } from '../../v2/store'
import { data, loadTickets } from '../data'
import { loadItem, parts } from '../feeds'
import Ico from '../components/Ico.vue'
import Seg from '../components/Seg.vue'

const router = useRouter()
const f = ref({ short: '', details: '', host_id: '', customer_id: store.customer || '', priority: 'normal', name: '', contact: '' })
const shots = ref([])
// aus einer RSS-Meldung angelegt: Titel, Zusammenfassung und Link übernehmen
const feed = Number(useRoute().query.feed)
onMounted(async () => {
  if (!feed) return
  try {
    const m = await loadItem(feed)
    f.value.short ||= parts(m).text.slice(0, 160)
    f.value.details ||= [m.summary, m.link].filter(Boolean).join('\n\n')
  } catch { toast('Die Meldung konnte nicht übernommen werden', 'error') }
})
const busy = ref(false)
const hosts = computed(() => data.hosts.filter(h => !f.value.customer_id || h.customer_id === Number(f.value.customer_id)).sort((a, b) => a.name.localeCompare(b.name, 'de', { numeric: true })))
const needCustomer = computed(() => restricted() && !f.value.host_id && !f.value.customer_id)

function add(e) {
  for (const file of e.target.files) {
    if (shots.value.length >= 10) { toast('Höchstens 10 Bilder', 'error'); break }
    if (file.type.startsWith('image/')) shots.value.push({ file, url: URL.createObjectURL(file) })
  }
  e.target.value = ''
}
function remove(i) { URL.revokeObjectURL(shots.value[i].url); shots.value.splice(i, 1) }
onUnmounted(() => shots.value.forEach(s => URL.revokeObjectURL(s.url)))

/** Handyfotos (oft HEIC oder > 5 MB) auf 2000 px JPEG verkleinern; klappt das nicht, geht das Original raus. */
async function shrink(file) {
  try {
    const img = await createImageBitmap(file)
    const k = Math.min(1, 2000 / Math.max(img.width, img.height))
    const c = Object.assign(document.createElement('canvas'), { width: Math.round(img.width * k), height: Math.round(img.height * k) })
    c.getContext('2d').drawImage(img, 0, 0, c.width, c.height)
    const blob = await new Promise(r => c.toBlob(r, 'image/jpeg', 0.85))
    return blob ? new File([blob], file.name.replace(/\.\w+$/, '') + '.jpg', { type: 'image/jpeg' }) : file
  } catch { return file }
}
async function submit() {
  busy.value = true
  try {
    const v = f.value
    const t = await post('/reports', { ...v, short: v.short.trim(), scope: 'user', host_id: v.host_id ? Number(v.host_id) : null, customer_id: !v.host_id && v.customer_id ? Number(v.customer_id) : null })
    let lost = 0
    for (const s of shots.value) { try { await upload(`/reports/${t.id}/attachments`, await shrink(s.file), { silent: true }) } catch { lost++ } }
    toast(lost ? `Ticket angelegt, aber ${lost} ${lost === 1 ? 'Bild konnte' : 'Bilder konnten'} nicht hochgeladen werden` : 'Ticket angelegt', lost ? 'error' : 'success')
    loadTickets()
    router.replace('/tickets')
  } catch {} finally { busy.value = false }
}
function close() { window.history.state?.back ? router.back() : router.replace('/tickets') }
</script>

<template>
  <form class="page form" @submit.prevent="submit">
    <header class="head"><h1>Neues Ticket</h1><button type="button" class="icon" aria-label="Schließen" @click="close"><Ico name="x" /></button></header>
    <label class="field">Was ist los?<input v-model="f.short" maxlength="160" required placeholder="z. B. Drucker druckt nicht" enterkeyhint="next" /></label>
    <label class="field">Details<textarea v-model="f.details" rows="4" maxlength="8000"></textarea></label>
    <label v-if="store.customers.length" class="field">Kunde<select v-model="f.customer_id" @change="f.host_id = ''"><option value="">Kein bestimmter Kunde</option><option v-for="c in store.customers" :key="c.id" :value="c.id">{{ c.name }}</option></select></label>
    <label class="field">Gerät<select v-model="f.host_id"><option value="">Kein bestimmtes Gerät</option><option v-for="h in hosts" :key="h.id" :value="h.id">{{ h.name }}</option></select></label>
    <div class="field">Wichtigkeit<Seg v-model="f.priority" label="Wichtigkeit" :options="[['low', 'Gering'], ['normal', 'Wichtig'], ['high', 'Sehr wichtig']]" /></div>
    <label class="field">Gemeldet von<input v-model="f.name" maxlength="128" autocomplete="off" placeholder="Name" /></label>
    <label class="field">Rückruf<input v-model="f.contact" maxlength="128" autocomplete="off" placeholder="Telefon oder E-Mail" /></label>
    <label class="photo"><Ico name="cam" />Foto aufnehmen oder wählen<input type="file" accept="image/*" multiple @change="add" /></label>
    <ul v-if="shots.length" class="shots"><li v-for="(s, i) in shots" :key="s.url"><img :src="s.url" alt="" /><button type="button" :aria-label="`Bild ${i + 1} entfernen`" @click="remove(i)"><Ico name="x" :size="18" /></button></li></ul>
    <div class="send"><p v-if="needCustomer" class="sub">Bitte einen Kunden oder ein Gerät wählen.</p><button class="btn big main" :disabled="busy || !f.short.trim() || needCustomer"><span v-if="busy" class="spin"></span><template v-else>Ticket anlegen</template></button></div>
  </form>
</template>

<style scoped>
.form { padding-bottom: calc(110px + env(safe-area-inset-bottom)); }
.photo { position: relative; min-height: 64px; border: 1.5px dashed var(--muted); border-radius: 12px; display: flex; align-items: center; justify-content: center; gap: 10px; font-weight: 600; }
.photo input { position: absolute; inset: 0; opacity: 0; }
.photo:focus-within { outline: 2px solid var(--link); outline-offset: 2px; }
.shots { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }
.shots li { position: relative; aspect-ratio: 1; }
.shots img { width: 100%; height: 100%; object-fit: cover; border-radius: 10px; }
.shots button { position: absolute; top: 0; right: 0; width: 44px; height: 44px; display: grid; place-items: center; color: #fff; filter: drop-shadow(0 0 3px #000) drop-shadow(0 0 3px #000); }
.send { position: fixed; inset: auto 0 0; padding: 12px 18px calc(14px + env(safe-area-inset-bottom)); background: var(--s1); border-top: 1px solid var(--line); display: flex; flex-direction: column; align-items: center; gap: 8px; }
.send .btn { max-width: 604px; }
</style>
