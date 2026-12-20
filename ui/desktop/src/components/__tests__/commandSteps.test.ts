/**
 * The command-steps contract parser, asked directly.
 *
 * These arms are what let a browser control say 'the model ignored the contract' honestly: the renderer is
 * only allowed to produce command cards when THIS function says the block is the shape, so a card count of
 * zero means the model did not emit it (not that the UI failed to notice).
 */
import { describe, expect, it } from 'vitest';
import { COMMAND_STEPS_LANGUAGE, parseCommandSteps } from '../commandContract';

describe('parseCommandSteps', () => {
  it('reads the contract we asked for', () => {
    const raw = JSON.stringify({
      steps: [
        { title: 'Extract', lang: 'powershell', command: 'Expand-Archive kit.zip' },
        { title: 'Apply, only if the dry run ends clean', lang: 'powershell', command: 'pwsh kit.ps1 -Apply' },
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
    expect(parseCommandSteps('"steps": [{"command":"x"}]')).toBeNull();  // not an object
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
    expect(parseCommandSteps('{"steps":["pwsh a.ps1"]}')).toBeNull();   // strings, not step objects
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
    expect(parseCommandSteps('prefix {"a":1} suffix')).toBeNull();          // no steps array
    expect(parseCommandSteps('prefix {"steps":[{"title":"no cmd"}]}')).toBeNull(); // entry without command
  });
});
