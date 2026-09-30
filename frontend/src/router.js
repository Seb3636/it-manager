import { createRouter, createWebHistory } from 'vue-router'

const routes = [
  { path: '/login', component: () => import('./views/Login.vue'), meta: { public: true } },
  { path: '/', component: () => import('./views/Dashboard.vue') },
  { path: '/hosts', component: () => import('./views/Hosts.vue') },
  { path: '/hosts/:id', component: () => import('./views/HostDetail.vue'), props: true },
  { path: '/network', component: () => import('./views/NetworkDevices.vue') },
  { path: '/network/:id', component: () => import('./views/DeviceDetail.vue'), props: true },
  { path: '/network-credentials', component: () => import('./views/SnmpCredentials.vue') },
  { path: '/switches', redirect: '/network' },
  { path: '/switches/:id', redirect: to => `/network/${to.params.id}` },
  { path: '/credentials', component: () => import('./views/Credentials.vue') },
  { path: '/certificates', component: () => import('./views/Certificates.vue') },
  { path: '/certificates/:id', component: () => import('./views/CertDetail.vue'), props: true },
  { path: '/dns', component: () => import('./views/DnsProviders.vue') },
  { path: '/targets', component: () => import('./views/Targets.vue') },
  { path: '/scripts', component: () => import('./views/Scripts.vue') },
  { path: '/jobs', component: () => import('./views/Jobs.vue') },
  { path: '/runs', component: () => import('./views/Runs.vue') },
  { path: '/runs/:id', component: () => import('./views/RunDetail.vue'), props: true },
  { path: '/notifications', component: () => import('./views/Notifications.vue') },
  { path: '/alerts', component: () => import('./views/Alerts.vue') },
  { path: '/users', component: () => import('./views/Users.vue') },
  { path: '/settings', component: () => import('./views/Settings.vue') },
  { path: '/profile', component: () => import('./views/Profile.vue') },
  { path: '/branding', component: () => import('./views/Branding.vue') },
  { path: '/api-tokens', component: () => import('./views/ApiTokens.vue') },
  { path: '/audit', component: () => import('./views/Audit.vue') },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

export default createRouter({ history: createWebHistory(), routes })
