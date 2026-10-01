<script setup>
import { defineAsyncComponent, h } from 'vue'
import Hub from '../components/Hub.vue'

const section = s => defineAsyncComponent(async () => {
  const c = (await import('./Settings.vue')).default
  return { render: () => h(c, { section: s }) }
})
const TABS = [
  { key: 'general', label: 'Allgemein', comp: section('general') },
  { key: 'branding', label: 'Erscheinungsbild', comp: defineAsyncComponent(() => import('./Branding.vue')) },
  { key: 'sso', label: 'Anmeldung & SSO', comp: section('sso') },
  { key: 'catalog', label: 'Listen & Typen', comp: defineAsyncComponent(() => import('../components/CatalogSettings.vue')) },
]
</script>

<template><Hub title="Einstellungen" :tabs="TABS" /></template>
