---
name: gsc-prompt-queries
description: Counts, per month, the distinct Google Search Console queries that read like a prompt to an AI assistant (long queries, questions, "vs", "companies like", "alternatives to") and shows the trend, brand prompts and desktop share. The count is a trend of how people, or agents, ask about your topics, never "AI traffic". Use it when someone asks about prompt-like queries in Search Console, long questions in GSC, conversational queries, how many queries look like AI prompts, or content gaps from such queries, even if they do not name the skill. Not for AI Overviews impressions or for Bing grounding queries.
---

# gsc-prompt-queries

Counts, per month, the distinct Search Console queries that read like a prompt to an assistant. The count is a trend. Who types these queries is a hypothesis, so the output never calls them AI traffic.

The script `scripts/gsc_prompts.py` uses only the Python standard library. Only `pull` calls the network (two read-only Search Console calls); `count` and `trend` never do. Data paths below are relative to the current project. `scripts/` means the `scripts/` folder inside this skill's own folder, for example `.claude/skills/gsc-prompt-queries/scripts/gsc_prompts.py`; use the full path when you run it. The data folder is `gsc-prompts/` unless the user names another one (`--data-dir`).

## Before you start
- Ask the user for three things if they are not given: the Search Console property (for example `sc-domain:acme.com`), every spelling of the brand name, and the data folder.
- No Search Console access (not granted yet, or no API login): write `Not measured: no access` in the reply and stop. Write no file, pull nothing and invent no number.
- A month is read after the 3rd of the next month: Search Console data arrives 2 to 3 days late.
- First run for a site (no `*-gsc-prompts-*.json` in the data folder yet): pull and count the 3 full months before the report month too, so the first result already has a trend. Search Console keeps 16 months. If that is not possible, report the one month and ask the user about the 3 months before it.

## 1. Pull two answers per month
```
python3 scripts/gsc_prompts.py pull 2026-11 --property "sc-domain:acme.com"
```

- `pull` makes the two read-only Search Console API calls (query+page and query+device, the full month, all pages merged) and saves them in the data folder as `<today>-gsc-query-page-[<site>-]<month>.json` and `<today>-gsc-query-device-[<site>-]<month>.json`. Ask the user before you run it: it is the only command that uses the network. The API is read-only here: never send any write call. The Search Console UI export stops at 1,000 rows: not enough.
- `--property`: `sc-domain:acme.com`, or a URL prefix such as `https://www.acme.com/`. `--data-dir <folder>` when the folder is not `gsc-prompts/`.
- Several sites: one property per site, with `--site acme.de` so the domain is in the file names.
- Token: the script takes `--token`, else the env var `GSC_ACCESS_TOKEN`, else `gcloud auth application-default print-access-token`. It never prints or saves it. With none, it prints the login line: tell the user, do not log in for them.
- It refuses a month that is not complete, or before the 4th of the next month, and says why.
- Without the device answer, desktop share is `Not measured: no query+device answer`. A failed call is reported in one line: `403` means no access to the property for the logged-in account, so write `Not measured: no access`.

## 2. Count

```
python3 scripts/gsc_prompts.py count 2026-11 --brand "acme|acmé" \
  gsc-prompts/<today>-gsc-query-page-2026-11.json gsc-prompts/<today>-gsc-query-device-2026-11.json
```

- `--site acme.de` when you track more than one site. Each site keeps its own files and trend.
- `--brand`: every spelling the user gave, lower-cased and joined with `|`. Other alphabets work too. The script matches each spelling as a whole word: `acme` counts in "acme.com", not in "acmeist". Use the same string every month: a new string is marked `brand list changed`.
- `--question-words "welche|wie|was"`: only when the data holds queries in another language, and only the question words of that language. Keep the same words every month: a change breaks the trend, and the trend says so.
- `--min`: 30 by default. Fewer prompt-like queries than this are too few to read.
- `--data-dir <folder>`: when the data folder is not `gsc-prompts/`.
- Files the script writes: `<today>-gsc-prompts-[<site>-]<month>.csv` (the prompt-like rows, by impressions) and `.json` (the summary). An input from outside the data folder is copied in with a dated name. Nothing is ever rewritten.

Prompt-like = 8+ words, or 5+ words with a question or command word at the start (which, what, how, compare, list ...) or a marker (`?`, ` vs `, `companies like`, `alternatives to`, `compete with` ...).

## 3. Read
`python3 scripts/gsc_prompts.py trend` prints one line per month: the latest summary of each month.

| Column | How to read it |
|---|---|
| prompt-like queries | The main number: distinct queries. Watch the direction over months |
| impressions, clicks | Context only |
| share of named-query impressions | Share of impressions from queries Search Console shows by name |
| brand prompts | Prompt-like queries that name the brand. A rise means more people ask about the brand itself |
| desktop share | A high share supports, but never proves, that some queries are not typed by people |
| notes | `too few to read`, `may be cut`, `brand list changed`, `rule changed`: the month is not compared |

Then open the CSV and read the top 20 queries. A question with no page that answers it is a content gap: name it in the reply.

## Rules
- Never call it AI traffic. The label is "Prompt-like queries in Google search (a trend)".
- Every count is a floor: Search Console hides rare queries, long ones most.
- A small site may show too few to read. Then report the count and `too few to read`, without a direction.
- `may be cut`: the answer hit 25,000 rows. `pull` pages by itself, so its files are not cut. Hand-saved files: pull the next page with `"startRow":25000`, then count again with all files. The flag clears when any query+page file of the month is not full, whatever the order of the files.
- A change after a site release is a correlation, not proof.
- Never sum or compare across sites: each site has its own trend.
- Answer in the user's language.
