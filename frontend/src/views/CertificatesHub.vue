<script setup>
import { defineAsyncComponent, h } from 'vue'
import Hub from '../components/Hub.vue'

const lazy = loader => defineAsyncComponent(loader)
const settings = defineAsyncComponent(async () => {
  const c = (await import('./Settings.vue')).default
  return { render: () => h(c, { section: 'acme' }) }
})
// everything around certificates in one place: certificates, DNS validation, distribution, ACME account
const TABS = [
  { key: 'certs', label: 'Zertifikate', comp: lazy(() => import('./Certificates.vue')) },
  { key: 'dns', label: 'DNS-Provider', comp: lazy(() => import('./DnsProviders.vue')) },
  { key: 'targets', label: 'Verteilziele', comp: lazy(() => import('./Targets.vue')) },
  { key: 'acme', label: 'ACME-Konto', comp: settings, role: 'admin' },
]
</script>

<template><Hub title="Zertifikate" :tabs="TABS" /></template>
