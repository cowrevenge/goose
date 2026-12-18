"""Ship cow/web from a commit of this repo to the GUI box over ssh, then run a remote script.

Why a file: standing rule - no inline $vars through PowerShell, and git-archive output must not be
re-encoded by a PowerShell pipe (binary corruption), so the tar lands in a temp file first.

  python ship_box.py --sha c80b28400            # ship only
  python ship_box.py --sha c80b28400 --run 'bash ~/goose-webui/cow/web/deploy/preflight.sh'
"""
import argparse
import subprocess
import sys
import tempfile
import os

BOX = "opsadmin@10.0.0.93"
REPO = r"C:\goose-src"
DEST = "goose-webui"


def run(cmd, timeout=240):
    print("+ " + " ".join(cmd[:6]), flush=True)
    p = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout)
    if p.stdout:
        print(p.stdout.rstrip()[-6000:], flush=True)
    if p.returncode != 0 and p.stderr:
        print("STDERR:", p.stderr.rstrip()[-2000:], flush=True)
    return p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sha", default="goose-webui")
    ap.add_argument("--run", default="")
    ap.add_argument("--noship", action='store_true',
                    help='run the remote command against what is already there, without re-extracting')
    a = ap.parse_args()

    if a.noship:
        # Why this flag exists: every ship_box run does `rm -rf ~/goose-webui` first, and the Goose
        # Desktop browser build is NOT in git (ship_dist.py carries it). So a ship+dist sequence followed
        # by `ship_box --run install` deleted the dist seconds before install.sh looked for it, and the
        # box quietly kept serving the previous UI - which then 'proved' the Settings page was unchanged.
        run(["ssh", "-o", "BatchMode=yes", BOX, a.run], timeout=600)
        return

    tmp = os.path.join(tempfile.gettempdir(), "cowweb.tar")
    with open(tmp, "wb") as fh:
        p = subprocess.run(["git", "-C", REPO, "archive", "--format=tar", a.sha, "cow/web"],
                           stdout=fh, stderr=subprocess.PIPE)
    if p.returncode != 0:
        print("git archive failed:", p.stderr.decode(errors="replace")[:500])
        sys.exit(2)
    print("tar bytes:", os.path.getsize(tmp), "from", a.sha, flush=True)

    run(["ssh", "-o", "BatchMode=yes", BOX, f"rm -rf ~/{DEST}; mkdir -p ~/{DEST}"])
    r = run(["scp", "-o", "BatchMode=yes", "-q", tmp, f"{BOX}:{DEST}/cowweb.tar"])
    if r.returncode != 0:
        sys.exit(3)
    run(["ssh", "-o", "BatchMode=yes", BOX,
         f"cd ~/{DEST} && tar -xf cowweb.tar && rm cowweb.tar && "
         # git on Windows stores CRLF, and a bash script with \r fails with 'set: pipefail: invalid
         # option name' / $'\r': command not found on the box. Normalise after extracting.
         r"""find . -type f \( -name '*.sh' -o -name '*.py' -o -name '*.conf' -o -name '*.service' """
         r"""-o -name '*.yaml' -o -name '*.js' -o -name '*.html' \) -exec sed -i 's/\r$//' {} + && """
         "find cow/web -maxdepth 2 -type f | sort"])
    if a.run:
        r = run(["ssh", "-o", "BatchMode=yes", BOX, a.run], timeout=300)
        sys.exit(r.returncode)


if __name__ == "__main__":
    main()
