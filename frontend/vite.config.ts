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
        // 内容寻址媒体对象（assets/objects/<sha>.<ext>），带 ?project= 多项目作用域
        '/assets/objects': {
          target: apiTarget,
          changeOrigin: true,
        },
      },
    },
    build: {
      // Vite 8 的打包器是 rolldown：分包配置走 output.codeSplitting
      // （旧的 output.manualChunks / advancedChunks 已废弃，类型上也不再推荐）。
      // 业务页面由 React.lazy 自动切块；这里只把长期稳定的第三方按用途固定成
      // 「运行时 / UI 组件 / 图标」三块，让主包只装应用自身代码，命中缓存也更稳。
      rolldownOptions: {
        output: {
          codeSplitting: {
            groups: [
              {
                name: 'vendor-react',
                test: /node_modules[\\/](react|react-dom|scheduler)[\\/]/,
                priority: 3,
              },
              {
                name: 'vendor-ui',
                test: /node_modules[\\/](@radix-ui|radix-ui|cmdk|sonner|motion|tailwind-merge|clsx|class-variance-authority)[\\/]/,
                priority: 2,
              },
              {
                name: 'vendor-icons',
                test: /node_modules[\\/]lucide-react[\\/]/,
                priority: 2,
              },
            ],
          },
        },
      },
    },
  }
})
