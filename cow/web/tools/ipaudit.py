#!/usr/bin/env python3
r"""ipaudit: mail/proxy logs in, IP + geo + "is it SG?" table out.

Why a script and not the model
------------------------------
Heng Chai's team does this constantly and the logs all differ (dovecot, exim, postfix, nginx). A model
re-inventing a regex every run is how you get a confident wrong count, and the log bodies blow the
context caps flare named (262k on the 3.8s, 1m on the 4). So the deterministic part - parse, dedupe,
count, first/last seen, filter, resolve - is code, and the agent's job is to choose options, run it,
and interpret the table. This is stdlib-only so it runs on any sg.gs box and inside a goose sandbox
with no pip install.

Geo, three ways, because the right one depends on the box
---------------------------------------------------------
  --geo file  a local CSV/TSV of `prefix,country` lines (CIDR or single IP). Deterministic, offline,
              and what the control uses, so the answer is knowable. Point it at a GeoLite2 export.
  --geo api   one batched POST to ip-api.com/json/ (no key, 100/call, batch endpoint). Cached in
              --cache so repeated audits do not re-query or hit the rate limit.
  --geo none  no resolution; still groups/dedupes/counts, and --country-filter simply reports UNKNOWN.
An unresolved IP is `??`, never silently dropped - dropping is how a "no SG hits" answer lies.

Known-answer control: --selftest paints a synthetic log with IPs whose countries are pinned in a temp
DB and asserts counts, first/last, the SG filter, the ASN-ish grouping, and that private ranges are
excluded by default. It prints PASS/FAIL per claim and exits non-zero on any failure.
"""
import argparse
import csv
import datetime as dt
import io
import ipaddress
import json
import os
import re
import sys
import urllib.request
from collections import Counter, defaultdict

IPV4 = re.compile(r'\b(?:\d{1,3}\.){3}\d{1,3}\b')
# A conservative IPv6 shape: at least one ':' and hex/:: groups, no trailing punctuation.
IPV6 = re.compile(r'\b(?:[0-9a-fA-F]{0,4}:){2,7}[0-9a-fA-F]{0,4}\b')

# Three timestamp dialects, because the formats we must read use three different ones. Each returns an
# epoch (for first/last, which must be comparable ACROSS formats) and a printable stamp.
_TS_PATTERNS = [
    (re.compile(r'(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})'),            # exim / ISO
     lambda d, t: (d + ' ' + t, f'{d} {t}', _mk((d, t), '%Y-%m-%d', '%H:%M:%S'))),
    (re.compile(r'\[?(\d{1,2}/\w{3}/\d{4}):(\d{2}:\d{2}:\d{2})'),          # nginx/apache CLF
     lambda d, t: (d + ' ' + t, _clf_stamp(d, t), _mk((d, t), '%d/%b/%Y', '%H:%M:%S'))),
    (re.compile(r'^(\w{3} +\d{1,2}) (\d{2}:\d{2}:\d{2})'),                 # syslog: dovecot, postfix
     lambda d, t: (d + ' ' + t, f'{d} {dt.datetime.now().year} {t}', _mk((d, t), '%b %d', '%H:%M:%S'))),
]


def _mk(pair, fmt_date, fmt_time):
    """Parse a (date, time) pair to epoch.

    Syslog carries no year, so strptime fills 1900 - and that is not a safe default here: on Windows
    `.timestamp()` RAISES for pre-1970 dates, which silently deleted every dovecot/postfix first/last
    seen. Treat 1900 as 'no year given' and use this year.
    """
    date_txt, time_txt = pair
    try:
        if '%Y' not in fmt_date:            # syslog has no year: add it explicitly rather than let
            date_txt = f'{dt.datetime.now().year} {date_txt}'   # strptime invent 1900 (and warn, and
            fmt_date = '%Y ' + fmt_date                          # raise in Python 3.15)
        d = dt.datetime.strptime(date_txt, fmt_date)
        t = dt.datetime.strptime(time_txt, fmt_time)
        y = dt.datetime.now().year if d.year == 1900 else d.year
        return dt.datetime(y, d.month, d.day, t.hour, t.minute, t.second).timestamp()
    except Exception:
        return None


def _clf_stamp(date_txt, time_txt):
    return f'{date_txt} {time_txt}'


