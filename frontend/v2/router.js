import { createRouter, createWebHistory } from 'vue-router'

const routes = [
  { path: '/login', component: () => import('./views/Login.vue'), meta: { public: true } },
  { path: '/', component: () => import('./views/Dashboard.vue'), meta: { title: 'Übersicht' } },
  { path: '/customers', component: () => import('./views/Customers.vue'), meta: { title: 'Kunden' } },
  { path: '/documents', component: () => import('./views/Documents.vue'), meta: { title: 'Dokumente' } },
  { path: '/hosts', component: () => import('./views/Hosts.vue'), meta: { title: 'Hosts' } },
  { path: '/hosts/:id', component: () => import('./views/HostDetail.vue'), meta: { title: 'Host' } },
  { path: '/terminal/:id', component: () => import('./views/TerminalWindow.vue'), meta: { title: 'Terminal', bare: true } },
  { path: '/screen/:id', component: () => import('./views/DesktopWindow.vue'), meta: { title: 'Bildschirm', bare: true } },
  { path: '/network', component: () => import('./views/Network.vue'), meta: { title: 'Netzwerk' } },
  { path: '/network/:id', component: () => import('./views/DeviceDetail.vue'), meta: { title: 'Netzwerkgerät' } },
  { path: '/certificates', component: () => import('./views/Certificates.vue'), meta: { title: 'Zertifikate' } },
  { path: '/certificates/:id', component: () => import('./views/CertDetail.vue'), meta: { title: 'Zertifikat' } },
  { path: '/alerts', component: () => import('./views/Alerts.vue'), meta: { title: 'Alarme' } },
  { path: '/checks', component: () => import('./views/Checks.vue'), meta: { title: 'Checks' } },
  { path: '/webscan', component: () => import('./views/WebScan.vue'), meta: { title: 'Web-Sicherheit' } },
  { path: '/breachwatch', component: () => import('./views/BreachWatch.vue'), meta: { title: 'Datenleck-Überwachung' } },
  { path: '/notifications', component: () => import('./views/Notifications.vue'), meta: { title: 'Benachrichtigungen' } },
  { path: '/scripts', component: () => import('./views/Scripts.vue'), meta: { title: 'Skripte' } },
  { path: '/jobs', component: () => import('./views/Jobs.vue'), meta: { title: 'Zeitpläne' } },
  { path: '/runs', component: () => import('./views/Runs.vue'), meta: { title: 'Ausführungen' } },
  { path: '/runs/:id', component: () => import('./views/RunDetail.vue'), meta: { title: 'Ausführung' } },
  { path: '/backups', component: () => import('./views/Backups.vue'), meta: { title: 'Backups' } },
  { path: '/users', component: () => import('./views/Users.vue'), meta: { title: 'Benutzer' } },
  { path: '/settings', component: () => import('./views/Settings.vue'), meta: { title: 'Einstellungen' } },
  { path: '/audit', component: () => import('./views/Audit.vue'), meta: { title: 'Audit-Log' } },
  { path: '/profile', component: () => import('./views/Profile.vue'), meta: { title: 'Profil' } },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

export default createRouter({ history: createWebHistory('/v2'), routes })
