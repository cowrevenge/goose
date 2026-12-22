/**
 * The command-steps contract parser, asked directly.
 *
 * These arms are what let a browser control say 'the model ignored the contract' honestly: the renderer is
 * only allowed to produce command cards when THIS function says the block is the shape, so a card count of
 * zero means the model did not emit it (not that the UI failed to notice).
 */
import { describe, expect, it } from 'vitest';
import { COMMAND_STEPS_LANGUAGE, parseCommandSteps, repairJsonEscapes } from '../commandContract';

// One backslash, spelled so nobody has to count them. See the note in commandContract.ts.
const B = String.fromCharCode(92);

describe('parseCommandSteps', () => {
  it('reads the contract we asked for', () => {
    const raw = JSON.stringify({
      steps: [
        { title: 'Extract', lang: 'powershell', command: 'Expand-Archive kit.zip' },
        {
          title: 'Apply, only if the dry run ends clean',
          lang: 'powershell',
          command: 'pwsh kit.ps1 -Apply',
        },
      ],
    });
    const steps = parseCommandSteps(raw);
    expect(steps).not.toBeNull();
    expect(steps!.length).toBe(2);
    expect(steps![1].command).toBe('pwsh kit.ps1 -Apply');
    expect(steps![1].title).toContain('dry run');
  });

  it('defaults the language instead of dropping a runnable line', () => {
    const steps = parseCommandSteps(JSON.stringify({ steps: [{ command: 'ls -la' }] }));
    expect(steps).toEqual([{ title: '', lang: 'powershell', command: 'ls -la' }]);
  });

  it('tolerates whitespace and a trailing newline (that is what a fence gives us)', () => {
    const steps = parseCommandSteps(`\n${JSON.stringify({ steps: [{ command: 'whoami' }] })}\n\n`);
    expect(steps![0].command).toBe('whoami');
  });

  it('is not fooled by prose that merely mentions steps', () => {
    expect(parseCommandSteps('1. Extract the kit\n2. Run the dry run')).toBeNull();
    expect(parseCommandSteps('"steps": [{"command":"x"}]')).toBeNull(); // not an object
  });

  it('refuses an empty steps array rather than rendering an empty card list', () => {
    expect(parseCommandSteps('{"steps":[]}')).toBeNull();
  });

  it('refuses a step with no command: it is not copyable, so it is not the contract', () => {
    expect(parseCommandSteps('{"steps":[{"title":"Extract"},{"command":"x"}]}')).toBeNull();
  });

  it('refuses other json the model may emit (a config blob, an array of strings)', () => {
    expect(parseCommandSteps('{"a":1,"b":2}')).toBeNull();
    expect(parseCommandSteps('["pwsh a.ps1","pwsh a.ps1 -Apply"]')).toBeNull();
    expect(parseCommandSteps('{"steps":["pwsh a.ps1"]}')).toBeNull(); // strings, not step objects
  });

  it('refuses half-written JSON instead of throwing at render time', () => {
    expect(parseCommandSteps('{"steps":[{"command":"x"')).toBeNull();
  });

  it('trims the command so a pasted line has no stray padding', () => {
    const steps = parseCommandSteps('{"steps":[{"command":"  whoami  ","title":" Who "}]}');
    expect(steps![0].command).toBe('whoami');
    expect(steps![0].title).toBe('Who');
  });

  it('agrees with the fence tag the rule asks for', () => {
    expect(COMMAND_STEPS_LANGUAGE).toBe('json');
  });

  // Measured on the box: Fast (qwen4-35b-a3b) emits the contract with MARKDOWN damage around it - a sentence
  // in front, or an unclosed ```json fence that leaves trailing prose inside the code block. Requiring the
  // whole block to be JSON left the person with raw json and no copy button, which is the failure this
  // feature exists to prevent. The contract itself stays strict: steps must be a non-empty array and every
  // entry must carry a command.
  it('recovers the contract when the model wrapped it in a sentence', () => {
    const steps = parseCommandSteps(
      'Sure, run these:\n{"steps":[{"title":"Go","lang":"powershell","command":"whoami"}]}\nLet me know if it fails.'
    );
    expect(steps).not.toBeNull();
    expect(steps![0].command).toBe('whoami');
    expect(steps![0].title).toBe('Go');
  });

  it('recovers when a broken fence left trailing prose inside the block', () => {
    const steps = parseCommandSteps('{"steps":[{"command":"ls"}]}\n\nThat is all you need.');
    expect(steps).not.toBeNull();
    expect(steps!.length).toBe(1);
  });

  it('does not end the object early on braces that live INSIDE a string', () => {
    const steps = parseCommandSteps(
      '{"steps":[{"title":"Pick {one}","command":"pwsh run.ps1 -Set {a,b}"}],"note":"see {also}"}'
    );
    expect(steps).not.toBeNull();
    expect(steps![0].command).toBe('pwsh run.ps1 -Set {a,b}');
  });

  it('keeps honouring escaped quotes while scanning', () => {
    const steps = parseCommandSteps('{"steps":[{"command":"echo \\"hi\\""}]}');
    expect(steps).not.toBeNull();
    expect(steps![0].command).toBe('echo "hi"');
  });

  it('an UNCLOSED object is still not a contract (no guessing at a tail)', () => {
    expect(parseCommandSteps('{"steps":[{"command":"x"}')).toBeNull();
  });

  it('prose with no object at all is not a contract', () => {
    expect(parseCommandSteps('just run the script and see')).toBeNull();
  });

  it('an object that is not our shape is still refused (tolerance is only about punctuation)', () => {
    expect(parseCommandSteps('prefix {"a":1} suffix')).toBeNull(); // no steps array
    expect(parseCommandSteps('prefix {"steps":[{"title":"no cmd"}]}')).toBeNull(); // entry without command
  });

  // ------------------------------------------------------------------ Windows paths (the Fast defect)
  // Measured on the box, 22 Dec: Fast wrote the contract in full - three steps, every one with a command - and
  // the page showed a raw json blob with no copy buttons, because a Windows path in a JSON string is not
  // valid JSON. Deep, which happens to double its backslashes, rendered cards. That asymmetry is what a staff
  // member sees, so it is what these arms hold the parser to.

  /** Fast's block, as the board logged it: single backslashes, which JSON.parse rejects. */
  const FAST_BLOCK = [
    '{"steps":[',
    '  {"title":"Extract the kit into Downloads","lang":"powershell","command":"Expand-Archive ' +
      '$HOME' +
      B +
      'Downloads' +
      B +
      'kit-999.zip -DestinationPath $HOME' +
      B +
      'Downloads"},',
    '  {"title":"Dry run","lang":"powershell","command":"pwsh $HOME' +
      B +
      'Downloads' +
      B +
      'kit-999' +
      B +
      'kit-999.ps1"},',
    '  {"title":"Apply, only if the dry run ends clean","lang":"powershell","command":"pwsh $HOME' +
      B +
      'Downloads' +
      B +
      'kit-999' +
      B +
      'kit-999.ps1 -Apply"}',
    ']}',
  ].join('\n');

  it('renders the contract when the model wrote a Windows path with single backslashes (Fast, verbatim)', () => {
    // the premise of the arm: this is what the model wrote, and it is NOT valid JSON
    expect(() => JSON.parse(FAST_BLOCK)).toThrow();
    const steps = parseCommandSteps(FAST_BLOCK);
    expect(steps).not.toBeNull();
    expect(steps!.length).toBe(3);
    expect(steps![0].command).toContain('$HOME' + B + 'Downloads' + B + 'kit-999.zip');
    expect(steps![2].command).toBe(
      'pwsh $HOME' + B + 'Downloads' + B + 'kit-999' + B + 'kit-999.ps1 -Apply'
    );
    expect(steps![2].title).toContain('dry run');
  });

  it('leaves a correctly escaped path alone (one backslash in, one backslash out)', () => {
    const good = '{"steps":[{"command":"pwsh ' + B + B + 'kit' + B + B + 'run.ps1"}]}';
    const steps = parseCommandSteps(good);
    expect(steps![0].command).toBe('pwsh ' + B + 'kit' + B + 'run.ps1');
  });

  it('does not disturb an escape that was legal to begin with', () => {
    const src =
      '{"steps":[{"command":"printf ' +
      B +
      'n' +
      B +
      't' +
      B +
      '"' +
      B +
      '"' +
      B +
      '/ok' +
      B +
      'u00e9"}]}';
    const steps = parseCommandSteps(src);
    expect(steps).not.toBeNull();
    // what the model wrote decodes to, escape by escape: newline, tab, two quotes, a solidus, and e-acute
    expect(steps![0].command).toBe(
      'printf ' +
        String.fromCharCode(10) +
        String.fromCharCode(9) +
        '"' +
        '"' +
        '/' +
        'ok' +
        String.fromCharCode(0xe9)
    );
  });

  it('still refuses half-written json even though it can now repair backslashes', () => {
    expect(
      parseCommandSteps('{"steps":[{"command":"pwsh ' + B + 'kit' + B + 'run.ps1"')
    ).toBeNull();
    expect(
      parseCommandSteps('{"steps":[{"command":"x"},{'),
      'the second entry never closes'
    ).toBeNull();
  });

  it('still refuses an object with no steps, repaired text or not', () => {
    expect(parseCommandSteps('prefix {"a":' + B + '1} suffix')).toBeNull();
  });

  // Everything that should be repaired has to be INSIDE a string: that is the only place a backslash means
  // anything in JSON, and the first version of this arm asserted 'a' outside one and 'failed' correctly
  // because the function was right and the expectation was not.
  const str = (s: string) => '"' + s + '"';
  it('repairJsonEscapes doubles only the backslashes that are not escapes', () => {
    expect(repairJsonEscapes(str('a' + B + 'b'))).toBe(str('a' + B + 'b')); // \b legal  -> untouched
    expect(repairJsonEscapes(str('a' + B + 't'))).toBe(str('a' + B + 't')); // \t legal  -> untouched
    expect(repairJsonEscapes(str('a' + B + 'z'))).toBe(str('a' + B + B + 'z')); // \z illegal-> doubled
    expect(repairJsonEscapes(str('a' + B + 'uzzz'))).toBe(str('a' + B + B + 'uzzz')); // \u needs 4 hex
    expect(repairJsonEscapes(str('a' + B + 'u00e9'))).toBe(str('a' + B + 'u00e9')); // real unicode escape kept
    expect(repairJsonEscapes(str('a' + B + '"' + B + '"'))).toBe(str('a' + B + '"' + B + '"'));
    expect(repairJsonEscapes('not a string ' + B)).toBe('not a string ' + B); // outside: left alone
  });
});
