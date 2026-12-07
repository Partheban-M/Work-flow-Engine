import { resolve } from 'node:path'
import { defineConfig } from 'electron-vite'
import react from '@vitejs/plugin-react'

const shared = resolve(__dirname, 'src/shared')

export default defineConfig({
  main: {
    resolve: { alias: { '@shared': shared } }
  },
  preload: {
    resolve: { alias: { '@shared': shared } },
    build: {
      // sandboxed preload scripts must be one self-contained CommonJS file
      externalizeDeps: false,
      rollupOptions: { output: { format: 'cjs', entryFileNames: '[name].cjs' } }
    }
  },
  renderer: {
    resolve: {
      alias: { '@shared': shared, '@ui': resolve(__dirname, 'src/renderer/src/ui') }
    },
    plugins: [react()],
    build: {
      rollupOptions: {
        input: {
          customer: resolve(__dirname, 'src/renderer/customer.html'),
          partner: resolve(__dirname, 'src/renderer/partner.html')
        }
      }
    }
  }
})
