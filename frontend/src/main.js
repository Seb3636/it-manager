import { createApp } from 'vue'
import App from './App.vue'
import { loadBranding } from './branding'
import router from './router'
import './style.css'

loadBranding().finally(() => createApp(App).use(router).mount('#app'))
