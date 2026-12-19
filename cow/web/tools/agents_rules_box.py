"""Box probe: did the harness command rule actually land where goose reads it?

test_agent_rules.py proves the writer offline; this proves the SHIPPED gateway wrote the file on the real
homes, because the rule only does anything if goose can read it at worker start. It also greps the service
journal for the writer's own audit line, so 'the file is there' and 'our process put it there' are separate
facts. A homes tree with no AGENTS.md is a real finding: the rule exists in git and nobody obeys it.

Run: python tools/agents_rules_box.py
"""
import subprocess

BOX = 'opsadmin@10.0.0.93'
HOMES = '/srv/goose-web/homes'


def sh(cmd):
    p = subprocess.run(['ssh', '-o', 'BatchMode=yes', BOX, cmd],
                       capture_output=True, text=True, timeout=90)
    return (p.stdout or '') + (p.stderr or '')


def main():
    print('== AGENTS.md under each home config dir')
    out = sh(f'sudo find {HOMES} -maxdepth 3 -path "*/config/AGENTS.md" -printf "%s %p\\n" 2>/dev/null')
    lines = [x.strip() for x in out.splitlines() if x.strip()]
    for x in lines[:20]:
        print('   ', x)
    if not lines:
        print('    (none - the rule has not been written to any home yet)')
    print(f'  homes with the rule: {len(lines)}')

    print('== does one carry our marker and the example?')
    # No backticks in the remote pattern: bash eats them ('unexpected EOF while looking for matching ``')
    # and the arm would report a failure of the file that is really a failure of my quoting.
    probe = sh(f'f=$(sudo find {HOMES} -maxdepth 3 -path "*/config/AGENTS.md" | head -1); '
               'if [ -n "$f" ]; then sudo grep -c -F "written by cow/web/gateway.py" "$f"; '
               'sudo grep -c -F "only if the dry run ends clean" "$f"; '
               'sudo grep -c -F "powershell" "$f"; sudo grep -c -F "Example:" "$f"; '
               'else echo NOFILE; fi')
    print('   marker/example/language/counts:', ' '.join(probe.split()))

    print('== journal lines for the writer')
    journal = sh('sudo journalctl -u goose-web-gateway --since "-2 hours" --no-pager 2>/dev/null '
                 '| grep -i "agents rules" | tail -6')
    print('   ', journal.strip()[:600] or '(none yet)')

    print('== the rule must NOT be listed as chat output')
    stray = sh(f'sudo find {HOMES} -path "*/chats/*" -name "AGENTS.md" 2>/dev/null | head -5')
    print('   chats carrying AGENTS.md:', stray.strip()[:300] or 'none')

    ok = len(lines) > 0
    print('VERDICT', 'AGENT RULES ON BOX' if ok else 'AGENT RULES NOT ON BOX YET')
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