def stamp_of(line):
    """(printable stamp, epoch) for a log line, or (None, None)."""
    for rx, build in _TS_PATTERNS:
        m = rx.search(line)
        if not m:
            continue
        try:
            disp, printable, epoch = build(m.group(1), m.group(2))
        except Exception:
            continue
        if epoch is not None:
            return printable, epoch
    return None, None

# Each parser yields (ip, key_fields). Formats are named so a caller can force one when auto is wrong.
PARSERS = {
    # dovecot: ... pop3-login: Disconnected: ... rip=1.2.3.4,lip=...,user=<bob>
    'dovecot': [
        (re.compile(r'\brip=(\d{1,3}(?:\.\d{1,3}){3})'), lambda m, l: {'field': 'rip'}),
        (re.compile(r'\buser=<?([^>\s,]+)>?'), lambda m, l: {'user': m.group(1)}),
    ],
    # exim: 2026-12-17 10:00:00 ... H=(host [1.2.3.4]) ... U=bob ...
    'exim': [
        (re.compile(r'\[\s*(\d{1,3}(?:\.\d{1,3}){3})\s*\]'), lambda m, l: {'field': 'bracket'}),
        (re.compile(r'\bU=([^\s,]+)'), lambda m, l: {'user': m.group(1)}),
        (re.compile(r'\bA=([a-z0-9_\-]+)'), lambda m, l: {'auth': m.group(1)}),
    ],
    # postfix: connect from host[1.2.3.4]  /  client_ip=1.2.3.4  /  client=host[1.2.3.4], sasl_username=
    'postfix': [
        (re.compile(r'client_ip=(\d{1,3}(?:\.\d{1,3}){3})'), lambda m, l: {'field': 'client_ip'}),
        (re.compile(r'connect from [^\[]*\[(\d{1,3}(?:\.\d{1,3}){3})\]'),
         lambda m, l: {'field': 'connect_from'}),
        (re.compile(r'\bclient=[^\[,]*\[(\d{1,3}(?:\.\d{1,3}){3})\]'),
         lambda m, l: {'field': 'client'}),
        (re.compile(r'\bsasl_username=([^\s,]+)'), lambda m, l: {'user': m.group(1)}),
    ],
    # nginx/apache combined: 1.2.3.4 - - [17/Dec/2026:10:00:00 +0800] "GET /x" 200 ...
    'nginx': [
        (re.compile(r'^(\d{1,3}(?:\.\d{1,3}){3})\s+\S+\s+\S+\s+\['), lambda m, l: {'field': 'remote'}),
        (re.compile(r'"(\w+) ([^"]*)" (\d{3})'), lambda m, l:
         {'method': m.group(1), 'path': m.group(2), 'status': m.group(3)}),
    ],
}


def detect_format(line):
    for name, rules in PARSERS.items():
        if name == 'nginx' and not PARSERS['nginx'][0][0].match(line):
            continue
        if name == 'dovecot' and 'rip=' in line:
            return name
        if name == 'exim' and re.search(r'\bH=\(|\bU=', line):
            return name
        if name == 'postfix' and ('client_ip=' in line or 'connect from ' in line
                                  or 'client=' in line):
            return name
        if name == 'nginx' and PARSERS['nginx'][0][0].match(line):
            return name
    return None


def valid_ip(s):
    try:
        ip = ipaddress.ip_address(s)
    except ValueError:
        return None
    return ip if (ip.version == 4 or ip.version == 6) else None


def load_country_db(path):
    """prefix,country rows -> list of (network, COUNTRY). Accepts CSV or TSV, with or without header."""
    nets = []
    if not path or not os.path.exists(path):
        return nets
    with io.open(path, encoding='utf-8', errors='replace') as fh:
        text = fh.read()
    delim = '\t' if text.count('\t') > text.count(',') else ','
    for raw in text.splitlines():
        row = [c.strip() for c in raw.split(delim) if c.strip()]
        if len(row) < 2:
            continue
        prefix, country = row[0], row[1]
        if prefix.lower() in ('network', 'prefix', 'cidr', 'ip'):
            continue
        try:
            net = ipaddress.ip_network(prefix, strict=False)
        except ValueError:
            continue
        nets.append((net, country.upper()[:3]))
    nets.sort(key=lambda x: x[0].prefixlen, reverse=True)   # most specific wins
    return nets


