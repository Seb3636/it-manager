import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  server: {
    proxy: { '/api': { target: 'http://localhost:8095', ws: true } },
  },
  build: { chunkSizeWarningLimit: 1200 },
})
