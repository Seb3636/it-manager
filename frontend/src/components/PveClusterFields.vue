<script setup>
// Cluster-Schalter und Liste der Ersatz-Nodes für den Proxmox-Zugang (Geräteformular v1/v2 und Host-Dialog).
// Ändert form.pve_cluster und form.pve_nodes ([{ url, host_id }]) direkt.
const props = defineProps({ form: Object, hosts: { type: Array, default: () => [] } })

function toggle(e) {
  props.form.pve_cluster = e.target.checked
  if (e.target.checked && !props.form.pve_nodes.length) add()
}
function add() { props.form.pve_nodes.push({ url: '', host_id: null }) }
function pick(n, id) {
  n.host_id = id || null
  const h = props.hosts.find(x => x.id === n.host_id)
  if (h) n.url = `https://${h.address}:8006`
}
</script>

<template>
  <div class="pvc">
    <label class="chk"><input type="checkbox" :checked="form.pve_cluster" @change="toggle" /> <strong>Cluster</strong></label>
    <template v-if="form.pve_cluster">
      <div class="muted small">Dieser Eintrag meldet für den ganzen Cluster. Fällt der oben eingetragene Node aus, wird der nächste aus der Liste gefragt.
        Andere Einträge desselben Clusters bleiben sichtbar, erzeugen aber keine doppelten Proxmox-Meldungen mehr.</div>
      <div v-for="(n, i) in form.pve_nodes" :key="i" class="noderow">
        <select :value="n.host_id || ''" :aria-label="`Cluster-Node ${i + 2}: Host`" @change="pick(n, +$event.target.value)">
          <option value="">– nur Adresse –</option>
          <option v-for="h in hosts.filter(x => x.platform !== 'windows')" :key="h.id" :value="h.id">{{ h.name }} ({{ h.address }})</option></select>
        <input v-model="n.url" class="mono" :aria-label="`Cluster-Node ${i + 2}: URL`" placeholder="https://192.168.1.11:8006" />
        <button type="button" class="btn sm ghost" title="Node entfernen" @click="form.pve_nodes.splice(i, 1)">✕</button>
      </div>
      <button type="button" class="btn sm" style="justify-self:start" @click="add">+ Cluster-Node</button>
      <div class="muted small">Das API-Token gilt clusterweit und wird für alle Nodes verwendet. Ist ein Node als Host mit Agent angelegt, bitte den Host wählen:
        Dann läuft die Abfrage über dessen eigenen Agent.</div>
    </template>
  </div>
</template>

<style scoped>
.pvc { display: grid; gap: 8px; margin-top: 12px; }
.chk { display: flex; align-items: center; gap: 6px; }
.chk input { width: auto; }
.noderow { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.3fr) auto; gap: 8px; align-items: center; }
.noderow > * { min-width: 0; }
@media (max-width: 560px) { .noderow { grid-template-columns: minmax(0, 1fr) auto; } .noderow select { grid-column: 1 / -1; } }
</style>
