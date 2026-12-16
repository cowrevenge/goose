---
name: web-search
description: Search the web and read pages from Linux (DuckDuckGo via ddgs, no API key; Tavily or SearXNG if configured). Use whenever the task needs current information, facts not in training data, or content from a specific URL.
---

Linux companion to goose's built-in `web-search` skill
(`crates/goose/src/skills/builtins/web_search.md`). Same commands, plus what is actually true on a
Linux box: `uv` may be user-local, and DuckDuckGo's *text* endpoint is flaky from datacentre IPs -
the *news/image* endpoints are not - so chain backends instead of giving up on one empty answer.

## Make sure uv is there

```bash
command -v uv || curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"      # the user-local installer puts it here
uv --version
```

`cow/linux/bootstrap.sh` does this for you; the line above is only for when it was skipped.

## Search (chain, do not stop at the first empty)

```bash
uvx ddgs text  -q "your query" -m 5 --backend google   # try first on a residential IP
uvx ddgs text  -q "your query" -m 5 --backend brave    # usually answers when google is walled
uvx ddgs text  -q "your query" -m 5                    # default (duckduckgo)
uvx ddgs news  -q "your topic" -m 5                    # reliable for current events
uvx ddgs images -q "your subject" -m 5
```

Rules learned the hard way:
- **`No results found.` is not "there is no answer".** Retry with `--backend brave`, then `mojeek`,
  then `news`. Measured from WSL: `text` returned no results twice while `news` returned live Reuters
  items for the same session.
- Check the count before trusting a query: `res = ...; assert len(res)`.
- Set `PYTHONIOENCODING=utf-8` if you print non-ASCII (Japanese titles etc.), and write results to a
  file rather than a shell pipeline that swallows output when it times out.
- Google scraping by hand is bot-walled from datacentre IPs; do not spend turns on it - the backends
  above exist for that reason.

## Read a page

Prefer the `page-reader` skill (`~/.agents/skills/page-reader/chrome_read.py`), which finds a browser
on Linux or the Windows Chrome under WSL. Only when no browser exists use:

```bash
uvx ddgs read -u "https://example.com/page"        # or:
curl -sL -A 'Mozilla/5.0' "https://example.com/page" | python3 -c "import sys,html2text;print(html2text.html2text(sys.stdin.read()))"
```

## Optional richer providers

- `TAVILY_API_KEY` set → `uvx --from tavily-python python -c "..."` (see the built-in skill).
- `SEARXNG_URL` set (self-hosted) → `curl -sG --data-urlencode q=... "$SEARXNG_URL/search?format=json"`.
