"""Tests for gsc_prompts (run from the skill folder: python3 -m unittest discover -s scripts/tests): the prompt-like rule, the monthly count from saved API answers, and the trend."""
from __future__ import annotations

import contextlib
import csv
import io
import json
import re
import os
import tempfile
import unittest
import urllib.error
from unittest import mock
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gsc_prompts  # noqa: E402

DATED_RE = re.compile(r"^\d{4}-\d{2}(-\d{2})?-[a-z0-9][a-z0-9._-]*$")  # the rule for dated result files

PAGE_ANSWER = {"rows": [
    {"keys": ["which companies build telemedicine apps", "https://acme.com/telemedicine/"],
     "clicks": 1, "impressions": 40, "ctr": 0.025, "position": 7.2},
    {"keys": ["which companies build telemedicine apps", "https://acme.com/"],
     "clicks": 0, "impressions": 10, "ctr": 0, "position": 12.0},
    {"keys": ["acme vs globex for healthcare software", "https://acme.com/compare/"],
     "clicks": 2, "impressions": 20, "ctr": 0.1, "position": 3.1},
    {"keys": ["telemedicine app development", "https://acme.com/telemedicine/"],
     "clicks": 5, "impressions": 130, "ctr": 0.04, "position": 5.0},
]}
DEVICE_ANSWER = {"rows": [
    {"keys": ["which companies build telemedicine apps", "DESKTOP"], "clicks": 1, "impressions": 45, "position": 7},
    {"keys": ["which companies build telemedicine apps", "MOBILE"], "clicks": 0, "impressions": 5, "position": 9},
    {"keys": ["acme vs globex for healthcare software", "DESKTOP"], "clicks": 2, "impressions": 20, "position": 3},
    {"keys": ["telemedicine app development", "MOBILE"], "clicks": 5, "impressions": 130, "position": 5},
]}


class RuleTest(unittest.TestCase):
    def test_long_query_is_prompt_like(self):
        self.assertTrue(gsc_prompts.is_prompt("best software company for building a patient portal app"))

    def test_question_word_at_start_with_five_words(self):
        self.assertTrue(gsc_prompts.is_prompt("which companies build telemedicine apps"))
        self.assertFalse(gsc_prompts.is_prompt("companies which build telemedicine apps"))

    def test_markers_with_five_words(self):
        self.assertTrue(gsc_prompts.is_prompt("acme vs globex healthcare software"))
        self.assertTrue(gsc_prompts.is_prompt("software companies like acme in europe"))
        self.assertTrue(gsc_prompts.is_prompt("alternatives to acme for banks"))
        self.assertTrue(gsc_prompts.is_prompt("who can compete with acme"))
        self.assertTrue(gsc_prompts.is_prompt("is acme a good vendor?"))

    def test_short_queries_are_not_prompt_like(self):
        self.assertFalse(gsc_prompts.is_prompt("acme vs globex?"))
        self.assertFalse(gsc_prompts.is_prompt("telemedicine app development company"))
        self.assertFalse(gsc_prompts.is_prompt("best telemedicine app development company in europe"))  # 7 words

    def test_extra_question_words_for_another_language(self):
        rule = gsc_prompts.rule("welche|wie")
        self.assertTrue(gsc_prompts.is_prompt("welche firmen entwickeln telemedizin apps", rule))
        self.assertFalse(gsc_prompts.is_prompt("welche firmen entwickeln telemedizin apps"))


class CountTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.meas = self.root / "gsc-prompts"
        self.meas.mkdir()
        self.page = self.meas / "2026-12-01-gsc-query-page-2026-11.json"
        self.page.write_text(json.dumps(PAGE_ANSWER), encoding="utf-8")
        self.device = self.meas / "2026-12-01-gsc-query-device-2026-11.json"
        self.device.write_text(json.dumps(DEVICE_ANSWER), encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def run_main(self, *args, today="2026-12-01"):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = gsc_prompts.main(list(args) + ["--data-dir", str(self.meas)], today=today)
        return code, out.getvalue()

    def test_count_summary(self):
        code, out = self.run_main("count", "2026-11", "--brand", "acme", str(self.page), str(self.device),
                                  "--min", "1")
        self.assertEqual(code, 0, out)
        summary = json.loads((self.meas / "2026-12-01-gsc-prompts-2026-11.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["month"], "2026-11")
        self.assertEqual(summary["prompt_like_queries"], 2)
        self.assertEqual(summary["impressions"], 70)
        self.assertEqual(summary["clicks"], 3)
        self.assertEqual(summary["share_of_named_query_impressions"], 0.35)  # 70 of 200
        self.assertEqual(summary["brand_prompts"], 1)
        self.assertEqual(summary["desktop_share"], 0.929)  # 65 of 70
        self.assertFalse(summary["too_few_to_read"])
        self.assertIn("2026-11 | 2", out)

    def test_csv_lists_prompt_rows_by_impressions(self):
        self.run_main("count", "2026-11", "--brand", "acme", str(self.page))
        with open(self.meas / "2026-12-01-gsc-prompts-2026-11.csv", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual([r["query"] for r in rows][0], "which companies build telemedicine apps")
        self.assertEqual(len(rows), 3)
        self.assertEqual([r["brand"] for r in rows], ["no", "yes", "no"])

    def test_without_device_answer_desktop_share_is_not_measured(self):
        self.run_main("count", "2026-11", "--brand", "acme", str(self.page))
        summary = json.loads((self.meas / "2026-12-01-gsc-prompts-2026-11.json").read_text(encoding="utf-8"))
        self.assertIsNone(summary["desktop_share"])

    def test_too_few_queries_are_flagged(self):
        code, out = self.run_main("count", "2026-11", "--brand", "acme", str(self.page))
        self.assertEqual(code, 0)
        self.assertIn("too few to read", out)

    def test_second_run_never_rewrites(self):
        self.run_main("count", "2026-11", "--brand", "acme", str(self.page))
        self.run_main("count", "2026-11", "--brand", "acme", str(self.page))
        names = sorted(p.name for p in self.meas.iterdir())
        self.assertIn("2026-12-01-gsc-prompts-2026-11-2.json", names)
        self.assertIn("2026-12-01-gsc-prompts-2026-11-2.csv", names)
        self.assertTrue(all(DATED_RE.match(n) for n in names), names)

    def test_input_outside_the_data_folder_is_copied_in(self):
        outside = self.root / "Downloads" / "answer.json"
        outside.parent.mkdir()
        outside.write_text(json.dumps(PAGE_ANSWER), encoding="utf-8")
        code, _ = self.run_main("count", "2026-11", "--brand", "acme", str(outside))
        self.assertEqual(code, 0)
        self.assertTrue((self.meas / "2026-12-01-gsc-query-page-2026-11-2.json").is_file())
        names = sorted(p.name for p in self.meas.iterdir())
        self.assertTrue(all(DATED_RE.match(n) for n in names), names)

    def test_full_page_warns_that_the_answer_may_be_cut(self):
        rows = [{"keys": [f"q{i}", "https://acme.com/"], "clicks": 0, "impressions": 1, "position": 1}
                for i in range(gsc_prompts.ROW_LIMIT)]
        self.page.write_text(json.dumps({"rows": rows}), encoding="utf-8")
        _, out = self.run_main("count", "2026-11", "--brand", "acme", str(self.page))
        self.assertIn("startRow", out)

    def test_next_page_file_clears_the_cut_flag_and_every_file_is_counted(self):
        full = [{"keys": [f"q{i}", "https://acme.com/"], "clicks": 0, "impressions": 1, "position": 1}
                for i in range(gsc_prompts.ROW_LIMIT)]
        self.page.write_text(json.dumps({"rows": full}), encoding="utf-8")
        second = self.meas / "2026-12-01-gsc-next-page-2026-11.json"
        second.write_text(json.dumps({"rows": full[:3]}), encoding="utf-8")
        code, out = self.run_main("count", "2026-11", "--brand", "acme", "--site", "acme.com",
                                  str(self.page), str(second))
        self.assertEqual(code, 0)
        self.assertNotIn("startRow", out)
        summary = json.loads(next(self.meas.glob("*-gsc-prompts-acme.com-2026-11.json")).read_text(encoding="utf-8"))
        self.assertFalse(summary["maybe_cut"])
        self.assertEqual(summary["page_rows_per_file"], [gsc_prompts.ROW_LIMIT, 3])
        self.assertEqual(summary["site"], "acme.com")

    def test_cut_flag_does_not_depend_on_file_order(self):
        full = [{"keys": [f"q{i}", "https://acme.com/"], "clicks": 0, "impressions": 1, "position": 1}
                for i in range(gsc_prompts.ROW_LIMIT)]
        self.page.write_text(json.dumps({"rows": full}), encoding="utf-8")
        second = self.meas / "2026-12-01-gsc-query-page-2026-11-p2.json"
        second.write_text(json.dumps({"rows": full[:3]}), encoding="utf-8")
        # a shell glob lists "...-p2.json" before "....json": the not-full page comes first
        code, out = self.run_main("count", "2026-11", "--brand", "acme", str(second), str(self.page))
        self.assertEqual(code, 0, out)
        self.assertNotIn("startRow", out)
        summary = json.loads((self.meas / "2026-12-01-gsc-prompts-2026-11.json").read_text(encoding="utf-8"))
        self.assertFalse(summary["maybe_cut"])

    def test_each_month_has_its_own_cut_flag(self):
        full = [{"keys": [f"q{i}", "https://acme.com/"], "clicks": 0, "impressions": 1, "position": 1}
                for i in range(gsc_prompts.ROW_LIMIT)]
        self.page.write_text(json.dumps({"rows": full}), encoding="utf-8")  # November: a full first page ...
        p2 = self.meas / "2026-12-01-gsc-query-page-2026-11-p2.json"
        p2.write_text(json.dumps({"rows": full[:3]}), encoding="utf-8")  # ... and a short second page
        oct_page = self.meas / "2026-12-01-gsc-query-page-2026-10.json"
        oct_page.write_text(json.dumps({"rows": full}), encoding="utf-8")  # October: one full page only
        self.run_main("count", "2026-11", "--brand", "acme", str(self.page), str(p2))
        self.run_main("count", "2026-10", "--brand", "acme", str(oct_page))
        flags = {m: json.loads((self.meas / f"2026-12-01-gsc-prompts-{m}.json").read_text(encoding="utf-8"))["maybe_cut"]
                 for m in ("2026-10", "2026-11")}
        self.assertEqual(flags, {"2026-10": True, "2026-11": False})



    def test_bad_input_is_not_counted(self):
        bad = self.meas / "2026-12-01-gsc-bad-2026-11.json"
        bad.write_text(json.dumps({"rows": [{"keys": ["only a query"], "impressions": 1}]}), encoding="utf-8")
        code, out = self.run_main("count", "2026-11", "--brand", "acme", str(bad))
        self.assertEqual(code, 1)
        self.assertIn("Not counted", out)
        self.assertFalse(list(self.meas.glob("*-gsc-prompts-*")))


    def test_trend_takes_the_latest_file_per_month_and_marks_changes(self):
        self.run_main("count", "2026-10", "--brand", "acme", str(self.page), today="2026-11-02")
        self.run_main("count", "2026-11", "--brand", "acme", str(self.page))
        self.run_main("count", "2026-11", "--brand", "acme|acmee", str(self.page), str(self.device))
        code, out = self.run_main("trend")
        self.assertEqual(code, 0)
        lines = [l for l in out.splitlines() if l.startswith("2026-")]
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith("2026-10"))
        self.assertIn("93%", lines[1])  # the -2 run, with the device answer, wins
        self.assertIn("brand list changed", lines[1])

    def test_sites_keep_separate_files_and_trends(self):
        self.run_main("count", "2026-11", "--brand", "acme", "--site", "acme.com", str(self.page))
        self.run_main("count", "2026-11", "--brand", "acme", "--site", "acme.de", str(self.page),
                      str(self.device))
        self.assertTrue((self.meas / "2026-12-01-gsc-prompts-acme.com-2026-11.json").is_file())
        self.assertTrue((self.meas / "2026-12-01-gsc-prompts-acme.de-2026-11.json").is_file())
        code, out = self.run_main("trend")
        self.assertEqual(code, 0)
        self.assertIn("acme.com", out)
        self.assertIn("acme.de", out)
        self.assertEqual(len([l for l in out.splitlines() if l.startswith("2026-")]), 2)
        self.assertTrue(all(DATED_RE.match(p.name) for p in self.meas.iterdir()))


    def test_site_label_must_be_plain(self):
        code, out = self.run_main("count", "2026-11", "--brand", "acme", "--site", "Acme Com", str(self.page))
        self.assertEqual(code, 1)
        self.assertIn("site", out)


    def test_default_data_folder_is_gsc_prompts_in_the_current_folder(self):
        import os
        here = os.getcwd()
        os.chdir(self.root)
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = gsc_prompts.main(["count", "2026-11", "--brand", "acme", str(self.page)], today="2026-12-01")
        finally:
            os.chdir(here)
        self.assertEqual(code, 0, out.getvalue())
        self.assertTrue((self.meas / "2026-12-01-gsc-prompts-2026-11.json").is_file())

    def test_trend_without_counts_says_so(self):
        code, out = self.run_main("trend")
        self.assertEqual(code, 0)
        self.assertIn("No monthly counts yet", out)


SECRET = "ya29.SECRET-TOKEN-VALUE"


def _rows(kind: str, n: int, start: int = 0) -> list[dict]:
    second = "https://acme.com/" if kind == "page" else "DESKTOP"
    return [{"keys": [f"query number {i}", second], "clicks": 0, "impressions": 1, "position": 1}
            for i in range(start, start + n)]


class FakeResponse:
    def __init__(self, payload: dict):
        self._data = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class PullTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self._tmp.name) / "gsc-prompts"
        self.calls: list[tuple[str, dict, str]] = []
        self._env = mock.patch.dict(os.environ, {}, clear=False)
        self._env.start()
        os.environ.pop("GSC_ACCESS_TOKEN", None)

    def tearDown(self):
        self._env.stop()
        self._tmp.cleanup()

    def fake_urlopen(self, pages: dict | None = None, error: Exception | None = None):
        """urlopen replacement: answers by dimension and startRow; records url, body and the Authorization header."""
        pages = pages or {}

        def opener(req, timeout=None):
            body = json.loads(req.data.decode("utf-8"))
            self.calls.append((req.full_url, body, req.get_header("Authorization")))
            if error:
                raise error
            kind = "page" if body["dimensions"][1] == "page" else "device"
            default = _rows(kind, 3)
            return FakeResponse({"rows": pages.get((kind, body["startRow"]), default if body["startRow"] == 0 else [])})
        return opener

    def run_pull(self, *extra, today="2026-12-04", opener=None, month="2026-11"):
        out = io.StringIO()
        args = ["pull", month, "--property", "sc-domain:acme.com", "--data-dir", str(self.folder), *extra]
        with mock.patch.object(gsc_prompts.urllib.request, "urlopen", opener or self.fake_urlopen()), \
                contextlib.redirect_stdout(out):
            code = gsc_prompts.main(args, today=today)
        return code, out.getvalue()

    def all_file_text(self) -> str:
        return "".join(p.read_text(encoding="utf-8") for p in self.folder.glob("*")) if self.folder.is_dir() else ""

    def test_paging_merges_pages_into_one_answer_count_can_read(self):
        n = gsc_prompts.ROW_LIMIT
        opener = self.fake_urlopen({("page", 0): _rows("page", n), ("page", n): _rows("page", 7, n)})
        code, out = self.run_pull("--token", "t", opener=opener)
        self.assertEqual(code, 0)
        page_calls = [c for c in self.calls if c[1]["dimensions"][1] == "page"]
        self.assertEqual([c[1]["startRow"] for c in page_calls], [0, n])
        saved = json.loads((self.folder / "2026-12-04-gsc-query-page-2026-11.json").read_text(encoding="utf-8"))
        self.assertEqual(len(saved["rows"]), n + 7)
        self.assertEqual(gsc_prompts.load_answer(self.folder / "2026-12-04-gsc-query-page-2026-11.json")[0], "page")
        self.assertIn(f"{n + 7} rows", out)

    def test_request_is_the_read_only_month_query(self):
        self.run_pull("--token", "t")
        url, body, _ = self.calls[0]
        self.assertEqual(url, "https://searchconsole.googleapis.com/webmasters/v3/sites/sc-domain%3Aacme.com/"
                              "searchAnalytics/query")
        self.assertEqual((body["startDate"], body["endDate"], body["type"], body["rowLimit"]),
                         ("2026-11-01", "2026-11-30", "web", 25000))
        self.assertEqual([c[1]["dimensions"] for c in self.calls], [["query", "page"], ["query", "device"]])

    def test_file_names_with_and_without_site_and_never_rewrite(self):
        self.run_pull("--token", "t")
        self.run_pull("--token", "t")
        self.run_pull("--token", "t", "--site", "acme.de")
        names = sorted(p.name for p in self.folder.glob("*.json"))
        self.assertEqual(names, [
            "2026-12-04-gsc-query-device-2026-11-2.json", "2026-12-04-gsc-query-device-2026-11.json",
            "2026-12-04-gsc-query-device-acme.de-2026-11.json", "2026-12-04-gsc-query-page-2026-11-2.json",
            "2026-12-04-gsc-query-page-2026-11.json", "2026-12-04-gsc-query-page-acme.de-2026-11.json"])

    def test_url_prefix_property_is_encoded(self):
        out = io.StringIO()
        with mock.patch.object(gsc_prompts.urllib.request, "urlopen", self.fake_urlopen()), \
                contextlib.redirect_stdout(out):
            gsc_prompts.main(["pull", "2026-11", "--property", "https://www.acme.com/", "--token", "t",
                              "--data-dir", str(self.folder)], today="2026-12-04")
        self.assertIn("/sites/https%3A%2F%2Fwww.acme.com%2F/", self.calls[0][0])

    def test_token_order_flag_then_env_then_gcloud(self):
        os.environ["GSC_ACCESS_TOKEN"] = "from-env"
        with mock.patch.object(gsc_prompts.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=0, stdout="from-gcloud\n")
            self.assertEqual(gsc_prompts.get_token("from-flag"), "from-flag")
            self.assertEqual(gsc_prompts.get_token(None), "from-env")
            run.assert_not_called()
            del os.environ["GSC_ACCESS_TOKEN"]
            self.assertEqual(gsc_prompts.get_token(None), "from-gcloud")
            self.assertEqual(run.call_args[0][0], ["gcloud", "auth", "application-default", "print-access-token"])

    def test_no_token_prints_login_line_and_exits_non_zero(self):
        with mock.patch.object(gsc_prompts.subprocess, "run", side_effect=FileNotFoundError):
            code, out = self.run_pull()
        self.assertEqual(code, 1)
        self.assertIn("gcloud auth application-default login --scopes=https://www.googleapis.com/auth/"
                      "webmasters.readonly,https://www.googleapis.com/auth/cloud-platform", out)
        self.assertEqual(self.calls, [])
        self.assertFalse(self.folder.exists())

    def test_incomplete_month_is_refused_before_any_call(self):
        for today in ("2026-11-30", "2026-12-01", "2026-12-03"):
            code, out = self.run_pull("--token", "t", today=today)
            self.assertEqual(code, 1, today)
            self.assertIn("not ready", out)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.run_pull("--token", "t", today="2026-12-04")[0], 0)

    def test_december_month_is_ready_on_4_january(self):
        self.assertEqual(self.run_pull("--token", "t", today="2027-01-03", month="2026-12")[0], 1)
        self.assertEqual(self.run_pull("--token", "t", today="2027-01-04", month="2026-12")[0], 0)

    def test_403_names_the_missing_access(self):
        body = io.BytesIO(json.dumps({"error": {"message": "User does not have sufficient permission"}}).encode())
        err = urllib.error.HTTPError("https://x", 403, "Forbidden", {}, body)
        code, out = self.run_pull("--token", "t", opener=self.fake_urlopen(error=err))
        self.assertEqual(code, 1)
        self.assertIn("403", out)
        self.assertIn("User does not have sufficient permission", out)
        self.assertIn("no access to this property for the logged-in account", out)
        self.assertEqual(out.strip().count("\n"), 0)  # one line
        self.assertFalse(self.folder.exists())

    def test_token_never_in_output_or_files(self):
        code, out = self.run_pull("--token", SECRET)
        self.assertEqual(code, 0)
        self.assertEqual(self.calls[0][2], f"Bearer {SECRET}")  # sent in the header only
        self.assertNotIn(SECRET, out + self.all_file_text())
        err = urllib.error.HTTPError("https://x", 401, "Unauthorized", {}, io.BytesIO(b"not json"))
        _, out = self.run_pull("--token", SECRET, opener=self.fake_urlopen(error=err))
        self.assertNotIn(SECRET, out)

    def test_empty_answer_saves_nothing(self):
        opener = self.fake_urlopen({("device", 0): []})
        code, out = self.run_pull("--token", "t", opener=opener)
        self.assertEqual(code, 1)
        self.assertFalse(self.folder.exists())

    def test_bad_property_is_refused(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = gsc_prompts.main(["pull", "2026-11", "--property", "acme.com", "--token", "t",
                                     "--data-dir", str(self.folder)], today="2026-12-04")
        self.assertEqual(code, 1)

    def test_pulled_files_count_without_a_cut_flag_when_merged(self):
        n = gsc_prompts.ROW_LIMIT
        opener = self.fake_urlopen({("page", 0): _rows("page", n), ("page", n): _rows("page", 7, n)})
        self.run_pull("--token", "t", opener=opener)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = gsc_prompts.main(["count", "2026-11", "--brand", "acme", "--data-dir", str(self.folder),
                                     str(self.folder / "2026-12-04-gsc-query-page-2026-11.json"),
                                     str(self.folder / "2026-12-04-gsc-query-device-2026-11.json")],
                                    today="2026-12-04")
        self.assertEqual(code, 0)
        self.assertNotIn("may be cut", out.getvalue())


if __name__ == "__main__":
    unittest.main()
