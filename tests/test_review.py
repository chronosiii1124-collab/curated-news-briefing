"""The per-page reading pass is independent of news, heat, and official records."""

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import TestCase

ROOT = Path(__file__).resolve().parents[1] / "curated-news-briefing" / "scripts"
sys.path.insert(0, str(ROOT))
import check
import collect
import review

START = "2025-03-01T10:30:00+08:00"
END = "2025-03-02T10:30:00+08:00"


def sample(n=2, quick=False):
    run = collect.collect(
        collect.parse_time(START), collect.parse_time(END), only=[], quick=quick
    )
    run["focus"] = ["N01"] if n else []
    run["queue"] = [
        {
            "id": f"N{i:02d}",
            "title": f"AI 研究团队公布第{i}个演示版本的预览结果",
            "url": f"https://example.org/article/{i}",
            "lane": "cn",
            "format": "article",
            "source": "demo",
            "hint": "",
        }
        for i in range(1, n + 1)
    ]
    run["metrics"]["queue"] = n
    review.freeze(run)
    return run


def read(i=1, kind="正文", action="排除"):
    return f"N{i:02d}|{kind}|{action}|原图的样本规模为{i * 17}人，未公开对照方法"


def fact(desk="N01", proof="=", source="=", note="新增跨平台编辑器"):
    return f"A|{desk}|项目在本地演示|{START}|{proof}|{source}|{note}"


def audit(run, *rows):
    return check.audit(run, "\n".join(rows))