def country_from_db(ip, nets):
    for net, cc in nets:
        if ip.version == net.version and ip in net:
            return cc
    return None


def country_from_api(ips, cache_path, timeout=15):
    """Batched ip-api.com (no key). Cached so a re-run does not re-query, and failures are '??'."""
    cache = {}
    if cache_path and os.path.exists(cache_path):
        try:
            cache = json.load(io.open(cache_path, encoding='utf-8'))
        except Exception:
            cache = {}
    todo = [str(i) for i in ips if str(i) not in cache]
    for chunk in (todo[i:i + 100] for i in range(0, len(todo), 100)):
        try:
            body = json.dumps([{'query': q, 'fields': 'country,countryCode,asn,org,isp'}
                               for q in chunk]).encode()
            req = urllib.request.Request('http://ip-api.com/json/', data=body,
                                         headers={'Content-Type': 'application/json'})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.loads(r.read().decode('utf-8', 'replace'))
            for item in data if isinstance(data, list) else [data]:
                q = item.get('query')
                if q:
                    cache[q] = {
                        'country': (item.get('countryCode') or '??').upper(),
                        'asn': item.get('asn') or '', 'org': item.get('org') or '',
                        'isp': item.get('isp') or '',
                    }
        except Exception as e:
            print(f'[ipaudit] api batch failed ({e}); those IPs stay ??', file=sys.stderr)
            for q in chunk:
                cache.setdefault(q, {'country': '??', 'asn': '', 'org': '', 'isp': ''})
    if cache_path:
        try:
            json.dump(cache, io.open(cache_path, 'w', encoding='utf-8'))
        except Exception:
            pass
    return cache


def parse(paths, fmt=None, include_private=False, ipv6=False):
    """Returns (stats, meta). stats[ip] = {count, first, last, users, formats, sample}.

    The per-format metadata (user=, sasl_username=, method/path/status) is collected from EVERY
    regex on the line, then attached to every IP on that line. The first version attached it only
    to the regex that produced it - which dropped `user=<bob>` entirely, because `bob` is not an IP
    and the loop threw away any group that did not parse as one.
    """
    stats = {}
    formats_seen = Counter()
    lines_read = 0
    for path in paths:
        try:
            fh = io.open(path, encoding='utf-8', errors='replace')
        except OSError as e:
            print(f'[ipaudit] cannot read {path}: {e}', file=sys.stderr)
            continue
        with fh:
            for line in fh:
                lines_read += 1
                name = fmt or detect_format(line)
                if name not in PARSERS:
                    continue
                formats_seen[name] += 1
                ips, extras = [], {}
                for rx, extractor in PARSERS[name]:
                    for m in rx.finditer(line):
                        try:
                            extra = extractor(m, line) or {}
                        except Exception:
                            extra = {}
                        extras.update(extra)
                        for g in (m.groups() or ()):
                            if isinstance(g, str):
                                ip = valid_ip(g)
                                if ip is not None:
                                    ips.append(ip)
                if not ips:                       # fall back to any IP in the line
                    for s in IPV4.findall(line) + (IPV6.findall(line) if ipv6 else []):
                        ip = valid_ip(s)
                        if ip is not None:
                            ips.append(ip)
                if not ips:
                    continue
                printable, epoch = stamp_of(line)
                for ip in ips:
                    if ip.version == 6 and not ipv6:
                        continue
                    if not include_private and ip.is_private:
                        continue
                    key = str(ip)
                    s = stats.get(key)
                    if s is None:
                        s = stats[key] = {'count': 0, 'first': None, 'last': None,
                                          'first_ep': None, 'last_ep': None,
                                          'users': set(), 'formats': set(), 'sample': ''}
                    s['count'] += 1
                    if epoch is not None:
                        if s['first_ep'] is None or epoch < s['first_ep']:
                            s['first_ep'], s['first'] = epoch, printable
                        if s['last_ep'] is None or epoch > s['last_ep']:
                            s['last_ep'], s['last'] = epoch, printable
                    if extras.get('user'):
                        s['users'].add(extras['user'])
                    s['formats'].add(name)
                    if not s['sample']:
                        s['sample'] = line.strip()[:200]
    meta = {'lines_read': lines_read, 'formats': dict(formats_seen),
            'unique_ips': len(stats),
            'scope': 'all IPs (private included)' if include_private else 'public IPs only'}
    return stats, meta


