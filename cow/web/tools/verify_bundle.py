"""Verify the SHIPPED bundle contains the product fixes, by content, across every chunk.

The lesson that keeps being re-earned: a deploy's own 'OK' is cheerleading. Check the artifact. And check
ALL of assets/*.js - the Chat-files/Team-panel strings live in App-*.js while the ACP adapter (the double
post fix) is bundled into index-web-*.js, so greping only App-*.js reported the fix as missing when it
was on the box the whole time.

    python verify_bundle.py
"""
import subprocess
import sys

BOX = 'opsadmin@10.0.0.93'
DIR = '/opt/goose-web/ui/desktop-dist/assets'
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

# what must be in the served JavaScript, and why
CHECKS = [
    ('localUserEcho', 'the adapter remembers its own user echo (double-post fix)'),
    ('goose.loop.lastGoal', 'the loop card reads a per-chat key'),
    ('this view is logged', 'the Team drawer banner promise'),
    ('web-admin-transcript-banner', 'the Team drawer is in the bundle'),
    ('web-files-panel', 'the per-chat Chat-files drawer'),
    ('__gooseWebSend', 'the documented web submit seam'),
    # this chat's work, verified by CONTENT of the served JS (not by 'the ship script said OK')
    ('web-outputs-rail', 'the docked Outputs rail with its Produced/Attached halves'),
    ('web-turn-outputs', 'the per-run file card that lives in the transcript'),
    ('markdown-copy-code', 'the copy button on a fenced command block'),
    ('build-version-info', 'the build stamp line: version + commit + build time'),
    ('cowweb:chat-changed', 'the chat-change signal that re-reads per-chat surfaces (model chip, '
                            'context counter, thinking chip)'),
    # the per-chat asks are template literals in the source, so the literal '/api/profiles?session=' never
    # appears in the bundle; what must appear is the ask shape (measured after building: rolldown keeps
    # `/api/profiles${e?`?session=${encodeURIComponent(e)}`:``}`)
    ('?session=${encodeURIComponent', 'acp-info and /api/profiles are both asked PER CHAT'),
    ('did not answer', 'the sentence that replaced [object Event] on a failed request'),
]


def main():
    ok = True
    for needle, why in CHECKS:
        cmd = (f"grep -l -F '{needle}' {DIR}/*.js 2>/dev/null | wc -l;"
               f" grep -o -F '{needle}' {DIR}/*.js 2>/dev/null | wc -l")
        p = subprocess.run(['ssh', '-o', 'BatchMode=yes', BOX, cmd], capture_output=True,
                           text=True, timeout=150)
        nums = [x for x in (p.stdout or '').split() if x.isdigit()]
        files = int(nums[0]) if nums else 0
        hits = int(nums[1]) if len(nums) > 1 else 0
        good = files > 0 and hits > 0
        ok = ok and good
        print(f"  {'OK  ' if good else 'MISS'} {needle:28s} files={files} hits={hits}  # {why}")
    print('VERDICT BUNDLE CONTENT ' + ('OK' if ok else 'BROKEN'))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
