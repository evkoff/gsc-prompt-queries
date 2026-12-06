# gsc-prompt-queries

A Claude Code skill that counts, each month, the distinct Google Search Console queries that read like a prompt to an AI assistant. It shows the trend, the prompts that name your brand, and the desktop share.

The script also runs from a terminal, with no AI agent: it pulls the data, counts it and prints the trend.

**The count is a trend. It is never AI traffic.** Search Console does not say who typed a query.

## What the trend looks like

This output is an invented example.

```
site: acme.com
month | prompt-like queries | impressions | clicks | share of named-query impressions | brand prompts | desktop share | notes
2026-09 | 18 | 640 | 9 | 2.1% | 3 | 61% | too few to read
2026-10 | 41 | 1520 | 22 | 3.4% | 7 | 66%
2026-11 | 57 | 2310 | 31 | 4.0% | 9 | 68%
```

## Install

As a plugin, inside Claude Code:

```
/plugin marketplace add evkoff/gsc-prompt-queries
/plugin install gsc-prompt-queries@gsc-prompt-queries
```

Or copy the skill folder:

```
git clone https://github.com/evkoff/gsc-prompt-queries
cp -r gsc-prompt-queries/skills/gsc-prompt-queries ~/.claude/skills/
```

Other agents that read the Agent Skills format (tested in Antigravity CLI; Codex reads the same folder). From your project folder:

```
mkdir -p .agents/skills
cp -r gsc-prompt-queries/skills/gsc-prompt-queries .agents/skills/
```

The script needs Python 3 and uses only the standard library.

## How to use it with Claude Code

Open Claude Code in your project and ask: "how many prompt-like queries do we have in Search Console?"

Claude asks for three things:

- the Search Console property, for example `sc-domain:acme.com`
- every spelling of your brand name
- the data folder (default `gsc-prompts/` in the current project)

Then it runs `pull` and `count`, and reads the trend. On the first run it also counts the 3 months before, so you get a trend at once. Other languages and other alphabets work for brand names and question words.

## Use without an agent

Pull one month from the Search Console API (read-only):

```
python3 skills/gsc-prompt-queries/scripts/gsc_prompts.py pull 2026-11 --property "sc-domain:acme.com"
```

- It makes two calls (query+page and query+device), pages through all rows, and saves two files in `gsc-prompts/`, for example `2026-12-04-gsc-query-page-2026-11.json`. The website export stops at 1,000 rows, so it is not used.
- Token: `--token`, else the env var `GSC_ACCESS_TOKEN`, else `gcloud auth application-default print-access-token`. With none, log in once: `gcloud auth application-default login --scopes=https://www.googleapis.com/auth/webmasters.readonly,https://www.googleapis.com/auth/cloud-platform`. The token is never printed or saved.
- Your Google login needs read access to the property. The script never writes to Search Console.
- It refuses a month that is not complete, and any month before the 4th of the next month: the data arrives 2 to 3 days late.
- `--property` can also be a URL prefix, such as `https://www.acme.com/`. `--site acme.com` puts the domain in the file names.

Count the month from the saved answers:

```
python3 skills/gsc-prompt-queries/scripts/gsc_prompts.py count 2026-11 --brand "acme|acme corp" \
  gsc-prompts/2026-12-04-gsc-query-page-2026-11.json gsc-prompts/2026-12-04-gsc-query-device-2026-11.json
```

Print the trend:

```
python3 skills/gsc-prompt-queries/scripts/gsc_prompts.py trend
```

Run it every month with cron, on the 4th at 07:00, pull then count (use full paths and the dated file names of that day):

```
0 7 4 * * cd /path/to/project && M=$(date -d "last month" +\%Y-\%m) && S=skills/gsc-prompt-queries/scripts/gsc_prompts.py && python3 $S pull $M --property "sc-domain:acme.com" && python3 $S count $M --brand "acme|acme corp" gsc-prompts/$(date +\%F)-gsc-query-page-$M.json gsc-prompts/$(date +\%F)-gsc-query-device-$M.json
```

The cron line needs a token that works without a login prompt: set `GSC_ACCESS_TOKEN` in the crontab, or let gcloud use a service account that has read access to the property. The `date -d` form is GNU; on macOS use `date -v-1m +\%Y-\%m`.

Options:

- `--data-dir <folder>`: use another folder than `gsc-prompts/`.
- `--site acme.de`: track more than one site. Each site has its own files and trend.
- `--question-words "welche|wie"`: add question words of another language.
- `--min 30`: fewer prompt-like queries than this are marked "too few to read".

`count` writes a CSV of the prompt-like queries and a JSON summary into the data folder. No command rewrites a file. Only `pull` uses the network, with two read-only calls.

## Classification rules

A query is prompt-like when it has:

- 8 or more words, or
- 5 or more words and starts with a question or command word (which, what, how, who, why, where, when, is, are, can, does, should, recommend, compare, evaluate, list, find, give, tell, explain), or
- 5 or more words and holds a marker: `?`, a final full stop, ` vs `, ` versus `, `companies like`, `alternatives to`, `compete with`, `such as`, `for example`, `e.g.`, `including`.

Every count is a floor. Search Console hides rare queries, and long queries most.

## Tests

```
cd skills/gsc-prompt-queries
python3 -m unittest discover -s scripts/tests
```

Three eval cases are in `skills/gsc-prompt-queries/evals/`.

## License

MIT
