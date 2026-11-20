import { defineConfig } from 'vite'
import { svelte } from '@sveltejs/vite-plugin-svelte'

// https://vite.dev/config/
export default defineConfig({
  plugins: [svelte()],
  // signalsmith-stretch serialises its processor class with toString() into the
  // AudioWorklet scope. Down-levelling class fields injects helpers
  // (__publicField) that don't exist there, so keep it untransformed.
  optimizeDeps: { exclude: ['signalsmith-stretch'] },
  esbuild: { target: 'es2022' },
  build: { target: 'es2022' },
})
