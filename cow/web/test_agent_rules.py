"""Offline control for the harness rule goose sends with every request (cow/web/gateway.py).

Shane, 19 Dec: the commands the agent tells a person to run must arrive as copyable blocks under numbered
steps - he labelled it an ALL requirement. It lives in gateway.py because goose reads a hints file from its
own config dir (crates/goose/src/hints/load_hints.rs global_hint_paths -> Paths::in_config_dir('AGENTS.md'),
and Paths::config_dir() honours GOOSE_PATH_ROOT - the home we set per user+profile).

20 Dec: the fenced-block wording became a MACHINE-CHECKABLE contract. Measured: Fast obeyed the rule and
Deep - the reasoning model - answered in numbered prose on two consecutive attempts while the UI was fine.
A rule a model can quietly ignore is not a rule, so the answer must now end with one fenced ```json block
{"steps":[{"title","lang","command"}]}, which ui/desktop/src/components/commandContract.ts parses and
CommandSteps.tsx renders as numbered cards with a copy button each. The arms below pin both ends: the text
of the rule, and that the rule's fence tag is the tag the renderer recognises (so they cannot drift).

Arms, and the NO each one can say:
  - writes the rules file the first time, at <home>/config/AGENTS.md (a rule nobody can see is inert);
  - a second start changes NOTHING (an idempotent writer, or every worker start rewrites a file goose may
    be reading);
  - OUR file with STALE text is refreshed (the rule has to be able to change without deleting homes);
  - a file a HUMAN wrote is left completely alone (we do not own their instructions);
  - a home that cannot take the file does not stop a chat from starting (polish must not become a failure);
  - the rule text still carries what makes a small local model obey it: the fence, the step keys, one step
    per entry, the apply condition, the example, and the no-double-post instruction;
  - the call site exists in worker_for, so a chat actually gets it (asserted against the shipping source).

Run: python test_agent_rules.py
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, r'C:\goose-src\cow\web')
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

import gateway  # noqa: E402

REPO = r'C:\goose-src'
FAILS = []


def note(name, ok, detail=''):
    print(f'[{ "PASS" if ok else "FAIL"}] {name}  {str(detail)[:170]}')
    if not ok:
        FAILS.append(name)


def rules_path(home):
    return os.path.join(home, 'config', gateway.AGENTS_RULES_FILENAME)


def main():
    base = tempfile.mkdtemp(prefix='cowweb-rules-')
    try:
        # 1. first write
        home = os.path.join(base, 'staff01__Fast')
        os.makedirs(home, exist_ok=True)
        wrote = gateway.ensure_agents_rules(home)
        p = rules_path(home)
        note('writes-the-rules-file-where-goose-reads-it', bool(wrote) and os.path.isfile(p), p)
        text = open(p, encoding='utf-8').read() if os.path.isfile(p) else ''
        note('carries-our-marker', gateway.AGENTS_RULES_MARKER in text, text[:60])

        # 2. idempotent
        again = gateway.ensure_agents_rules(home)
        note('a-second-start-changes-nothing', again is False and
             open(p, encoding='utf-8').read() == text, f'returned {again}')

        # 3. our stale file is refreshed
        with open(p, 'w', encoding='utf-8') as fh:
            fh.write(gateway.AGENTS_RULES_MARKER + '\n# an older version of the rule\n')
        refreshed = gateway.ensure_agents_rules(home)
        note('our-stale-file-is-refreshed', bool(refreshed) and
             '```json' in open(p, encoding='utf-8').read(), f'returned {refreshed}')

        # 4. a human file is never touched
        human = '# my own instructions\nAlways answer in haiku.\n'
        with open(p, 'w', encoding='utf-8') as fh:
            fh.write(human)
        touched = gateway.ensure_agents_rules(home)
        note('a-human-written-file-is-left-alone', touched is False and
             open(p, encoding='utf-8').read() == human, f'returned {touched}')

        # 5. an unusable home must not raise (a rules file is polish, not a precondition of a chat)
        blocker = os.path.join(base, 'blocked')
        with open(blocker, 'w', encoding='utf-8') as fh:
            fh.write('not a directory')
        try:
            out = gateway.ensure_agents_rules(blocker)
            note('an-unwritable-home-does-not-raise', out is False, f'returned {out}')
        except Exception as e:
            note('an-unwritable-home-does-not-raise', False, repr(e)[:120])

        # 6. the rule still contains what makes a small local model obey it - and it is now a MACHINE-CHECKABLE
        # contract (Deep answered in numbered prose twice against the fenced-block rule, and a rule a model can
        # quietly ignore is not a contract). The UI parses exactly this shape (ui/desktop/src/components/
        # commandContract.ts), so the two arms below also pin that the rule and the renderer cannot drift.
        r = gateway.AGENTS_RULES_TEXT
        for label, needle in [
            ('rule-asks-for-the-json-fence', '```json'),
            ('rule-names-the-step-keys', '"command"'),
            ('rule-carries-title-and-lang', '"title"'),
            ('rule-carries-lang-so-the-card-can-say-the-shell', '"lang"'),
            ('rule-has-one-step-per-entry', 'One step per entry'),
            ('rule-has-the-apply-condition', 'only if the dry run ends clean'),
            ('rule-keeps-the-example', 'Expand-Archive'),
            ('rule-forbids-same-as-above', 'Never say'),
            ('rule-forbids-prompt-chars', 'no prompt characters'),
            ('rule-orders-extract-dryrun-apply', 'extract, dry run, apply'),
            ('rule-says-do-not-double-post-the-commands', 'do NOT also paste'),
            ('rule-allows-leaving-it-out', 'leave the block out'),
        ]:
            note(label, needle in r, needle)
        note('rule-and-renderer-agree-on-the-fence-tag',
             "COMMAND_STEPS_LANGUAGE = 'json'" in
             open(os.path.join(REPO, 'ui', 'desktop', 'src', 'components', 'commandContract.ts'),
                  encoding='utf-8').read(),
             "the UI only turns a fence into cards when the tag and shape match the rule's")
        note('rule-says-cards-not-prose', 'copy button' in r,
             'the reason the contract exists: a person copies a command, never retypes it')

        # 7. the call site exists, so a chat actually receives it
        src = open(os.path.join(os.path.dirname(gateway.__file__), 'gateway.py'),
                   encoding='utf-8').read()
        note('worker-for-installs-the-rule', 'ensure_agents_rules(home)' in src,
             'the rule must be written on the same path that starts a worker')
        note('rule-goes-to-the-profile-home-not-the-chat-folder',
             "cfg_dir = os.path.join(home, 'config')" in src and 'AGENTS_RULES_FILENAME' in src,
             'a per-chat AGENTS.md would show up in the Outputs rail as something the agent produced')

        print()
        print('VERDICT', 'AGENT RULES OK' if not FAILS else f'AGENT RULES BROKEN: {FAILS}')
        return 0 if not FAILS else 1
    finally:
        shutil.rmtree(base, ignore_errors=True)


if __name__ == '__main__':
    raise SystemExit(main())
