import { defineConfig } from 'vite';
import tailwindcss from '@tailwindcss/vite';
import { readFileSync } from 'node:fs';
import { buildStampDefine } from './scripts/viteBuildStamp.mjs';

const APP_VERSION = JSON.parse(readFileSync('./package.json', 'utf-8')).version;

// https://vitejs.dev/config
export default defineConfig({
  define: {
    'process.env.GOOSE_TUNNEL': JSON.stringify(process.env.GOOSE_TUNNEL !== 'no' && process.env.GOOSE_TUNNEL !== 'none'),
    // the build stamp Settings/About shows (Shane, 20 Dec: two different builds both claim 1.63.0, so the
    // version number alone cannot answer 'did my change land?'). Commit + built time come from git at build.
    'import.meta.env.VITE_GOOSE_BUILD_INFO': buildStampDefine(APP_VERSION),
  },

  plugins: [tailwindcss()],

  // Vite caches a copy of @aaif/goose-acp-client and doesn't notice when we rebuild it
  // locally, so it serves stale code until you clear node_modules/.vite by hand.
  // Excluding it makes Vite always read the latest ui/goose-acp-client/dist build.
  // Dev-server only — release builds ignore optimizeDeps.
  optimizeDeps: {
    exclude: ['@aaif/goose-acp-client'],
  },

  build: {
    target: 'esnext'
  },
});
