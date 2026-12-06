"""Monthly count of prompt-like queries in Google Search Console data. A trend, never "AI traffic".

    python3 gsc_prompts.py count <YYYY-MM> --brand "<regex>" <answer.json>...
        [--site <domain>] [--question-words "<regex>"] [--min 30] [--data-dir gsc-prompts]
    python3 gsc_prompts.py trend [--site <domain>] [--data-dir gsc-prompts]
    python3 gsc_prompts.py pull <YYYY-MM> --property <sc-domain:acme.com | https://www.acme.com/>
        [--site <domain>] [--data-dir gsc-prompts] [--token <access token>]

pull makes two read-only Search Console API calls (searchAnalytics.query, dimensions query+page and
query+device, the full month, paged with startRow) and saves the answers as the files count reads. It is the
only command that uses the network, and it never sends a write call. Token: --token, else the env var
GSC_ACCESS_TOKEN, else `gcloud auth application-default print-access-token`. The token is never printed or saved.
count reads Search Console Search Analytics API answers that were saved to files (dimensions query+page,
and optionally query+device). It never calls the network. It writes, in the data folder
(default gsc-prompts/ in the current folder): <today>-gsc-prompts-[<site>-]<month>.csv (the prompt-like rows)
and .json (the summary). --site is needed when you track more than one site: each site keeps its own
files and trend.
trend prints the latest summary of each month, per site. Files are never rewritten: -2, -3 is added to the name.

Prompt-like = 8+ words, or 5+ words with a question or command word at the start or a marker
("?", " vs ", "companies like", "alternatives to", "compete with" ...). Search Console hides rare queries,
long ones most: every count is a floor.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from calendar import monthrange
from datetime import date, timedelta
from pathlib import Path

DEFAULT_DATA_DIR = "gsc-prompts"
ROW_LIMIT = 25000  # the API's largest page; a full page means more rows may wait at startRow 25000
DEVICES = {"DESKTOP", "MOBILE", "TABLET"}
QUESTION_WORDS = ("which|what|how|who|why|where|when|is|are|can|does|should|recommend|compare|evaluate|"
                  "list|find|give|tell|explain")
MARKERS = re.compile(r"\?|\.$| vs\.? | versus |companies like|alternatives to|compete with|such as|for example|"
                     r"e\.g\.|including", re.I)
RULE_TEXT = ("8+ words, or 5+ words with a question or command word at the start "
             "or a marker (?, vs, companies like, alternatives to, compete with ...)")
SUMMARY_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})-gsc-prompts-.*?\d{4}-\d{2}(?:-(\d+))?\.json$")
API_URL = "https://searchconsole.googleapis.com/webmasters/v3/sites/{}/searchAnalytics/query"
LOGIN_HELP = ("log in with: gcloud auth application-default login "
              "--scopes=https://www.googleapis.com/auth/webmasters.readonly,"
              "https://www.googleapis.com/auth/cloud-platform")
SITE_RE = re.compile(r"^[a-z0-9][a-z0-9.-]*$")  # a domain in lower case: it becomes part of file names


class InputError(Exception):
    """An input the script cannot count; the message is for a person."""


def rule(extra_words: str = "") -> re.Pattern:
    """The question-word pattern; extra words add another language, for example 'welche|wie'."""
    words = QUESTION_WORDS + (f"|{extra_words}" if extra_words else "")
    return re.compile(rf"^({words})\b", re.I)


DEFAULT_RULE = rule()


def is_prompt(query: str, qwords: re.Pattern = DEFAULT_RULE) -> bool:
    """True when a query reads like a prompt to an assistant, not like a keyword search."""
    words = len(query.split())
    return words >= 8 or (words >= 5 and bool(qwords.search(query) or MARKERS.search(query)))


def dated_path(folder: Path, day: str, name: str, exts: tuple[str, ...]) -> Path:
    """<day>-<name> without extension, with -2, -3 ... added until no file with any of exts exists."""
    base, n = folder / f"{day}-{name}", 2
    while any(base.with_name(base.name + e).exists() for e in exts):
        base, n = folder / f"{day}-{name}-{n}", n + 1
    return base


def load_answer(path: Path) -> tuple[str, list[dict]]:
    """('page' or 'device', rows) of one saved API answer; InputError when its shape is not query+page/device."""
    try:
        rows = json.loads(path.read_text(encoding="utf-8")).get("rows", [])
    except (OSError, ValueError, AttributeError) as e:
        raise InputError(f"{path.name}: not a Search Console API answer ({e})")
    if not rows:
        raise InputError(f"{path.name}: no rows (wrong property, month or filter?)")
    try:
        seconds = [r["keys"][1] for r in rows if len(r["keys"]) == 2 and isinstance(r["impressions"], (int, float))]
    except (KeyError, TypeError) as e:
        raise InputError(f"{path.name}: a row has no {e}")
    if len(seconds) != len(rows):
        raise InputError(f"{path.name}: every row needs two keys (query and page, or query and device)")
    if all(s in DEVICES for s in seconds):
        return "device", rows
    if all(str(s).startswith(("http://", "https://")) for s in seconds):
        return "page", rows
    raise InputError(f"{path.name}: the second key is neither a page URL nor a device")


def keep_input(path: Path, folder: Path, day: str, kind: str, label: str) -> Path:
    """The input inside the data folder: a file from elsewhere is copied in with a dated name."""
    if path.resolve().parent == folder.resolve():
        return path
    base = dated_path(folder, day, f"gsc-query-{kind}-{label}", (".json",))
    target = base.with_name(base.name + ".json")
    shutil.copyfile(path, target)
    return target


def count(folder: Path, month: str, brand: str, files: list[str], extra_words: str, minimum: int,
          day: str, site: str = "") -> list[str]:
    """Count one month, write the CSV and the summary into folder, and return the lines to print."""
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise InputError(f"month '{month}' is not YYYY-MM")
    label = f"{site}-{month}" if site else month
    if not brand.strip():
        raise InputError("--brand is empty: give every spelling of the brand, joined with |")
    try:
        # Whole words: a short spelling ("dat art") must not match inside another word ("update art").
        brand_re = re.compile(r"\b(?:%s)\b" % brand, re.I)
        qwords = rule(extra_words)
    except re.error as e:
        raise InputError(f"a pattern does not compile: {e}")
    answers = [(Path(f), *load_answer(Path(f))) for f in files]
    if not any(kind == "page" for _, kind, _ in answers):
        raise InputError("no query+page answer given")
    folder.mkdir(parents=True, exist_ok=True)
    kept = [keep_input(p, folder, day, kind, label) for p, kind, _ in answers]

    page_rows = [r for _, kind, rows in answers if kind == "page" for r in rows]
    device_rows = [r for _, kind, rows in answers if kind == "device" for r in rows]
    hits = [r for r in page_rows if is_prompt(r["keys"][0], qwords)]
    queries = {r["keys"][0] for r in hits}
    impressions = sum(r["impressions"] for r in hits)
    named = sum(r["impressions"] for r in page_rows)
    devices: dict[str, float] = {}
    for r in device_rows:
        if is_prompt(r["keys"][0], qwords):
            devices[r["keys"][1]] = devices.get(r["keys"][1], 0) + r["impressions"]
    # Read the row count of every query+page file of this month. A full file means more rows wait at startRow 25000.
    # A file that is not full is the last page: the month is then complete, so not cut. The order of the files
    # does not matter (a "-p2" name sorts before the first page in a shell glob).
    page_sizes = [len(rows) for _, kind, rows in answers if kind == "page"]
    cut = min(page_sizes) == ROW_LIMIT  # a pulled file with more rows holds every page, so it is not cut
    summary = {
        "tool": "gsc-prompts", "site": site, "month": month, "created": day, "rule": RULE_TEXT,
        "question_words_added": extra_words, "brand": brand, "min": minimum,
        "inputs": [p.name for p in kept],
        "prompt_like_queries": len(queries),
        "impressions": impressions,
        "clicks": sum(r["clicks"] for r in hits),
        "share_of_named_query_impressions": round(impressions / named, 3) if named else None,
        "brand_prompts": len({q for q in queries if brand_re.search(q)}),
        "desktop_share": round(devices.get("DESKTOP", 0) / sum(devices.values()), 3) if devices else None,
        "too_few_to_read": len(queries) < minimum,
        "maybe_cut": cut,
        "page_rows_per_file": page_sizes,
    }
    base = dated_path(folder, day, f"gsc-prompts-{label}", (".json", ".csv"))
    with open(base.with_name(base.name + ".csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["query", "page", "clicks", "impressions", "position", "brand"])
        for r in sorted(hits, key=lambda r: -r["impressions"]):
            w.writerow([r["keys"][0], r["keys"][1], r["clicks"], r["impressions"], round(r.get("position", 0), 1),
                        "yes" if brand_re.search(r["keys"][0]) else "no"])
    summary_path = base.with_name(base.name + ".json")
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [HEADER, _line(summary)]
    if summary["too_few_to_read"]:
        lines.append(f"Note: {len(queries)} prompt-like queries is too few to read a trend (minimum {minimum}).")
    if cut:
        lines.append(f"Note: a query+page answer has {ROW_LIMIT} rows and may be cut: pull the next page "
                     f"with startRow {ROW_LIMIT} and count again with both files.")
    if not device_rows:
        lines.append("Note: no query+device answer: desktop share not measured.")
    lines.append(f"Files: {base.as_posix()}.csv, .json")
    return lines


HEADER = ("month | prompt-like queries | impressions | clicks | share of named-query impressions | "
          "brand prompts | desktop share | notes")


def _pct(x, digits: int = 0) -> str:
    return "-" if x is None else f"{x:.{digits}%}"


def _line(s: dict, notes: str = "") -> str:
    return (f"{s['month']} | {s['prompt_like_queries']} | {s['impressions']} | {s['clicks']} | "
            f"{_pct(s['share_of_named_query_impressions'], 1)} | {s['brand_prompts']} | "
            f"{_pct(s['desktop_share'])} | {notes}").rstrip(" |")


def trend(folder: Path, site: str | None = None) -> list[str]:
    """One line per month from the latest summary of each month and site, with the changes that break a comparison."""
    latest: dict[tuple[str, str], tuple[tuple[str, int], dict]] = {}
    for p in folder.glob("*-gsc-prompts-*.json") if folder.is_dir() else []:
        m = SUMMARY_RE.match(p.name)
        if not m:
            continue
        s = json.loads(p.read_text(encoding="utf-8"))
        key, at = (s.get("site") or "", s["month"]), (m.group(1), int(m.group(2) or 1))
        if (site is None or key[0] == site) and (key not in latest or at > latest[key][0]):
            latest[key] = (at, s)
    if not latest:
        return ["No monthly counts yet: run count first."]
    lines = []
    for one in sorted({k[0] for k in latest}):
        if one:
            lines.append(f"site: {one}")
        lines.append(HEADER)
        before = None
        for key in sorted(k for k in latest if k[0] == one):
            s = latest[key][1]
            notes = []
            if s.get("too_few_to_read"):
                notes.append("too few to read")
            if s.get("maybe_cut"):
                notes.append("may be cut")
            if before and before.get("brand") != s.get("brand"):
                notes.append("brand list changed: brand prompts not compared")
            if before and before.get("question_words_added") != s.get("question_words_added"):
                notes.append("rule changed: not compared")
            lines.append(_line(s, "; ".join(notes)))
            before = s
    return lines


def get_token(flag: str | None) -> str:
    """The access token: --token, else GSC_ACCESS_TOKEN, else gcloud. InputError with the login line if none works."""
    token = flag or os.environ.get("GSC_ACCESS_TOKEN", "").strip()
    if not token:
        try:
            done = subprocess.run(["gcloud", "auth", "application-default", "print-access-token"],
                                  capture_output=True, text=True, timeout=60)
            token = done.stdout.strip() if done.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            token = ""
    if not token:
        raise InputError(f"no access token: pass --token, set GSC_ACCESS_TOKEN, or {LOGIN_HELP}")
    return token


def api_post(url: str, token: str, body: dict) -> dict:
    """One read-only searchAnalytics.query call (a POST that only asks a question); the parsed JSON answer."""
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST", headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            message = json.loads(e.read().decode("utf-8"))["error"]["message"]
        except (ValueError, KeyError, TypeError, OSError):
            message = e.reason if isinstance(e.reason, str) else "no message"
        hint = " (no access to this property for the logged-in account)" if e.code == 403 else ""
        raise InputError(f"Search Console API answered HTTP {e.code}: {message}{hint}")
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise InputError(f"Search Console API call failed: {getattr(e, 'reason', e)}")


def pull_dimensions(url: str, token: str, month: str, dimensions: list[str]) -> list[dict]:
    """All rows of one month for the dimensions, paged with startRow until a page has fewer rows than asked."""
    year, mon = int(month[:4]), int(month[5:])
    body = {"startDate": f"{month}-01", "endDate": f"{month}-{monthrange(year, mon)[1]:02d}",
            "dimensions": dimensions, "type": "web", "rowLimit": ROW_LIMIT, "startRow": 0}
    rows: list[dict] = []
    while True:
        page = api_post(url, token, body).get("rows", [])
        rows += page
        if len(page) < ROW_LIMIT:
            return rows
        body = {**body, "startRow": len(rows)}


def pull(folder: Path, month: str, prop: str, site: str, token_flag: str | None, day: str) -> list[str]:
    """Pull the two answers of a complete month and save them as dated files; the lines to print."""
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise InputError(f"month '{month}' is not YYYY-MM")
    if not (prop.startswith("sc-domain:") and len(prop) > 10 or re.match(r"https?://[^/]+/", prop)):
        raise InputError(f"--property '{prop}' must be sc-domain:acme.com or a URL prefix like https://www.acme.com/")
    year, mon = int(month[:4]), int(month[5:])
    ready = date(year + mon // 12, mon % 12 + 1, 3) + timedelta(days=1)  # Search Console data is 2-3 days late
    if date.fromisoformat(day) < ready:
        raise InputError(f"{month} is not ready: read a month from {ready.isoformat()} "
                         f"(it must be complete and its data is 2-3 days late)")
    token = get_token(token_flag)
    url = API_URL.format(urllib.parse.quote(prop, safe=""))
    label = f"{site}-{month}" if site else month
    answers = {kind: pull_dimensions(url, token, month, ["query", second])
               for kind, second in (("page", "page"), ("device", "device"))}
    empty = [kind for kind, rows in answers.items() if not rows]
    if empty:
        raise InputError(f"no rows for {month} in the query+{empty[0]} answer (wrong property or month?): nothing saved")
    folder.mkdir(parents=True, exist_ok=True)
    lines = []
    for kind, rows in answers.items():
        base = dated_path(folder, day, f"gsc-query-{kind}-{label}", (".json",))
        path = base.with_name(base.name + ".json")
        path.write_text(json.dumps({"rows": rows}, ensure_ascii=False), encoding="utf-8")
        lines.append(f"Saved: {path.as_posix()} ({len(rows)} rows)")
    return lines


def main(argv: list[str], today: str | None = None) -> int:
    """Command line; prints the lines for the person and returns 0, or 1 with 'Not counted: <reason>'."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):  # a console with a legacy encoding cannot print non-Latin queries
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="gsc_prompts.py", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    c = sub.add_parser("count")
    c.add_argument("month", help="YYYY-MM")
    c.add_argument("files", nargs="+", help="saved API answers: query+page, and optionally query+device")
    c.add_argument("--brand", required=True,
                   help="regex of every brand spelling, e.g. 'acme|acme corp'; other alphabets work too")
    c.add_argument("--question-words", default="", help="extra question words, e.g. 'welche|wie'")
    c.add_argument("--min", type=int, default=30, help="fewer prompt-like queries than this: too few to read")
    c.add_argument("--site", default="", help="the site's domain, when you track more than one site")
    pl = sub.add_parser("pull", help="pull the two answers of a month from the Search Console API (read-only)")
    pl.add_argument("month", help="YYYY-MM, a complete month whose data is ready")
    pl.add_argument("--property", required=True, help="sc-domain:acme.com or a URL prefix like https://www.acme.com/")
    pl.add_argument("--site", default="", help="the site's domain, kept in the file names")
    pl.add_argument("--token", default=None, help="access token; else env GSC_ACCESS_TOKEN, else gcloud")
    t = sub.add_parser("trend")
    t.add_argument("--site", default=None, help="only this site")
    for p in (c, pl, t):
        p.add_argument("--data-dir", default=DEFAULT_DATA_DIR, help="folder for saved answers and results")
    a = ap.parse_args(argv)
    label = {"count": "counted", "pull": "pulled"}.get(a.command, "counted")
    if a.command in ("count", "pull") and a.site and not SITE_RE.match(a.site):
        print(f"Not {label}: --site '{a.site}' must be a lower-case domain, e.g. acme.com")
        return 1
    folder = Path(a.data_dir)
    try:
        if a.command == "count":
            lines = count(folder, a.month, a.brand, a.files, a.question_words, a.min,
                          today or date.today().isoformat(), a.site)
        elif a.command == "pull":
            lines = pull(folder, a.month, a.property, a.site, a.token, today or date.today().isoformat())
        else:
            lines = trend(folder, a.site)
    except InputError as e:
        print(f"Not {label}: {e}")
        return 1
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
