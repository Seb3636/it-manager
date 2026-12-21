import { createApp } from 'vue'
import App from './App.vue'
import router from './router'
import { loadBranding } from '../src/branding'
import { store } from '../v2/store'
import { applyTheme } from './ui'
import './install'
import './app.css'

// Handy-App: gleiche API, gleicher Login und gleicher Live-Kanal wie v2, eigene Oberfläche für unterwegs
applyTheme(store.theme)
loadBranding().finally(() => {
  document.getElementById('custom-css')?.remove()   // eigenes CSS aus dem Branding ist für die großen Oberflächen geschrieben
  createApp(App).use(router).mount('#app')
})
