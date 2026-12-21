import { resolve } from 'path'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  server: {
    proxy: { '/api': { target: 'http://localhost:8095', ws: true } },
  },
  build: {
    chunkSizeWarningLimit: 1200,
    rollupOptions: {
      // drei SPAs aus einem Build: klassisch (/classic), modern (/) und Handy-App (/app)
      input: {
        main: resolve(__dirname, 'index.html'),
        v2: resolve(__dirname, 'v2/index.html'),
        app: resolve(__dirname, 'app/index.html'),
      },
    },
  },
})
