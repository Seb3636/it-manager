import { createRouter, createWebHistory } from 'vue-router'

const routes = [
  { path: '/login', component: () => import('./views/Login.vue'), meta: { public: true } },
  { path: '/', component: () => import('./views/Lage.vue'), meta: { tab: 'lage' } },
  { path: '/hosts', component: () => import('./views/Geraete.vue'), meta: { tab: 'geraete' } },
  { path: '/hosts/:id(\\d+)', component: () => import('./views/Host.vue'), meta: { tab: 'geraete', detail: true } },
  { path: '/network/:id(\\d+)', component: () => import('./views/Netzgeraet.vue'), meta: { tab: 'geraete', detail: true } },
  { path: '/tickets', component: () => import('./views/Tickets.vue'), meta: { tab: 'tickets' } },
  { path: '/tickets/new', component: () => import('./views/NeuesTicket.vue'), meta: { tab: 'tickets', full: true } },
  { path: '/feeds', component: () => import('./views/Feeds.vue'), meta: { tab: 'feeds' } },
  { path: '/feeds/:id(\\d+)', component: () => import('./views/Meldung.vue'), meta: { tab: 'feeds', full: true, detail: true } },
  { path: '/more', component: () => import('./views/Mehr.vue'), meta: { tab: 'mehr' } },
  { path: '/:rest(.*)*', redirect: '/' },
]

export default createRouter({
  history: createWebHistory('/app'),
  routes,
  scrollBehavior: (to, from, saved) => saved || { top: 0 },
})