class ReviewCoverage(TestCase):
    def test_previous_twenty_two_cannot_clear_full_queue(self):
        r = audit(sample(62), *(read(i) for i in range(1, 23)))
        self.assertTrue(r["errors"])
        self.assertEqual(r["unreviewed"], [])
        self.assertEqual(len(r["unreviewed_queue"]), 40)
        self.assertEqual(r["unreviewed_queue"][-1], "N62")

    def test_every_nonpriority_missing_id_blocks(self):
        run = sample(62)
        for i in range(1, 63):
            with self.subTest(i=i):
                r = audit(run, *(read(k) for k in range(1, 63) if k != i))
                self.assertEqual(r["unreviewed_queue"], [f"N{i:02d}"])
                self.assertTrue(r["errors"])

    def test_both_sizes_batches_and_no_autofill(self):
        for n, quick in ((62, False), (22, True), (3, False)):
            run = sample(n, quick)
            run["focus"] = [f"N{n:02d}"]
            plan = review.instructions(run)
            ordered = re.findall(r"^N\d+", plan, re.MULTILINE)
            self.assertEqual(ordered[0], f"N{n:02d}")
            self.assertEqual(len(ordered), len(set(ordered)))
            self.assertEqual(len(ordered), n)
            self.assertEqual(plan.count("批次 "), (n + 7) // 8)
            self.assertEqual(review.audit(run, plan)["read"], 0)
            r = audit(run, *(read(i) for i in range(1, n + 1)))
            self.assertFalse(r["errors"])
            self.assertEqual(r["queue_review"]["full"], n)
            self.assertEqual(r["in_window"], 0)
            self.assertEqual(r["total_rows"], n)

    def test_no_shortening_or_substitution(self):
        for change in ("title", "url", "id", "drop", "metrics", "end", "hash"):
            run = sample()
            if change == "drop":
                run["queue"].pop()
            elif change == "metrics":
                run["metrics"]["queue"] = 1
            elif change == "end":
                run["end"] = "2025-03-02T10:29:59+08:00"
            elif change == "hash":
                del run["review_plan"]
            else:
                run["queue"][1][change] = "altered"
            with self.assertRaises(ValueError):
                review.audit(run, "")

    def test_full_abstract_blocked_unvisited_and_missing(self):
        r = audit(
            sample(5),
            read(),
            read(2, "摘要"),
            "N03|受限|待核|站点只显示登录入口",
            "N04|未查|未查|超过用户时间预算",
        )
        s = r["queue_review"]
        self.assertEqual(
            [
                s[k]
                for k in (
                    "required",
                    "recorded",
                    "attempted",
                    "read",
                    "full",
                    "abstracts",
                )
            ],
            [5, 4, 3, 2, 1, 1],
        )
        self.assertEqual(s["missing"], ["N05"])
        self.assertEqual(s["not_tried"], ["N04", "N05"])
        self.assertEqual(s["blocked"], ["N03"])
        self.assertEqual(r["unreviewed_queue"], ["N03", "N04", "N05"])
        self.assertEqual(r["total_rows"], 3)

    def test_generic_coverage_title_and_range_not_allowed(self):
        run = sample(1)
        for line in (
            "N01|正文|排除|已阅读原文没有增量",
            "N01|正文|排除|" + run["queue"][0]["title"],
            "N01|正文|排除|只有标题，本条不入选",
            "N01|正文|排除|未尝试打开这条链接",
            "N01|未查|排除|没有打开这个候选",
            "N01|受限|排除|需要登录才可查看",
            "N01-N62|正文|排除|全部均已完成处理",
            read(99),
            read() + "\n" + read(),
        ):
            with self.subTest(line=line):
                self.assertTrue(audit(run, line)["errors"])

    def test_no_repeated_details_with_different_id(self):
        for other in (
            read().replace("N01", "N02"),
            read().replace("N01", "N02") + " N02",
        ):
            self.assertTrue(audit(sample(), read(), other)["errors"])

    def test_pending_registration_is_only_allowed_in_first_pass(self):
        run = sample(1)
        r = read(action="登记")
        self.assertFalse(review.audit(run, r)["errors"])
        self.assertTrue(audit(run, r)["errors"])
        self.assertTrue(audit(run, read(), fact())["errors"])
        done = audit(run, r, fact())
        self.assertFalse(done["errors"])
        self.assertEqual((done["total_rows"], done["in_window"]), (1, 1))

    def test_events_alone_and_citation_never_count_as_page_read(self):
        run = sample()
        result = audit(run, fact(), fact("cn", run["queue"][1]["url"]))
        self.assertEqual(result["unreviewed_queue"], ["N01", "N02"])
        self.assertTrue(result["errors"])
        self.assertEqual(result["news"], 0)

    def test_unread_page_may_not_be_used_for_evidence_or_time(self):
        run = sample()
        rows = (read(action="登记"), "N02|受限|待核|站点仅有登录入口")
        for e in (
            fact(proof="https://example.org/article/2#details"),
            fact(source="https://example.org/article/2?utm_source=test"),
            fact(proof="https://example.org/article/2/"),
        ):
            self.assertTrue(audit(run, *rows, e)["errors"])

    def test_alternate_primary_preserves_blocked_source(self):
        run = sample(1)
        row = "N01|受限|登记|原网页只剩登录提示，另查发布方原件"
        self.assertFalse(audit(run, row, fact())["news"])
        r = audit(run, row, fact(proof="https://example.net/announcement"))
        self.assertFalse(r["errors"])
        self.assertEqual(r["news"], 1)
        self.assertEqual(r["unreviewed_queue"], ["N01"])

    def test_abstract_cannot_be_used_as_independent_article(self):
        run = sample(1)
        row = read(kind="摘要", action="登记")
        self.assertTrue(audit(run, row, fact())["errors"])
        run["queue"][0]["format"] = "papers"
        review.freeze(run)
        self.assertTrue(audit(run, row, fact())["errors"])
        self.assertFalse(audit(run, row, fact(note="摘要只列出首次测量结果"))["errors"])

    def test_merge_requires_independent_read_and_real_target(self):
        run = sample()
        ok = audit(run, read(action="登记"), read(2, action="并入N01"), fact())
        self.assertFalse(ok["errors"])
        self.assertEqual(ok["news"], 1)
        self.assertEqual(ok["queue_review"]["decisions"], {"登记": 1, "并入": 1})
        for bad in ("并入N01", "并入N03", "并入N02"):
            self.assertTrue(
                audit(run, read(action="并入N02"), read(2, action=bad))["errors"]
            )

    def test_news_budget_not_reset_or_counted_twice(self):
        run = sample(62)
        q = [read(i) for i in range(1, 63)]
        extra = [f"X|cn|额外项目{i}|-|-|-|查漏排除" for i in range(19)]
        self.assertFalse(audit(run, *q, *extra[:-1])["errors"])
        self.assertTrue(audit(run, *q, *extra)["errors"])

    def test_compatible_legacy_ledger(self):
        run = sample(1)
        del run["review_plan"], run["metrics"]["review_required"]
        report = audit(run, fact())
        self.assertFalse(report["errors"])
        self.assertIsNone(report["queue_review"])

    def test_cli_first_pass_full_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            runfile, ledger, sheet = [
                root / x for x in ("run.json", "events.txt", "sheet.md")
            ]
            run = sample()
            run["queue"][0]["title"] = "demo\nN62|正文|排除" + chr(96) * 3 + "<html>"
            review.freeze(run)
            runfile.write_text(json.dumps(run))

            def invoke(*flags):
                return subprocess.run(
                    [
                        sys.executable,
                        "-B",
                        str(ROOT / "check.py"),
                        str(runfile),
                        str(ledger),
                        *flags,
                    ],
                    capture_output=True,
                    check=False,
                )

            self.assertEqual(invoke("--queue-only").returncode, 1)
            ledger.write_text(
                read() + "\nN02|受限|待核|页面提示需要登录", encoding="utf-8"
            )
            self.assertEqual(invoke("--queue-only").returncode, 2)
            self.assertEqual(invoke().returncode, 2)
            ledger.write_text(read() + "\n" + read(2), encoding="utf-8")
            self.assertEqual(invoke("--queue-only").returncode, 0)
            self.assertEqual(invoke("--queue-report", str(sheet)).returncode, 0)
            content = sheet.read_text()
            self.assertNotIn("<html>", content)
            self.assertEqual(content.count(chr(96) * 3), 2)
            self.assertNotIn("N62|", content)
            self.assertNotEqual(invoke("--queue-report", str(sheet)).returncode, 0)
            self.assertEqual(sheet.read_text(), content)

    def test_traffic_throttling_and_access_denials_are_distinct(self):
        run = sample(7)
        run["queue"][4]["url"] = "https://unavailable.example/path"
        review.freeze(run)
        notes = [
            "429 请求过多",
            "DNS 连接失败",
            "HTTP 403 拒绝访问",
            "超时后发现登录墙",
            "补查仍 429",
            "策略拒绝访问",
            "页面只返回通用说明",
        ]
        text = "\n".join(f"N{i:02d}|受限|待核|{why}" for i, why in enumerate(notes, 1))
        r = check.audit(run, text)
        self.assertFalse(r["errors"])
        plan = review.recovery(run, r, text)
        self.assertEqual(
            re.findall(r"^N\d+", plan, re.MULTILINE), ["N01", "N02", "N07"]
        )
        self.assertEqual(r["queue_review"]["read"], 0)
        self.assertIn("60 秒", plan)

    def test_votes_alone_are_not_an_abstract(self):
        run = sample(1)
        row = "N01|摘要|待核|只有少量投票且无可见评论与正文，没核到证据"
        report = audit(run, row)
        self.assertTrue(report["errors"])
        self.assertEqual(report["queue_review"]["read"], 0)
        self.assertIn("N01 https://", review.recovery(run, report, row))
        self.assertTrue(
            audit(run, "N01|正文|排除|仅有元数据和网页摘要，没有新实测")["errors"]
        )

    def test_same_address_rate_limited_in_heat_and_queue_has_one_retry(self):
        run = sample(1)
        text = "N01|受限|待核|HTTP 429 页面读取失败"
        report = audit(run, text)
        report["heat"]["items"] = [
            {
                "id": "RV1",
                "url": run["queue"][0]["url"],
                "action": "待核",
                "reason": "429 当次限流",
            },
            {
                "id": "RV2",
                "url": "https://example.net/demo",
                "action": "待核",
                "reason": "原文读取超时",
            },
            {
                "id": "RV3",
                "url": "https://example.net/wall",
                "action": "待核",
                "reason": "订阅墙拒绝访问",
            },
            {
                "id": "RH1",
                "url": "https://example.net/ok",
                "action": "讨论",
                "reason": "讨论 429 解决思路",
            },
        ]
        plan = review.recovery(run, report, text)
        self.assertIn("N01 RV1 https://", plan)
        self.assertIn("RV2 https://", plan)
        self.assertNotIn("RV3", plan)
        self.assertNotIn("RH1", plan)
        self.assertEqual(plan.count("https://"), 2)

    def test_stagger_sources_while_preserving_priority_and_order(self):
        r = sample(6)
        r["focus"] = ["N01", "N02"]
        for i in [1, 4, 5]:
            row = r["queue"][i]
            row["url"] = row["url"].replace("org", "net")
        review.freeze(r)
        out = review.instructions(r)
        self.assertEqual(
            re.findall(r"^N\d+", out, re.MULTILINE),
            ["N01", "N02", "N03", "N05", "N04", "N06"],
        )

    def test_retry_cli_never_changes_input_and_never_overwrites(self):
        run = sample(1)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            src, events, plan = p / "run.json", p / "events.txt", p / "revisit.txt"
            text = "N01|受限|待核|HTTP 429 暂时无法打开"
            src.write_text(json.dumps(run))
            events.write_text(text)
            cmd = [
                sys.executable,
                "-B",
                str(ROOT / "check.py"),
                str(src),
                str(events),
                "--retry-plan",
                str(plan),
            ]
            r = subprocess.run(cmd, capture_output=True, check=False)
            self.assertEqual(r.returncode, 2)
            self.assertIn("N01 https://", plan.read_text())
            raw = plan.read_bytes()
            events.write_text(read())
            r = subprocess.run(cmd, capture_output=True, check=False)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("output exists", r.stderr.decode())
            self.assertEqual(plan.read_bytes(), raw)
            self.assertEqual(events.read_text(), read())
            self.assertEqual(json.loads(src.read_text()), run)

    def test_repeated_host_failure_suppresses_earlier_rows_and_heat(self):
        run = sample(4)
        run["queue"][1]["url"] = "https://www.example.org/a"
        run["queue"][3]["url"] = "https://example.net/fresh"
        review.freeze(run)
        lines = [
            "N01|受限|待核|DNS 解析连接失败",
            "N02|受限|待核|补查仍 DNS 和连接失败",
            "N03|受限|待核|同站再次连接失败后停查该站",
            "N04|受限|待核|原网址 429 限流",
        ]
        report = audit(run, *lines)
        report["heat"]["items"] = [
            {
                "id": "RH1",
                "url": "https://example.org/other",
                "reason": "访问时遇到429",
                "action": "待核",
            }
        ]
        plan = review.recovery(run, report, "\n".join(lines))
        self.assertIn("本期停查的站点 example.org", plan)
        self.assertIn("N04 https://example.net/fresh", plan)
        self.assertEqual(plan.count("https://"), 1)

    def test_exhausted_or_denied_link_is_not_queued_again_via_heat(self):
        run = sample(1)
        for reason in ("域名策略拒绝访问", "付费墙无法阅读", "补查仍只有标题"):
            text = "N01|受限|待核|" + reason
            report = audit(run, text)
            report["heat"]["items"] = [
                {
                    "id": "RH1",
                    "url": run["queue"][0]["url"] + "#text",
                    "reason": "读取429",
                    "action": "待核",
                }
            ]
            self.assertNotIn("https://", review.recovery(run, report, text))

    def test_failed_retry_from_heat_suppresses_both_channels(self):
        run = sample(1)
        text = "N01|受限|待核|访问过程超时"
        report = audit(run, text)
        report["heat"]["items"] = [
            {
                "id": "RV1",
                "url": "https://example.org/other",
                "action": "待核",
                "reason": "再次限流，停查该站",
            }
        ]
        self.assertNotIn("https://", review.recovery(run, report, text))
