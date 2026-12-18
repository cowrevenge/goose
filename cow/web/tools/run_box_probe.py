"""Ship + run a cow/web probe on the GUI box as root, with a log we can poll.

Generic version of run_files_api.py: same shape (scp, strip CR, sudo python3, own the log) but the script
name and its arguments come from argv, so every new box-side probe does not need its own driver.

    python run_box_probe.py probe_titles.py --user staff01
"""
import os
import subprocess
import sys

BOX = 'opsadmin@10.0.0.93'
LOCAL = r'C:\goose-src\cow\web'
CREATE_NO_WINDOW = 0x08000000


def main():
    if len(sys.argv) < 2:
        print('usage: run_box_probe.py <script.py> [args...]')
        return 2
    script = sys.argv[1]
    extra = sys.argv[2:]
    src = os.path.join(LOCAL, script)
    if not os.path.exists(src):
        print('no such probe:', src)
        return 2
    os.makedirs('logs', exist_ok=True)
    log = os.path.join('logs', f'box_{script.replace(".py", "")}.log')
    # quote each extra arg for the remote bash; keep it boring, these are --flag value pairs
    quoted = ' '.join(f"'{x}'" for x in extra)
    with open(log, 'w', encoding='utf-8', errors='replace') as fh:
        subprocess.run(['scp', '-o', 'BatchMode=yes', '-q', src, f'{BOX}:goose-webui/cow/web/{script}'],
                       stdout=fh, stderr=subprocess.STDOUT, timeout=120, check=False)
        fh.flush()
        p = subprocess.run(
            ['ssh', '-o', 'BatchMode=yes', BOX,
             f"sed -i 's/\\r$//' ~/goose-webui/cow/web/{script}; "
             f'sudo python3 ~/goose-webui/cow/web/{script} {quoted}'],
            stdout=fh, stderr=subprocess.STDOUT, timeout=600, creationflags=CREATE_NO_WINDOW)
        fh.write(f'\n--- exit={p.returncode} ---\n')
    print(open(log, encoding='utf-8', errors='replace').read()[-6000:])
    return 0


if __name__ == '__main__':
    sys.exit(main())
