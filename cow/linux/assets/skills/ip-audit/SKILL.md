---
name: ip-audit
description: Turn mail/proxy logs (dovecot, exim, postfix, nginx) into a deduped IP table with country/geo and an "is it SG?" filter. Use whenever someone asks which IPs contacted/authed/failed, whether traffic is from Singapore, or wants a per-IP summary from log files.
---

# IP audit from logs

The parsing is **already written** - `cow/web/tools/ipaudit.py` (stdlib only, no pip). Do not hand-roll
regexes over a log: the formats differ per daemon and a confident wrong count is worse than no answer.
Run the tool, then interpret its table.

## Run it

```bash
# auto-detect formats in one or more files, resolve geo from a local DB, ask for SG only
python3 cow/web/tools/ipaudit.py /var/log/mail.log /var/log/exim_mainlog \
    --geo file --db ~/geo/geo.csv --country SG --out md

# no local DB on this box: batched public lookup, cached so re-runs are free
python3 cow/web/tools/ipaudit.py auth.log --geo api --cache ~/.cache/ipaudit.json --top 50

# hand the team a spreadsheet
python3 cow/web/tools/ipaudit.py mail.log --geo file --db ~/geo/geo.csv --out csv --write sg.csv
```

Useful flags
- `--format dovecot|exim|postfix|nginx` - force a parser when auto-detect is wrong (mixed files are fine
  without it; it detects per line).
- `--country SG` (repeatable) - the filter is on resolved country; unresolved is `??` and **kept**, so an
  empty SG list means no SG hits, not "the DB missed them".
- `--include-private` - only when someone wants internal traffic too (default: private excluded).
- `--ipv6` - include IPv6 (default: IPv4 only; say so in the answer if you left it off).
- `--top N` - most-hit first. `--split-under 262000` prints how many chunks a big file needs for a
  model's context cap.
- `--selftest` - the known-answer control; run it before trusting output on a new box (it also proves
  syslog timestamps parse, which broke on Windows once).

## Geo data

`--geo file` wants `prefix,country` rows (CIDR or single IP, CSV or TSV, optional header):

```
203.116.0.0/16,SG
128.199.0.0/16,SG
8.8.8.8/32,US
```

The right source is a MaxMind GeoLite2-City export turned into that CSV (needs a free MaxMind license
key), or any IP->country blocklist file you already have. Most-specific prefix wins, so a `/32` override
beats a `/16`.

## Answering

Report: unique IP count, the top talkers, the SG (or requested-country) list with hit counts and
first/last seen, plus any users seen behind an IP (it distinguishes one attacker from a shared NAT).
State which geo mode you used and how many IPs came back `??`. If asked for a file, use
`--write` and give the path.
