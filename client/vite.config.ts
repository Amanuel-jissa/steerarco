import { defineConfig, loadEnv } from 'vite';

const environment = loadEnv('development', '.', '');
export default defineConfig({
  build: { rollupOptions: { input: { main: 'index.html', evaluation: 'evaluation.html' } } },
  server: {
    port: 5173,
    strictPort: true,
    proxy: { '/v1': environment.STEERARCO_API_ORIGIN || 'http://127.0.0.1:8000', '/health': environment.STEERARCO_API_ORIGIN || 'http://127.0.0.1:8000' }
  }
});
