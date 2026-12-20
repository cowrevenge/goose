/**
 * Give the bundled goose BACKEND a real Windows version.
 *
 * Measured reason (Shane, 20 Dec, on the list as '[all] ... give the bundled goose.exe a real version (it
 * reports none today)'): Goose.exe carries FileVersion 1.63.0 but resources\bin\goose.exe - the binary that
 * actually answers - has NO version resource at all, so right-click > Properties shows nothing and
 * `(Get-Item goose.exe).VersionInfo.FileVersion` is empty. Two builds of the same version number are then
 * indistinguishable on disk, which is exactly the question he asked us to be able to answer.
 *
 * Why resedit and not a cargo rebuild: resedit is the library electron-builder itself uses to stamp Windows
 * resources (it is already in ui/node_modules), it is pure JavaScript, and it edits the PE resource section
 * in place. Rebuilding goose.exe to add a version resource would cost a full Rust build of a 175 MB binary to
 * change a resource - and would still not carry OUR commit, which is the part that matters to a person
 * asking 'did my change land?'.
 *
 * Careful, in the library's own words it is "not tested well for modifying executables yet" (README), so this
 * script does not trust itself: it backs the file up once, and after writing it RE-PARSES the file and asserts
 * the version it just wrote is there. `--check` prints what a file says today, which is the arm the control
 * runs before and after.
 *
 *   node scripts/stampBackendVersion.mjs --exe path\to\goose.exe --check
 *   node scripts/stampBackendVersion.mjs --exe path\to\goose.exe --version 1.63.0 --commit feb57b22a
 */
import fs from 'node:fs';
import { NtExecutable, NtExecutableResource } from 'pe-library';
import { Resource } from 'resedit';

const LANG_EN_US = 0x0409; // 1033
const CODEPAGE_UNICODE = 1200;

function arg(name, fallback = '') {
  const i = process.argv.indexOf(`--${name}`);
  return i >= 0 && process.argv[i + 1] && !process.argv[i + 1].startsWith('--')
    ? process.argv[i + 1]
    : fallback;
}

function readEntries(exePath) {
  const buf = fs.readFileSync(exePath);
  const exe = NtExecutable.from(buf);
  const res = NtExecutableResource.from(exe);
  return { exe, res, list: Resource.VersionInfo.fromEntries(res.entries) };
}

/** What a file claims about itself today. Empty object = it has no version resource at all. */
export function readVersion(exePath) {
  const { list } = readEntries(exePath);
  if (!list.length) return {};
  const vi = list[0];
  const out = {};
  // Use the library's own readers rather than walking the blocks: getStringValues returns the parsed
  // key/value map for a language, which is the thing we set - and a control that re-implements the parser
  // can only ever agree with itself.
  for (const lang of vi.getAllLanguagesForStringValues() ?? []) {
    Object.assign(out, vi.getStringValues(lang) ?? {});
  }
  const fixed = vi.fixedInfo;
  if (fixed) {
    out.__fileVersionMS = fixed.fileVersionMS;
    out.__productVersionMS = fixed.productVersionMS;
  }
  return out;
}

function stamp(exePath, version, commit, builtAt) {
  const { exe, res, list } = readEntries(exePath);
  const vi = list.length ? list[0] : Resource.VersionInfo.createEmpty();

  vi.setFileVersion(version, LANG_EN_US);
  vi.setProductVersion(version, LANG_EN_US);
  vi.setStringValues(
    { lang: LANG_EN_US, codepage: CODEPAGE_UNICODE },
    {
      FileDescription: 'Goose - the AI agent that gets the job done (team webui backend)',
      ProductName: 'Goose',
      CompanyName: 'AAIF (Agentic AI Foundation)',
      LegalCopyright: 'MIT License',
      OriginalFilename: 'goose.exe',
      InternalName: 'goose',
      // The two lines that answer 'did my change land?' - a person reading Properties, or the About box,
      // must see WHICH commit and WHEN this binary was built, not just the version every build shares.
      Comments: `commit ${commit || 'unknown'} built ${builtAt || 'unknown'}`,
    }
  );

  vi.outputToResourceEntries(res.entries);
  res.outputResource(exe);
  const out = Buffer.from(exe.generate());

  const bak = `${exePath}.pre-stamp.bak`;
  if (!fs.existsSync(bak)) {
    fs.copyFileSync(exePath, bak);
    console.log(`  backed up: ${bak}`);
  }
  // Write to a temp file first: a half-written 175 MB exe is a dead backend with no undo.
  const tmp = `${exePath}.stamping`;
  fs.writeFileSync(tmp, out);
  const back = readVersion(tmp);
  const got = back.FileVersion || '';
  const want = `${version}.0`;
  if (!got || !(got === want || got === version)) {
    console.log(`FAIL: wrote the resource but it does not read back (have ${JSON.stringify(got)} want ${want})`);
    fs.rmSync(tmp, { force: true });
    return 1;
  }
  fs.renameSync(tmp, exePath);
  console.log(`  stamped ${exePath}`);
  console.log(`  FileVersion=${back.FileVersion} ProductVersion=${back.ProductVersion}`);
  console.log(`  Comments=${back.Comments}`);
  console.log('VERDICT STAMP OK');
  return 0;
}

function main() {
  const exePath = arg('exe');
  if (!exePath || !fs.existsSync(exePath)) {
    console.log(`FAIL: no such file --exe ${exePath}`);
    return 2;
  }
  if (process.argv.includes('--check')) {
    const v = readVersion(exePath);
    const keys = Object.keys(v);
    console.log(`  ${exePath}`);
    if (!keys.length) {
      console.log('  NO VERSION RESOURCE (Properties will show nothing)');
      console.log('VERDICT CHECK: none');
      return 0;
    }
    for (const k of keys) console.log(`  ${k}=${v[k]}`);
    console.log('VERDICT CHECK: present');
    return 0;
  }
  const version = arg('version', '0.0.0');
  return stamp(exePath, version, arg('commit'), arg('built'));
}

if (process.argv[1] && process.argv[1].endsWith('stampBackendVersion.mjs')) {
  process.exit(main());
}
