import { defineConfig } from 'vite';
import tailwindcss from '@tailwindcss/vite';
import { readFileSync } from 'node:fs';
import { buildStampDefine } from './scripts/viteBuildStamp.mjs';

const APP_VERSION = JSON.parse(readFileSync('./package.json', 'utf-8')).version;

/**
 * Browser build of Goose Desktop for the team GUI.
 *
 * This is Desktop's own renderer config (vite.renderer.config.mts) with three changes and nothing
 * else: the entry is index-web.html (which boots src/web/web.tsx -> the preload shim -> Desktop's App),
 * the output goes to cow/web/ui/desktop-dist so backend.py serves it, and the tunnel define is off
 * because a browser cannot open a tunnel. Same Tailwind plugin, same tokens, same components.
 */
export default defineConfig({
  plugins: [tailwindcss()],

  define: {
    'process.env.GOOSE_TUNNEL': JSON.stringify(false),
    // which build is this? the renderer shows the commit + built time (Shane, 20 Dec: 'I have no idea what
    // desktop version we are running now' - because 1.63.0 is the same string for every build we make)
    'import.meta.env.VITE_GOOSE_BUILD_INFO': buildStampDefine(APP_VERSION),
  },

  base: './',

  build: {
    target: 'esnext',
    outDir: '../../cow/web/ui/desktop-dist',
    emptyOutDir: true,
    rollupOptions: {
      input: 'index-web.html',
    },
    // Desktop is a big app; the number is informational, the budget is not what we ship.
    chunkSizeWarningLimit: 4000,
  },

  server: {
    port: 5273,
  },
});
