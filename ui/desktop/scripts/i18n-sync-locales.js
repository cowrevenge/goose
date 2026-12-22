#!/usr/bin/env node
/**
 * Fill missing keys in every translated locale catalog from en.json (English defaultMessage fallback).
 *
 * formatjs extract only rewrites en.json, while i18n-validate-locale.js requires every locale to mirror
 * its keys exactly. Run this after extract (i18n:extract does) so adding a message to the source never
 * leaves all 16 locale catalogs failing validation. Existing translations and per-locale key order are
 * preserved; missing entries are appended in en.json key order. The file's own line endings and
 * 2-space formatting are kept. Idempotent: catalogs that already match are not rewritten.
 */
const fs = require('fs');
const path = require('path');

const projectDir = path.join(__dirname, '..');
const messagesDir = path.join(projectDir, 'src', 'i18n', 'messages');
const enPath = path.join(messagesDir, 'en.json');

const en = JSON.parse(fs.readFileSync(enPath, 'utf8'));
const enKeys = Object.keys(en);
const localeFiles = fs
  .readdirSync(messagesDir)
  .filter((file) => file.endsWith('.json') && file !== 'en.json')
  .sort();

let changed = 0;
for (const file of localeFiles) {
  const filePath = path.join(messagesDir, file);
  const raw = fs.readFileSync(filePath, 'utf8');
  const eol = raw.includes('\r\n') ? '\r\n' : '\n';
  const catalog = JSON.parse(raw);
  const missing = enKeys.filter((key) => !(key in catalog));
  if (missing.length === 0) {
    continue;
  }
  for (const key of missing) {
    const entry = en[key];
    catalog[key] = entry.description
      ? { defaultMessage: entry.defaultMessage, description: entry.description }
      : { defaultMessage: entry.defaultMessage };
  }
  const output = JSON.stringify(catalog, null, 2).replace(/\n/g, eol) + eol;
  fs.writeFileSync(filePath, output);
  changed += 1;
  console.log(`${file}: added ${missing.length} keys (now ${Object.keys(catalog).length})`);
}

if (changed === 0) {
  console.log(
    `All ${localeFiles.length} locale catalogs already mirror en.json (${enKeys.length} messages).`
  );
} else {
  console.log(`Synced ${changed} of ${localeFiles.length} locale catalogs.`);
}
