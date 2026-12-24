/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

declare const process: { env: Record<string, string | undefined> };

// En développement (npm run dev, port 5173), l'API FastAPI tourne à côté sur le
// port 8001 : on la relaie pour rester en « même origine » (cookie de session,
// contrôle CSRF par l'en-tête Origin, WebSocket).
const backend = process.env.FACEGUARD_BACKEND ?? 'http://127.0.0.1:8001';

export default defineConfig({
  plugins: [react()],
  build: {
    // Servi par FastAPI (web/app.py) : même origine en production.
    outDir: '../web/spa',
    emptyOutDir: true,
  },
  server: {
    proxy: {
      '/api': { target: backend, changeOrigin: false },
      '/health': { target: backend },
      '/ws': { target: backend.replace(/^http/, 'ws'), ws: true },
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/test-setup.ts'],
  },
});
