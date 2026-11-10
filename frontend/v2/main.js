import { createApp } from 'vue'
import App from './App.vue'
import router from './router'
import { loadBranding } from '../src/branding'
import './app.css'

// shared backend, shared login cookie – only the interface is a fresh, tile-based design
loadBranding().finally(() => createApp(App).use(router).mount('#app'))
