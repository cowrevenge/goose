import { defineConfig } from 'vite';
import { readFileSync } from 'node:fs';
import { buildStampDefine } from './scripts/viteBuildStamp.mjs';

// The About menu lives in THIS process, so the stamp has to be compiled into it as well as into the
// renderer. Measured reason (Shane, 20 Dec): Settings showed the stamp while Help > About Goose still said
// only 'Version 1.63.0', which is the number every build of this line carries - so it answered nothing about
// whether OUR change landed. Same define, same script, so the two surfaces can never disagree.
const APP_VERSION = JSON.parse(
  readFileSync(new URL('./package.json', import.meta.url), 'utf-8')
).version;

// https://vitejs.dev/config
export default defineConfig({
  define: {
    'process.env.GITHUB_OWNER': JSON.stringify(process.env.GITHUB_OWNER || 'aaif-goose'),
    'process.env.GITHUB_REPO': JSON.stringify(process.env.GITHUB_REPO || 'goose'),
    'process.env.GOOSE_BUNDLE_NAME': JSON.stringify(process.env.GOOSE_BUNDLE_NAME || 'Goose'),
    'import.meta.env.VITE_GOOSE_BUILD_INFO': buildStampDefine(APP_VERSION),
  },
});
