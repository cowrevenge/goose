#!/usr/bin/env bash
# bootstrap-box.sh - prepare a fresh Ubuntu 24.04 box to run goose-web.
#
# Why this exists separately from install.sh: the only third-party import in backend.py is PyYAML, and
# Ubuntu's system python has no pip out of the box. Doing this by hand produced two different failures
# on the real box ('ensurepip is not available' and 'User site-packages are not visible in this
# virtualenv'), so it is a script with a stated preference order, not a guess.
#
# Preference order (each step prints what it did and whether it worked):
#   1. apt-get install python3-yaml            - system package, no venv, simplest to audit
#   2. python3 -m venv + pip install pyyaml    - if apt has no network/mirror
#   3. tell the operator exactly what to run   - never pretend success
#
# Read-mostly: the only things it changes are package installs and (optionally) a venv under $HOME.
# It does not touch network config and does not start the service.
set -uo pipefail

VENV=${VENV:-"$HOME/webui-venv"}
say() { printf '\n== %s\n' "$*"; }

say 'what the service needs to import'
python3 -c 'import yaml; print("yaml OK", yaml.__version__)' 2>/dev/null \
  && { echo "  (no action needed: system python already has PyYAML)"; exit 0; }
echo '  yaml: missing from the system python'

say 'internet available for package installs?'
code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 8 http://archive.ubuntu.com/ubuntu/ 2>/dev/null)
echo "  archive.ubuntu.com -> HTTP ${code:-none}"

say 'attempt 1: apt-get install python3-yaml'
if [ "$(id -u)" = "0" ]; then SUDO=''; else SUDO='sudo'; fi
if $SUDO apt-get install -y python3-yaml >/tmp/goose-web-apt.log 2>&1; then
  if python3 -c 'import yaml' 2>/dev/null; then
    echo "  PASS: system python now imports yaml (log /tmp/goose-web-apt.log)"
    exit 0
  fi
fi
echo '  apt did not give us an importable yaml (see /tmp/goose-web-apt.log)'

say 'attempt 2: a venv with pip'
if python3 -m venv "$VENV" >/tmp/goose-web-venv.log 2>&1; then
  "$VENV/bin/pip" install --quiet pyyaml >>/tmp/goose-web-venv.log 2>&1
  if PYTHONPATH= "$VENV/bin/python" -c 'import yaml' 2>/dev/null; then
    SP=$(ls -d "$VENV"/lib/python3.*/site-packages | head -1)
    echo "  PASS: venv at $VENV"
    echo "  wire it with:  GOOSE_WEB_VENV=$VENV sudo -E bash cow/web/deploy/install.sh"
    echo "  (install.sh writes PYTHONPATH=$SP into /etc/default/goose-web)"
    exit 0
  fi
fi
echo '  FAILED both routes. On this box, as root, run:'
echo '    apt-get install -y python3-venv python3-pip && python3 -m venv '"$VENV"' && '"$VENV"'/bin/pip install pyyaml'
echo '  then re-run install.sh with GOOSE_WEB_VENV='"$VENV"
exit 1
