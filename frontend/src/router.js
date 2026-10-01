import { createRouter, createWebHistory } from 'vue-router'

const routes = [
  { path: '/login', component: () => import('./views/Login.vue'), meta: { public: true } },
  { path: '/reset-password', component: () => import('./views/ResetPassword.vue'), meta: { public: true } },
  { path: '/', component: () => import('./views/Dashboard.vue') },
  { path: '/hosts', component: () => import('./views/Hosts.vue') },
  { path: '/checks', component: () => import('./views/Checks.vue') },
  { path: '/hosts/:id', component: () => import('./views/HostDetail.vue'), props: true },
  { path: '/network', component: () => import('./views/NetworkDevices.vue') },
  { path: '/network/:id', component: () => import('./views/DeviceDetail.vue'), props: true },
  { path: '/switches', redirect: '/network' },
  { path: '/switches/:id', redirect: to => `/network/${to.params.id}` },
  { path: '/certificates', component: () => import('./views/Certificates.vue') },
  { path: '/certificates/:id', component: () => import('./views/CertDetail.vue'), props: true },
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
  { path: '/backups', component: () => import('./views/Backups.vue') },
  { path: '/integrations/channels', redirect: '/notifications?tab=channels' },
  { path: '/integrations/:tab?', component: () => import('./views/Integrations.vue'), props: true },
  // former standalone pages, now part of Integrationen
  { path: '/credentials', redirect: '/integrations/ssh' },
  { path: '/network-credentials', redirect: '/integrations/snmp' },
  { path: '/dns', redirect: '/integrations/dns' },
  { path: '/targets', redirect: '/integrations/targets' },
  { path: '/api-tokens', redirect: '/integrations/api' },
  { path: '/audit', component: () => import('./views/Audit.vue') },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

export default createRouter({ history: createWebHistory(), routes })
