import { defineConfig } from 'vite';
import tailwindcss from '@tailwindcss/vite';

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
