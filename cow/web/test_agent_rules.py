"""Offline control for the harness rule goose sends with every request (cow/web/gateway.py).

Shane, 19 Dec: the commands the agent tells a person to run must arrive as fenced code blocks, one command
per block, under numbered steps - and he labelled it an ALL requirement. The UI half already exists
(MarkdownContent draws the box and the copy button); this is the harness half, and it lives in gateway.py
because goose reads a hints file from its own config dir
(crates/goose/src/hints/load_hints.rs global_hint_paths -> Paths::in_config_dir('AGENTS.md'), and
Paths::config_dir() honours GOOSE_PATH_ROOT - the home we set per user+profile).

Arms, and the NO each one can say:
  - writes the rules file the first time, at <home>/config/AGENTS.md (a rule nobody can see is inert);
  - a second start changes NOTHING (an idempotent writer, or every worker start rewrites a file goose may
    be reading);
  - OUR file with STALE text is refreshed (the rule has to be able to change without deleting homes);
  - a file a HUMAN wrote is left completely alone (we do not own their instructions);
  - a home that cannot take the file does not stop a chat from starting (polish must not become a failure);
  - the rule text still carries the parts that make small local models obey it: the language tag, one
    command per block, 'only if the dry run ends clean', and the EXAMPLE;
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
             'fenced code block' in open(p, encoding='utf-8').read(), f'returned {refreshed}')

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

        # 6. the rule still contains what makes a small local model obey it
        r = gateway.AGENTS_RULES_TEXT
        for label, needle in [
            ('rule-has-language-tag', '```powershell'),
            ('rule-has-one-command-per-block', 'One step per block'),
            ('rule-has-the-apply-condition', 'only if the dry run ends clean'),
            ('rule-keeps-the-example', 'Example:'),
            ('rule-forbids-same-as-above', 'Never say'),
            ('rule-forbids-prompt-chars', 'no prompt characters'),
        ]:
            note(label, needle in r, needle)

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
