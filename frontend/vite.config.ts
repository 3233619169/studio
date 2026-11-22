import path from 'node:path'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  // 后端端口可在 .env.local 里用 STUDIO_API_TARGET 改：8088 落在 Windows
  // 动态端口排除段（7998–8097）时绑不上，前端代理会一律 502。
  const env = loadEnv(mode, process.cwd(), '')
  const apiTarget = process.env.STUDIO_API_TARGET || env.STUDIO_API_TARGET || 'http://127.0.0.1:8088'

  return {
    plugins: [
      react(),
      tailwindcss(),
    ],
    resolve: {
      alias: {
        '@': path.resolve(import.meta.dirname, './src'),
      },
    },
    server: {
      port: 5173,
      proxy: {
        '/api': {
          target: apiTarget,
          changeOrigin: true,
        },
        // 后端交付物（成片视频、档案页）静态目录
        '/deliver': {
          target: apiTarget,
          changeOrigin: true,
        },
        // 资产参考图静态服务代理
        '/assets/ref': {
          target: apiTarget,
          changeOrigin: true,
        },
      },
    },
  }
})
