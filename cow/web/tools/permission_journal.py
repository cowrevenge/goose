"""Did the worker ever ASK for a permission? Ask the gateway, not the DOM.

The permission arm came back card=False, and there are three different causes with three different owners:
the model never called the tool (prompt problem), the worker auto-allowed in 'auto' mode (GOOSE_MODE / the
provider), or the worker asked and the web client swallowed the request (a real client bug). The gateway's
own RPC journal answers which, because every forwarded method is a row with its name.
"""
import json
import os
import sys
import urllib.request

GW = os.environ.get('COWWEB_GATEWAY', 'http://10.0.0.93:3281')
USER = os.environ.get('COWWEB_USER', 'staff01')


def rows(path):
    try:
        return json.load(urllib.request.urlopen(f'{GW}{path}', timeout=15))
    except Exception as e:
        print(f'{path} unreadable: {e!r}')
        return []


def main():
    rpc = rows('/gateway/debug-rpc')
    mine = [r for r in rpc if r.get('user') == USER]
    methods = {}
    for r in mine:
        m = str(r.get('method'))
        methods[m] = methods.get(m, 0) + 1
    print(f'journal rows for {USER}: {len(mine)} of {len(rpc)}')
    for m, n in sorted(methods.items(), key=lambda kv: -kv[1]):
        print(f'  {n:5d}  {m}')
    ask = [r for r in mine if 'permission' in str(r.get('method', '')).lower()]
    print(f'\npermission-method rows: {len(ask)}')
    for r in ask[-10:]:
        print('  ', json.dumps(r)[:260])
    print()
    print('VERDICT PERMISSION JOURNAL READ' if rpc else 'VERDICT NO JOURNAL')
    return 0


if __name__ == '__main__':
    sys.exit(main())
