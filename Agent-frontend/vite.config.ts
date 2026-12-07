/// <reference types="vitest/config" />
import { defineConfig } from 'vite'
import path from 'path'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'


function figmaAssetResolver() {
  return {
    name: 'figma-asset-resolver',
    resolveId(id) {
      if (id.startsWith('figma:asset/')) {
        const filename = id.replace('figma:asset/', '')
        return path.resolve(__dirname, 'src/assets', filename)
      }
    },
  }
}

// 后端默认监听 3000；dev 阶段前端跑 5173（对齐后端 CORS 放行端口），
// 通过 proxy 把 /api 透到后端，前端只需用相对路径 /api，cookie 同源不丢。
const apiProxyTarget = process.env.VITE_API_PROXY_TARGET ?? 'http://localhost:3000'

export default defineConfig({
  plugins: [
    figmaAssetResolver(),
    // The React and Tailwind plugins are both required for Make, even if
    // Tailwind is not being actively used – do not remove them
    react(),
    tailwindcss(),
  ],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: apiProxyTarget,
        changeOrigin: true,
        timeout: 360_000,
        proxyTimeout: 360_000,
      },
    },
  },
  resolve: {
    alias: {
      // Alias @ to the src directory
      '@': path.resolve(__dirname, './src'),
    },
  },

  // MapLibre 是最大的稳定依赖，单独拆包供浏览器长期缓存；其余依赖交给 Rollup
  // 维护依赖图，避免过度手工分包产生 vendor 之间的循环 chunk。
  build: {
    sourcemap: false,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes('maplibre-gl')) return 'vendor-map'
          return undefined
        },
      },
    },
    chunkSizeWarningLimit: 1100,
  },

  // File types to support raw imports. Never add .css, .tsx, or .ts files to this.
  assetsInclude: ['**/*.svg', '**/*.csv'],

  // 组件单测：jsdom 提供 DOM，setup 注入 @testing-library/jest-dom 断言并自动 cleanup。
  // 只跑 src 下 *.test.tsx，不碰构建。
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/test/setup.ts'],
    include: ['src/**/*.test.{ts,tsx}'],
  },
})
