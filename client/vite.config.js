import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import { fileURLToPath } from 'node:url'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    fs: { allow: ['.', '../shared'].map(dir => fileURLToPath(new URL(dir, import.meta.url))) },
  },
})
