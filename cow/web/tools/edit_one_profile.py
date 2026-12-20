"""Box-side edit helper for acp_confirm_box.py: change ONE field of ONE profile, minimally.

Why this exists instead of `sed -i`: the file is his live model catalogue and two profiles share the
value 262144, so a pattern edit could move the wrong line. This walks the document by line, finds the
block that begins `- name: <profile>`, and replaces exactly one line inside it. It asserts the count
before writing and REFUSES (exit 3, file untouched) on anything surprising - a broken control must not
cost him his catalogue.

  sudo python3 edit_one_profile.py <path> <profile> <field> <value> [backup_path]

Prints EDITED / NOCHANGE / REFUSED:<reason>. With backup_path the original bytes are copied there first
so the caller can restore and prove the file is byte-identical afterwards.
"""
import re
import shutil
import sys


def main():
    if len(sys.argv) < 5:
        print('REFUSED:usage edit_one_profile.py <path> <profile> <field> <value> [backup]')
        return 2
    path, profile, field, value = sys.argv[1:5]
    backup = sys.argv[5] if len(sys.argv) > 5 else ''
    lines = open(path, encoding='utf-8').read().split('\n')
    start = None
    for i, ln in enumerate(lines):
        if ln.strip() in (f'- name: {profile}', f'- name: "{profile}"', f'- name: {profile} '):
            start = i
            break
    if start is None:
        print(f'REFUSED:no block for profile {profile}')
        return 3
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if re.match(r'^-\s+\S', lines[j]) or re.match(r'^\S', lines[j]):
            end = j
            break
    pat = re.compile(rf'^(\s*){re.escape(field)}:\s*(.+?)\s*$')
    hits = [k for k in range(start, end) if pat.match(lines[k])]
    if len(hits) != 1:
        print(f'REFUSED:field {field} appears {len(hits)} times in the {profile} block')
        return 3
    k = hits[0]
    m = pat.match(lines[k])
    old = m.group(2)
    if old == value:
        print(f'NOCHANGE {profile}.{field} already {value}')
        return 0
    if backup:
        shutil.copyfile(path, backup)
    new = f'{m.group(1)}{field}: {value}'
    out = list(lines)
    out[k] = new
    open(path, 'w', encoding='utf-8').write('\n'.join(out))
    print(f'EDITED {profile}.{field}: {old} -> {value}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