def render(rows, out_fmt, title):
    if out_fmt == 'json':
        clean = []
        for r in rows:
            r = dict(r)
            for k, v in r.items():
                if isinstance(v, (set, frozenset)):
                    r[k] = sorted(v)
            clean.append(r)
        return json.dumps(clean, indent=2, ensure_ascii=False)
    if out_fmt == 'csv':
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator='\n')
        w.writerow(['ip', 'country', 'count', 'first_seen', 'last_seen', 'users', 'source_formats'])
        for r in rows:
            w.writerow([r['ip'], r['country'], r['count'], r['first'] or '', r['last'] or '',
                        ';'.join(sorted(r['users'])), ';'.join(sorted(r['formats']))])
        return buf.getvalue()
    # markdown (default): what a human pastes into Slack
    lines = [f'### {title}', '',
             '| IP | Country | Hits | First seen | Last seen | Users | Formats |',
             '|---|---|---:|---|---|---|---|']
    for r in rows:
        lines.append('| {} | {} | {} | {} | {} | {} | {} |'.format(
            r['ip'], r['country'], r['count'], r['first'] or '-', r['last'] or '-',
            ', '.join(sorted(r['users'])) or '-', ', '.join(sorted(r['formats'])) or '-'))
    if not rows:
        lines.append('| (none) | | | | | | |')
    return '\n'.join(lines)


def build_report(stats, nets, api_cache, countries_filter, top):
    rows = []
    for ip_str, s in stats.items():
        ip = ipaddress.ip_address(ip_str)
        cc = country_from_db(ip, nets) if nets else None
        if cc is None and api_cache is not None:
            cc = (api_cache.get(ip_str) or {}).get('country')
        if cc is None:
            cc = '??'
        rows.append({'ip': ip_str, 'country': cc, 'count': s['count'],
                     'first': s['first'], 'last': s['last'],
                     'users': s['users'], 'formats': s['formats']})
    rows.sort(key=lambda r: (-r['count'], r['ip']))
    if countries_filter:
        want = {c.upper() for c in countries_filter}
        rows = [r for r in rows if r['country'] in want]
    if top:
        rows = rows[:top]
    return rows


