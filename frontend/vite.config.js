// The landing site (React + React Bits). `npm run build` writes into the Python package, so the app
// serves it offline without Node: `/` is the site, `/app` the app. `npm run dev` proxies the app's routes.
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

const APP = 'http://127.0.0.1:8765';

export default defineConfig({
  base: '/site/',
  plugins: [react()],
  build: {
    outDir: '../virtual_surgeon/interfaces/web/site',
    emptyOutDir: true,
    chunkSizeWarningLimit: 900,
  },
  server: {
    port: 5173,
    proxy: { '/static': APP, '/api': APP, '/app': APP },
  },
});
