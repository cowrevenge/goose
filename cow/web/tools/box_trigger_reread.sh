#!/bin/bash
# Ask the GATEWAY process to re-read profiles.yaml through its own code path, without asking it to
# drop the profile we are testing. /gateway/internal/drop calls refresh_profiles(force=True) - the
# function under test, which now diffs the frozen env and drops changed profiles - and then
# invalidate_profile(<the name we pass>). Passing a name NO worker carries means the only way
# 'dropped ... edited profile Deep' can reach the journal is the diff I added.
# Loopback-only route; it honours GOOSE_WEB_INTERNAL_TOKEN when the box sets one.
NAME="${1:-NoSuchProfileForTheDropTest}"
TOK=""
if [ -f /etc/default/goose-web ]; then
  TOK=$(grep -E '^GOOSE_WEB_INTERNAL_TOKEN=' /etc/default/goose-web | head -1 \
        | sed -e 's/^GOOSE_WEB_INTERNAL_TOKEN=//' -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//")
fi
if [ -n "$TOK" ]; then
  RESP=$(curl -s -m 10 -X POST "http://127.0.0.1:3281/gateway/internal/drop?profile=$NAME" \
          -H "X-Cow-Internal: $TOK" 2>&1)
else
  RESP=$(curl -s -m 10 -X POST "http://127.0.0.1:3281/gateway/internal/drop?profile=$NAME" 2>&1)
fi
echo "TRIGGER profile=$NAME token=$([ -n "$TOK" ] && echo set || echo none) resp=$RESP"