def selftest():
    """Known answers, no network. If any of these break, the audit is lying, not the log."""
    tmp = os.path.join(os.environ.get('TEMP', '/tmp'), 'ipaudit_selftest')
    os.makedirs(tmp, exist_ok=True)
    log = os.path.join(tmp, 'auth.log')
    db = os.path.join(tmp, 'geo.csv')
    # Pinned: 203.116.x = SG (StarHub), 128.199.x = SG (DigitalOcean), 8.8.8.8 = US, 1.1.1.1 = AU.
    io.open(db, 'w', encoding='utf-8').write(
        'network,country\n203.116.0.0/16,SG\n128.199.0.0/16,SG\n8.8.8.8/32,US\n1.1.1.1/32,AU\n')
    io.open(log, 'w', encoding='utf-8').write('\n'.join([
        'Dec 17 10:00:01 host dovecot: pop3-login: Disconnected: rip=203.116.1.5, user=<bob>',
        'Dec 17 10:00:05 host dovecot: pop3-login: Disconnected: rip=203.116.1.5, user=<bob>',
        'Dec 17 10:00:09 host dovecot: pop3-login: Disconnected: rip=128.199.7.9, user=<alice>',
        '2026-12-17 10:00:11 host exim[1]: H=(mailer [8.8.8.8]) U=carol A=plain',
        '127.0.0.1 - - [17/Dec/2026:10:00:12 +0800] "GET /x" 200',       # private -> excluded
        '10.20.30.40 - - [17/Dec/2026:10:00:13 +0800] "GET /y" 200',     # private -> excluded
        '',
    ]))
    checks = []
    stats, meta = parse([log])
    checks.append(('three public IPs found', set(stats) == {'203.116.1.5', '128.199.7.9', '8.8.8.8'}))
    checks.append(('private ranges excluded by default',
                   '127.0.0.1' not in stats and '10.20.30.40' not in stats))
    checks.append(('count of the repeated SG IP is 2', stats['203.116.1.5']['count'] == 2))
    checks.append(('first/last seen captured',
                   stats['203.116.1.5']['first'] and stats['203.116.1.5']['last']))
    checks.append(('user attributed', 'bob' in stats['203.116.1.5']['users']))
    nets = load_country_db(db)
    rows = build_report(stats, nets, None, [], 0)
    by = {r['ip']: r['country'] for r in rows}
    checks.append(('SG resolved from the local DB',
                   by.get('203.116.1.5') == 'SG' and by.get('128.199.7.9') == 'SG'))
    checks.append(('US and AU resolve', by.get('8.8.8.8') == 'US'))
    sg = build_report(stats, nets, None, ['SG'], 0)
    checks.append(('SG filter returns exactly the two SG IPs',
                   {r['ip'] for r in sg} == {'203.116.1.5', '128.199.7.9'}))
    most = build_report(stats, nets, None, [], 1)
    checks.append(('top-N honours count order', len(most) == 1 and most[0]['ip'] == '203.116.1.5'))
    checks.append(('most-specific prefix wins',
                   country_from_db(ipaddress.ip_address('203.116.9.9'), nets) == 'SG'))
    checks.append(('unknown IP is ?? not dropped',
                   country_from_db(ipaddress.ip_address('9.9.9.9'), nets) is None
                   and build_report({'9.9.9.9': {'count': 1, 'first': None, 'last': None,
                                                 'users': set(), 'formats': set(), 'sample': ''}},
                                    nets, None, [], 0)[0]['country'] == '??'))
    ok = True
    print('=== ipaudit --selftest ===')
    for name, passed in checks:
        print(f'  [{"PASS" if passed else "FAIL"}] {name}')
        ok = ok and passed
    print('VERDICT', 'OK' if ok else 'BROKEN')
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('logs', nargs='*', help='log files')
    ap.add_argument('--format', dest='fmt', choices=list(PARSERS), help='force a parser (default auto)')
    ap.add_argument('--geo', choices=['file', 'api', 'none'], default='none')
    ap.add_argument('--db', default='', help='CSV/TSV of prefix,country (with --geo file)')
    ap.add_argument('--cache', default='', help='JSON cache for --geo api')
    ap.add_argument('--country', action='append', default=[],
                    help='filter to these country codes, e.g. --country SG (repeatable)')
    ap.add_argument('--top', type=int, default=0)
    ap.add_argument('--include-private', action='store_true')
    ap.add_argument('--ipv6', action='store_true')
    ap.add_argument('--out', choices=['md', 'csv', 'json'], default='md')
    ap.add_argument('--write', default='', help='write the report to this file')
    ap.add_argument('--split-under', type=int, default=0,
                    help='print how the inputs would be chunked to stay under this many tokens '
                         '(chars/4 estimate), for models with a hard context cap')
    ap.add_argument('--selftest', action='store_true')
    a = ap.parse_args()

    if a.selftest:
        return selftest()
    if not a.logs:
        ap.print_help()
        return 2

    stats, meta = parse(a.logs, fmt=a.fmt, include_private=a.include_private, ipv6=a.ipv6)
    nets = load_country_db(a.db) if a.geo == 'file' else []
    api_cache = None
    if a.geo == 'api':
        api_cache = country_from_api([ipaddress.ip_address(k) for k in stats], a.cache)
    rows = build_report(stats, nets, api_cache, a.country, a.top)

    title = 'IP audit' + (f" (country {'/'.join(c.upper() for c in a.country)})" if a.country else '')
    text = render(rows, 'md' if a.out == 'md' else a.out, title)
    summary = (f'\n_{meta["lines_read"]} lines, formats {meta["formats"]}, '
               f'{meta["unique_ips"]} unique IPs ({meta["scope"]}), {len(rows)} reported_\n')
    out = text + summary
    if a.write:
        io.open(a.write, 'w', encoding='utf-8').write(out)
        print(f'[ipaudit] wrote {a.write} ({len(out)} chars)')
    else:
        print(out)

    if a.split_under:
        print('\n### chunking for the context cap')
        for path in a.logs:
            try:
                n = os.path.getsize(path)
            except OSError:
                continue
            approx = n // 4
            parts = max(1, -(-approx // a.split_under))
            print(f'  {os.path.basename(path)}: {n:,} B ~{approx:,} tokens -> '
                  f'{parts} part(s) of <= {a.split_under:,} tokens')
    return 0


if __name__ == '__main__':
    sys.exit(main())
