/**
 * The command-steps contract, and nothing else.
 *
 * Why this exists: we told the models (via each goose home's config/AGENTS.md) to give commands as fenced
 * code blocks with a copy button. Fast obeys. Deep - the reasoning model - answered in numbered prose twice
 * on a row where the UI was otherwise fine, and a rule a model can quietly ignore is not a contract. So the
 * rule now asks for ONE machine-checkable shape and the UI renders exactly that:
 *
 *   ```json
 *   {"steps":[{"title":"Dry run","lang":"powershell","command":"pwsh .\\kit.ps1"}]}
 *   ```
 *
 * Parsing lives here (not inside the component) so a test can ask the shipping function with known answers,
 * which is the only way to know the renderer is being driven by the contract rather than by prose that
 * happens to look like one. Fail-closed by construction: anything that is not the shape returns null and the
 * caller renders the block as ordinary code, so a model that half-follows never blanks an answer.
 */

export interface CommandStep {
  title: string;
  lang: string;
  command: string;
}

/** The fence tag we ask for. 'json' so a model that ignores us still produces something a human can read. */
export const COMMAND_STEPS_LANGUAGE = 'json';

const DEFAULT_LANG = 'powershell';

function asString(v: unknown): string {
  return typeof v === 'string' ? v.trim() : '';
}

/**
 * Find the first balanced {...} in a blob of text, honouring strings and escapes.
 *
 * Why: Fast (qwen4-35b-a3b) has been measured emitting the contract with markdown damage around it - a
 * ```json fence that is never closed so markdown-it swallows the trailing prose into the code block, or the
 * block preceded by a sentence. Requiring the WHOLE block to be JSON left the person staring at raw json with
 * no copy button, which is the exact thing this feature exists to prevent. This does not make the parser
 * lenient about the CONTRACT (steps must still be an array and every entry must carry a command below) - it
 * only stops requiring the model's punctuation to be perfect. A half-written object returns null.
 */
function firstJsonObject(text: string): string | null {
  const start = text.indexOf('{');
  if (start < 0) return null;
  let depth = 0;
  let inString = false;
  let escaped = false;
  for (let i = start; i < text.length; i++) {
    const ch = text[i];
    if (inString) {
      if (escaped) escaped = false;
      else if (ch === '\\') escaped = true;
      else if (ch === '"') inString = false;
      continue;
    }
    if (ch === '"') inString = true;
    else if (ch === '{') depth++;
    else if (ch === '}') {
      depth--;
      if (depth === 0) return text.slice(start, i + 1);
    }
  }
  return null; // never closed: not a contract, and not worth guessing at
}

/**
 * Parse the contract out of a fenced block's text. Returns null unless this is unmistakably the shape:
 * an object with a non-empty `steps` array whose entries each carry a `command`. Deliberately strict about
 * `command` and deliberately tolerant about `title`/`lang`, because the command is the part a person copies
 * and a missing label is not a reason to drop a runnable line.
 */
// The backslash, without a backslash literal anywhere in this file's source: a patch script that has to
// escape it twice (python string -> TypeScript string -> JSON string) is how this rule got written wrong the
// first time, and the failure was SILENT (the comparison simply never matched, so nothing was repaired).
const BS = String.fromCharCode(92);
const JSON_ESCAPE_START = '"/bfnrtu' + BS;

/**
 * Repair the one thing models get wrong when the command is a Windows path.
 *
 * A model that writes pwsh $HOME\Downloads\kit.ps1 inside a JSON string produces text a human reads
 * correctly and JSON.parse rejects: \D, \k, \p are not JSON escapes. The fix is textual and local - a
 * backslash inside a string that does not begin a legal escape becomes a doubled backslash, which is what the
 * model meant. Nothing else is rewritten: keys, numbers, structure and quotes stay exactly as they came.
 */
export function repairJsonEscapes(text: string): string {
  let out = '';
  let inString = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (!inString) {
      if (ch === '"') inString = true;
      out += ch;
      continue;
    }
    if (ch !== BS) {
      if (ch === '"') inString = false;
      out += ch;
      continue;
    }
    // inside a string, on a backslash: is this a legal escape?
    const next = text[i + 1];
    const legal = next !== undefined && JSON_ESCAPE_START.indexOf(next) >= 0
      && (next !== 'u' || /^[0-9a-fA-F]{4}$/.test(text.slice(i + 2, i + 6)));
    if (legal) {
      out += BS;
      out += next;
      i += 1;
      continue;
    }
    out += BS + BS;            // the model meant one literal backslash; JSON needs two
  }
  return out;
}

export function parseCommandSteps(raw: string | undefined | null): CommandStep[] | null {
  const text = (raw ?? '').trim();
  if (!text) return null;
  // Four attempts, most-faithful first: the text as given, then the same text with lone backslashes doubled
  // (a Windows path is valid content and invalid JSON), then the balanced-object scan of each. The scan runs
  // on the REPAIRED text too because its string tracker is the thing a lone backslash desyncs.
  const candidates = [text, repairJsonEscapes(text)];
  let parsed: unknown;
  let ok = false;
  for (const c of candidates) {
    try {
      parsed = JSON.parse(c);
      ok = true;
      break;
    } catch {
      /* try the next shape */
    }
  }
  if (!ok) {
    for (const c of candidates) {
      const candidate = firstJsonObject(c);
      if (!candidate) continue;                           // no closed object at all: not a contract
      try {
        parsed = JSON.parse(candidate);
        ok = true;
        break;
      } catch {
        /* half-written JSON is not a contract: fall through */
      }
    }
    if (!ok) return null;
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null;
  const steps = (parsed as { steps?: unknown }).steps;
  if (!Array.isArray(steps) || steps.length === 0) return null;
  const out: CommandStep[] = [];
  for (const item of steps) {
    if (!item || typeof item !== 'object') return null;   // one bad entry fails the whole block: it is
    const command = asString((item as { command?: unknown }).command);
    if (!command) return null;                            // likely a different JSON, not our contract
    const title = asString((item as { title?: unknown }).title);
    const lang = asString((item as { lang?: unknown }).lang) || DEFAULT_LANG;
    out.push({ title, lang, command });
  }
  return out;
}
