import { defineConfig } from 'vite';

// 前端只请求 /api/*，由 Vite 代理到本机数据服务（server/，默认 127.0.0.1:8787）
export default defineConfig({
  server: {
    proxy: {
      '/api': { target: 'http://127.0.0.1:8787', changeOrigin: true },
    },
  },
});
