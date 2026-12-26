"""Browser handoff and evidence accounting. No network and no data from real issues."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import TestCase

ROOT = Path(__file__).resolve().parents[1] / "curated-news-briefing"
sys.path.insert(0, str(ROOT / "scripts"))
import check
import collect as c
import official

S = "2025-02-01T10:00:00+08:00"
E = "2025-02-02T10:00:00+08:00"
BEFORE = "2025-02-01T01:59:59Z"
OLD = "2025-01-30"
START, END = map(c.parse_time, (S, E))
TAG = "https://github.com/openai/codex/releases/tag/"


def make(only=("codex",), omit=(), quick=False):
    run = c.collect(START, END, only=[], quick=quick)
    run["native"] = c.native_routes(quick, only, omit)
    run["official"] = official.plan(run["native"], c.NATIVE)
    run["metrics"]["official_required"] = len(run["official"])
    return run


def rec(
    tag="v2.0", when=BEFORE, note="release 页面显示的发布时间", key="O01", url=None
):
    return "|".join([key, when, url or TAG + tag, note])


def event(tag="v2.0", when=S, title="软件发布"):
    return "|".join(("A", "code", title, when, TAG + tag, "=", "发行说明新增接口"))


class Handoff(TestCase):
    def test_full_quick_and_restricted_scope(self):
        full = make(None)
        self.assertEqual(len(full["official"]), 11)
        self.assertEqual(
            [v["source"] for v in make(None, quick=True)["official"]],
            ["github-blog", "vllm"],
        )
        self.assertEqual(
            [
                v["source"]
                for v in make(["qbit", "codex", "agents"], ["codex"])["official"]
            ],
            ["agents"],
        )
        self.assertEqual(make(["qbit"])["official"], [])
        self.assertEqual(official.instructions(make(["qbit"])["official"], S, E), [])
        batches = [
            x for x in official.instructions(full["official"], S, E) if " 批" in x
        ]
        self.assertEqual(len(batches), 3)

    def test_previous_one_of_eleven_cannot_pass(self):
        r = check.audit(
            make(None),
            rec(key="O03", url="https://github.com/vllm-project/vllm/releases/tag/v3"),
        )
        self.assertEqual((r["official"]["opened"], r["official"]["covered"]), (1, 1))
        self.assertEqual(len(r["official"]["missing"]), 10)
        self.assertTrue(r["errors"])

    def test_within_window_release_only_does_not_prove_full_list(self):
        r = check.official_review(make(), rec(when=S))
        self.assertEqual((r["opened"], r["covered"]), (1, 0))
        self.assertEqual(r["sources"][0]["state"], "partial")
        self.assertEqual(r["gaps"], ["O01"])

    def test_before_window_anchor_and_direct_event_are_separate(self):
        rows = "\n".join([rec("v2.0", S), rec("v1.9"), event()])
        r = check.audit(make(), rows)
        self.assertFalse(r["errors"])
        self.assertEqual((r["news"], r["official"]["covered"], r["checked"]), (1, 1, 1))

    def test_blocked_and_missing_are_not_covered(self):
        r = check.official_review(
            make(["hf-blog", "github-blog"]),
            "O01|-|-|受限 站点暂不可访问\nO02|-|-|未查 时间不足",
        )
        self.assertEqual((r["opened"], r["covered"]), (0, 0))
        self.assertEqual((r["blocked"], r["missing"]), (["O01"], ["O02"]))

    def test_unresolved_time_and_partial_date(self):
        for t in ("-", "2025-02-01", "2025-02-02@Asia/Shanghai"):
            r = check.official_review(make(), rec(when=t) + "\n" + rec("v1.0", OLD))
            self.assertEqual(r["sources"][0]["state"], "uncertain")
            self.assertEqual(r["covered"], 0)
            self.assertEqual(r["window_items"], [])

    def test_no_replacing_source_proof_with_search_or_other_project(self):
        for improper in (
            "https://github.com/openai/codex/releases",
            "https://github.com/openai/codex/releases.atom",
            "https://api.github.com/repos/openai/codex/releases?per_page=2",
            "https://github.com/openai/codex/commit/abc",
            "https://github.com/openai/other/releases/tag/v1",
            "https://github.com/openai/codex/releases/tag/../",
            "https://github.com/openai/codex/releases/tag/%2E%2E/a",
            "https://github.com/openai/codex/releases/tag/v2?token=ignored",
            "https://github.com.other.example/openai/codex/releases/tag/a",
            "https://user@github.com/openai/codex/releases/tag/v2.0",
            "https://www.google.com/search?q=codex",
        ):
            with self.subTest(url=improper):
                r = check.official_review(make(), rec(url=improper))
                self.assertEqual(r["opened"], 0)
                self.assertTrue(r["errors"])

    def test_blog_specific_paths_and_conflicts(self):
        run = make(["github-blog", "hf-blog"])
        a = "https://blog.github.com/changelog/2025-01-30-tools/"
        b = "https://huggingface.co/blog/research-lab/original"
        good = (
            rec(url=a, when=OLD, note="Tools 发布说明")
            + "\n"
            + rec(url=b, when=OLD, key="O02", note="Research lab 发布文章")
        )
        self.assertEqual(check.official_review(run, good)["covered"], 2)
        for bad in [
            good.replace("2025-01-30-tools", "2024-01-30-tools"),
            good.replace(b, "https://huggingface.co/blog/community"),
            good.replace(b, "https://huggingface.co/blog/feed.xml"),
        ]:
            self.assertTrue(check.official_review(run, bad)["errors"])

    def test_preview_and_release_not_conflated(self):
        for tag in (
            "v1.0rc2",
            "app-3.0-alpha.5",
            "v7-preview",
            "v2-beta-3",
            "0.0-nightly",
        ):
            data = rec(tag, S) + "\n" + rec("v1.0", OLD)
            audit = check.audit(make(), data)
            self.assertEqual(audit["official"]["previews"], 1)
            self.assertFalse(audit["errors"])
            self.assertEqual(audit["news"], 0)
            ruled = check.audit(make(), data + "\n" + event(tag, S, "发布正式版"))
            self.assertTrue(ruled["errors"])
            self.assertEqual(ruled["news"], 0)
        self.assertEqual(
            check.official_review(make(), rec("v1.2", S, "prerelease=true release"))[
                "previews"
            ],
            1,
        )

    def test_duplicate_rows_and_blanket_claims(self):
        for data in (
            rec() + "\n" + rec(),
            rec(note="已查无更新"),
            "O01|-|-|已查无更新",
            "O01|done",
            rec(note="仅据 updated 字段"),
            rec(key="O08"),
            rec(when="2025-02-01T10:00:00"),
        ):
            self.assertTrue(check.official_review(make(), data)["errors"])

    def test_boundary_semantics(self):
        for t, expected in [
            (S, "within"),
            (E, "after"),
            (BEFORE, "before"),
            ("2025-02-01", "boundary"),
            ("2025-02-02T01:59:59Z", "within"),
            (OLD, "before"),
        ]:
            self.assertEqual(official.classify(t, START, END), expected)
        self.assertEqual(
            official.classify(
                "2025-02-01@UTC",
                c.parse_time("2025-02-01T00:00:00Z"),
                c.parse_time("2025-02-02T00:00:00Z"),
            ),
            "within",
        )

    def test_stable_window_item_needs_disposition(self):
        r = rec("v2.0", S) + "\n" + rec("v1.9", OLD)
        self.assertTrue(check.audit(make(), r)["errors"])
        skip = check.audit(make(), r.replace("v2.0|", "v2.0|排除 仅文案和拼写修订 "))
        self.assertFalse(skip["errors"])
        self.assertEqual(skip["in_window"], 0)

    def test_wrong_event_time_does_not_pass(self):
        r = rec("v2.0", S) + "\n" + rec("v1.9", OLD)
        for event_row in [event("v1.9"), event(when="2025-02-01T11:00:00+08:00")]:
            rejected = check.audit(make(), r + "\n" + event_row)
            self.assertTrue(rejected["errors"])
            self.assertEqual(rejected["news"], 0)

    def test_cannot_silently_drop_entrances(self):
        tampered = make(None)
        tampered["official"].pop()
        with self.assertRaises(ValueError):
            check.official_review(tampered, rec())

    def test_cli_in_muse_mode_keeps_shell_off_these_hosts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "r"
            cmd = [
                sys.executable,
                "-B",
                str(ROOT / "scripts/collect.py"),
                "--muse",
                "--only",
                "codex",
                "--out",
                str(root),
                "--start",
                S,
                "--end",
                E,
            ]
            p = subprocess.run(cmd, capture_output=True, check=False)
            self.assertEqual(p.returncode, 0, p.stderr)
            cfg = json.loads((root / "run.json").read_text())
            self.assertEqual(cfg["metrics"]["sources"], 0)
            self.assertEqual(cfg["metrics"]["official_required"], 1)
            self.assertIn("openai/codex", (root / "official-plan.txt").read_text())
            ledger = root / "events.txt"
            cmd = [
                sys.executable,
                "-B",
                str(ROOT / "scripts/check.py"),
                str(root / "run.json"),
                str(ledger),
                "--official-only",
            ]
            for row, code in [
                ("", 1),
                ("O01|-|-|受限 原站超时", 2),
                (rec(when=S), 2),
                (rec(), 0),
            ]:
                ledger.write_text(row)
                p = subprocess.run(cmd, capture_output=True, check=False)
                self.assertEqual(p.returncode, code, p.stderr)
