import { createRouter, createWebHistory } from 'vue-router'

const routes = [
  { path: '/login', component: () => import('./views/Login.vue'), meta: { public: true } },
  { path: '/', component: () => import('./views/Dashboard.vue'), meta: { title: 'Übersicht' } },
  { path: '/hosts', component: () => import('./views/Hosts.vue'), meta: { title: 'Hosts' } },
  { path: '/network', component: () => import('./views/Network.vue'), meta: { title: 'Netzwerk' } },
  { path: '/certificates', component: () => import('./views/Certificates.vue'), meta: { title: 'Zertifikate' } },
  { path: '/alerts', component: () => import('./views/Alerts.vue'), meta: { title: 'Alarme' } },
  { path: '/profile', component: () => import('./views/Profile.vue'), meta: { title: 'Profil' } },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

export default createRouter({ history: createWebHistory('/v2'), routes })
