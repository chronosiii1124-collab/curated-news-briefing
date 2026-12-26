"""Offline tests. No live accounts, no requests, no real run history."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from datetime import timedelta
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1] / "curated-news-briefing"
sys.path.insert(0, str(ROOT / "scripts"))
import check
import collect as c
import pages

S = "2026-02-01T00:00:00+08:00"
E = "2026-02-02T00:00:00+08:00"
START, END = c.parse_time(S), c.parse_time(E)
URL = "https://example.org/news/a"


def rss(entries):
    return (
        "<rss><channel>"
        + "".join(
            f"<item><title>{t}</title><link>{u}</link><pubDate>{d}</pubDate></item>"
            for t, u, d in entries
        )
        + "</channel></rss>"
    ).encode()


def stub(data):
    def fake(url, deadline):
        return data

    return fake


def atom(ts=S, field="published", url=URL, title="AI model data"):
    return f'<entry><title>{title}</title><link href="{url}"/><{field}>{ts}</{field}></entry>'


def as_feed(*rows):
    return ("<feed>" + "".join(rows) + "</feed>").encode()


def simple_run():
    return c.collect(
        START, END, only=["qbit"], fetch=stub(rss([("AI 公开实测", URL, S)]))
    )


def row(
    level="A",
    desk="cn",
    title="应用上线",
    when=S,
    proof=URL,
    source="=",
    note="作者亲自演示一次操作",
):
    return "|".join([level, desk, title, when, proof, source, note])


def offline():
    return c.collect(START, END, only=[], fetch=stub(b""))


class Feeds(TestCase):
    def test_zone_and_precision(self):
        self.assertEqual(c.parse_time("Sat, 31 Jan 2026 16:00:00 GMT"), START)
        self.assertEqual(c.parse_time("2026-01-31T16:00:00.0000000Z"), START)
        self.assertIsNone(c.parse_time("2026-02-01"))
        self.assertIsNone(c.parse_time("2026-02-01T15:00:00"))
        self.assertIsNone(c.parse_time("garbage"))

    def test_bounds_and_undated(self):
        src = rss(
            [
                ("AI before", URL + "0", "2026-01-31T15:59:59Z"),
                ("AI included", URL, S),
                ("AI cutoff", URL + "2", E),
                ("AI unknown", URL + "3", "?"),
            ]
        )
        r = c.collect(START, END, only=["qbit"], fetch=stub(src))
        self.assertEqual(r["metrics"]["raw_in_window"], 1)
        self.assertEqual(r["sources"][0]["unknown_time"], 1)
        self.assertEqual(r["sources"][0]["later"], 1)
        self.assertEqual(r["queue"][0]["url"], URL)
        self.assertNotIn("AI cutoff", c.digest(r, ZoneInfo("Asia/Shanghai")))

    def test_distinct_url_and_event_counts(self):
        result = c.collect(
            START,
            END,
            only=["qbit", "ithome"],
            fetch=stub(
                rss(
                    [
                        ("AI 开源", URL + "?utm_source=a", S),
                        ("AI 重复", URL, S),
                        ("AI 开源", URL + "?id=1", S),
                    ]
                )
            ),
        )
        m = result["metrics"]
        self.assertEqual((m["raw_in_window"], m["unique_urls"]), (6, 2))
        self.assertEqual(m["queue"] + m["outside_queue"], 2)
        a = next(x for x in result["queue"] + result["overflow"] if x["url"] == URL)
        self.assertEqual(len(a["origins"]), 4)
        self.assertIn("同秒批量", a["hint"])

    def test_reprints_retained_for_crosschecking(self):
        r = c.collect(
            START,
            END,
            only=["qbit"],
            fetch=stub(rss([("AI 头条", URL, S), ("AI 头条", URL + "2", S)])),
        )
        self.assertEqual(len(r["queue"]), 1)
        self.assertEqual(len(r["overflow"]), 1)

    def test_untrusted_xml_and_unsafe_url(self):
        for payload in [
            b"<!DOCTYPE x><rss/>",
            b'<!ENTITY x "x"><rss/>',
            b"<html>verify user</html>",
            b"\x00<rss/>",
        ]:
            self.assertRaises(ValueError, c.parse_xml, payload, "rss", URL)
        for url in (
            "file:///temp/x",
            "javascript:alert(1)",
            "https://user:pw@example.org",
            "https://host:99/a",
            "https://good.com/\nq",
        ):
            self.assertFalse(c.canonical(url))
        self.assertEqual(
            c.canonical("https://EXAMPLE.ORG/x?v=a&utm_medium=email&foo=b#t"),
            "https://example.org/x?v=a&foo=b#t",
        )

    def test_unknown_source_rejected_before_network(self):
        def no(*a):
            self.fail("network")

        self.assertRaises(ValueError, c.collect, START, END, only=["invalid"], fetch=no)
        self.assertRaises(ValueError, c.collect, END, START, fetch=no)
        self.assertRaises(
            ValueError, c.collect, START, END + timedelta(days=31), fetch=no
        )

    def test_approved_source_only_with_backup(self):
        calls = []

        def fetch(url, deadline):
            calls.append(url)
            return rss([("AI coming", URL, S)])

        result = c.collect(
            START, END, only=["qbit", "tmtpost"], omit=["qbit"], fetch=fetch
        )
        self.assertEqual(calls, [c.SOURCES["tmtpost"][4]])
        self.assertEqual(result["metrics"]["extra_urls"], 1)
        self.assertEqual(result["metrics"]["extra_in_queue"], 1)
        self.assertEqual(result["queue"][0]["pass"], 2)

    def test_failure_triggers_fallback(self):
        def fetch(url, deadline):
            if url == c.SOURCES["qbit"][4]:
                raise TimeoutError("private")
            return rss([("AI 独立补查", URL, S)])

        with (
            patch.object(c, "BASE", [c.SOURCES["qbit"]]),
            patch.object(c, "EXTRA", [c.SOURCES["tmtpost"]]),
        ):
            r = c.collect(START, END, fetch=fetch)
        self.assertEqual(r["metrics"]["ok"], 1)
        self.assertEqual(r["sources"][0]["status"], "failed")
        self.assertEqual(r["metrics"]["extra_urls"], 1)
        self.assertNotIn("private", json.dumps(r))

    def test_repository_rcs_are_not_stable(self):
        base = "https://github.com/org/tool/releases/tag/"
        data = as_feed(
            *[
                atom(S, "updated", base + v)
                for v in [
                    "v1.0.0",
                    "v1.0.0rc1",
                    "v1.0-beta.3",
                    "v2.0-alpha.1",
                    "v1.1-dev1",
                ]
            ]
        )
        items = c.parse_xml(data, "repo", "https://github.com/org/tool/releases.atom")
        self.assertEqual([i["title"] for i in items], ["org/tool v1.0.0"])
        self.assertIn("索引", items[0]["hint"])

    def test_post_published_before_update(self):
        a = atom(S, url="https://www.v2ex.com/t/555#reply2").replace(
            "</entry>", f"<updated>{E}</updated></entry>"
        )
        r = c.parse_xml(as_feed(a), "author", URL)
        self.assertEqual(r[0]["stamp"], START)
        self.assertEqual(r[0]["url"], "https://www.v2ex.com/t/555")
        upd = c.parse_xml(as_feed(atom(S, "updated")), "atom", URL)[0]
        self.assertIn("仅更新时间", upd["hint"])

    def test_show_discussion_source(self):
        doc = (
            "<rss><item><title>Show HN: AI tool</title><link>https://example.org/x</link><comments>https://news.ycombinator.com/item?id=23</comments><pubDate>"
            + S
            + "</pubDate></item></rss>"
        )
        r = c.parse_xml(doc.encode(), "show", URL)[0]
        self.assertEqual(r["url"], "https://news.ycombinator.com/item?id=23")
        self.assertEqual(r["extra"], "https://example.org/x")

    def test_desk_covers_missing_time_and_no_fake_date(self):
        desk = f'<li><div data-ot="{S}"><a class="title" title="AI 上线" href="https://www.ithome.com/1/123/456.htm"></a></div></li>'
        rs = c.parse(desk.encode(), c.SOURCES["it-desk"])
        self.assertEqual(rs[0]["stamp"], START)
        agg = '<a aria-label="阅读文章: 重大更新" href="/news/1234">数小时前</a>'
        log, items = c.inspect_source(
            c.SOURCES["aibase"], START, END, time.monotonic() + 5, stub(agg.encode())
        )
        self.assertEqual(items, [])
        self.assertEqual(log["undated"][0]["title"], "重大更新")
        self.assertEqual(log["window"], 0)

    def test_many_papers_cannot_erase_new_model(self):
        def fetch(u, deadline):
            if "openrouter" in u:
                return json.dumps(
                    {"data": [{"id": "org/new", "created": int(START.timestamp())}]}
                ).encode()
            return rss([(f"Benchmark {i}", URL + str(i), S) for i in range(150)])

        r = c.collect(START, END, only=["papers", "catalog"], fetch=fetch)
        self.assertTrue(any(x["source"] == "catalog" for x in r["queue"]))
        self.assertLessEqual(r["queue_counts"]["research"], 6)
        self.assertEqual(r["metrics"]["unique_urls"], 151)
        self.assertEqual(r["queue"][0]["format"], "models")

    def test_episode_diversity_and_time(self):
        obj = {
            "results": [
                dict(
                    collectionName="AI " + ("A" if i < 9 else "B"),
                    collectionId=1 if i < 9 else 2,
                    trackId=i,
                    trackName="AI interview " + str(i),
                    releaseDate=S,
                    trackTimeMillis=89000,
                    trackViewUrl="https://podcasts.apple.com/cn/podcast/id1?i="
                    + str(i),
                )
                for i in range(1, 12)
            ]
        }
        r = c.collect(START, END, only=["pod-cn"], fetch=stub(json.dumps(obj).encode()))
        self.assertEqual(len(r["queue"]), 2)
        self.assertTrue(all("89 秒" in x["hint"] for x in r["queue"]))

    def test_quick_does_not_expand(self):
        seen = []

        def fake(url, deadline):
            seen.append(url)
            return rss([])

        r = c.collect(START, END, quick=True, fetch=fake)
        self.assertTrue(r["quick"])
        self.assertLessEqual(len(seen), len(c.QUICK))
        self.assertTrue(all(x["phase"] == 1 for x in r["sources"]))


class Reading(TestCase):
    def test_metadata_date_and_clues(self):
        r = {
            "source": "qbit",
            "format": "rss",
            "time": S,
            "url": "https://www.qbitai.com/2026/02/128.html",
        }
        doc = (
            '<title>测试</title><meta name="author" content="编辑部">'
            '<script type="application/ld+json">{"@type":"NewsArticle","datePublished":"2026-01-27T02:00:00+08:00"}</script>'
            '<script>我们实测虚假</script><p>我试了两次测试版本</p><a href="https://github.com/demo/tool">工程</a>'
        )
        calls = []

        def fetch(url, deadline):
            calls.append(url)
            return doc.encode()

        details = pages.scan(
            [r], 1, fetch, c.canonical, c.clean, c.parse_time, START, END
        )
        self.assertEqual(details["page_metadata"], 1)
        self.assertIn("窗外", r["page"]["flag"])
        self.assertNotIn("虚假", json.dumps(r, ensure_ascii=False))
        self.assertEqual(calls, [r["url"]])
        self.assertEqual(r["page"]["links"], ["https://github.com/demo/tool"])

    def test_challenge_page_not_accepted(self):
        r = {
            "source": "qbit",
            "format": "rss",
            "time": S,
            "url": "https://www.qbitai.com/2026/02/128.html",
        }
        pages.scan(
            [r],
            1,
            stub(b"<title>Just a moment...</title>"),
            c.canonical,
            c.clean,
            c.parse_time,
            START,
            END,
        )
        self.assertEqual(r["page"]["status"], "unreadable")

    def test_not_following_unknown_articles(self):
        for u in (
            "https://example.org/a",
            "https://www.qbitai.com/2026/02/123.html?redirect=1",
            "http://www.qbitai.com/2026/02/123.html",
            "https://www.qbitai.com/2026/02/1/../index.html",
        ):
            self.assertFalse(pages.eligible({"source": "qbit", "url": u}))
        self.assertFalse(
            pages.eligible({"source": "hn", "url": "https://example.org/a"})
        )
        self.assertTrue(
            pages.eligible(
                {"source": "hn-show", "url": "https://news.ycombinator.com/item?id=12"}
            )
        )


class Verification(TestCase):
    def test_half_open(self):
        self.assertTrue(check.in_window(S, START, END))
        self.assertFalse(check.in_window(E, START, END))
        self.assertFalse(check.in_window("2026-01-31T15:59:59Z", START, END))
        self.assertRaises(ValueError, check.in_window, "2026-02-01", START, END)

    def test_date_only_and_daylight_saving(self):
        self.assertTrue(check.in_window("2026-02-01@Asia/Shanghai", START, END))
        self.assertFalse(
            check.in_window(
                "2026-02-01@Asia/Shanghai", START + timedelta(seconds=1), END
            )
        )
        self.assertFalse(check.in_window("2026-02-01@America/Los_Angeles", START, END))
        self.assertTrue(
            check.in_window(
                "2026-03-08@America/New_York",
                c.parse_time("2026-03-08T05:00Z"),
                c.parse_time("2026-03-09T04:00Z"),
            )
        )

    def test_reject_missing_time_or_fact(self):
        for line in (
            row(when="-"),
            row(proof="-"),
            row(source="-"),
            row(when=E),
            row(desk="unknown"),
            row(when="2026-02-01@Ocean/Unknown"),
        ):
            r = check.audit(offline(), line)
            self.assertTrue(r["errors"])
            self.assertEqual(r["in_window"], 0)

    def test_reject_home_and_search(self):
        for u in (
            "https://example.org/",
            "https://www.google.com/search?q=bot",
            "https://www.baidu.com/s?wd=test",
            "https://openrouter.ai/api/v1/models",
        ):
            self.assertEqual(check.audit(offline(), row(proof=u))["in_window"], 0)

    def test_catalog_creation_not_an_announcement(self):
        for u in (
            "https://openrouter.ai/org/model",
            "https://openrouter.ai/api/v1/models/org/model/endpoints",
            "https://www.aibase.com/news/23",
            "https://hn.algolia.com/api/v1/search",
        ):
            r = check.audit(offline(), row(source=u))
            self.assertEqual(r["in_window"], 0)
        self.assertEqual(
            check.audit(
                offline(),
                row(
                    proof="https://openrouter.ai/org/model",
                    source="https://openrouter.ai/announcements/model",
                ),
            )["in_window"],
            1,
        )

    def test_directory_metadata_cannot_be_a_creator_quote(self):
        podcast = "https://podcasts.apple.com/cn/podcast/id100?i=777"
        r = check.audit(offline(), row(proof=podcast))
        self.assertTrue(r["errors"])
        self.assertEqual(
            check.audit(offline(), row(proof=URL, source=podcast))["in_window"], 1
        )

    def test_coverage_separate_from_publication(self):
        run = simple_run()
        self.assertIn("N01", run["focus"])
        report = check.audit(run, row(proof="https://example.org/b"))
        self.assertEqual(report["unreviewed"], ["N01"])
        self.assertEqual(report["in_window"], 1)
        report = check.audit(
            run,
            row(
                level="C", desk="N01", proof="-", source="-", when="-", note="原文被挡"
            ),
        )
        self.assertEqual(report["unreviewed"], [])
        self.assertEqual(report["in_window"], 0)
        self.assertEqual(report["classes"]["C"], 1)
        self.assertEqual(report["errors"], [])

    def test_previously_published_is_never_new(self):
        run = simple_run()
        run["queue"][0]["page"] = {"flag": "页面日期在窗外，不能按索引时间收"}
        self.assertEqual(check.audit(run, row(desk="N01", proof="="))["in_window"], 0)
        self.assertEqual(
            check.audit(
                run,
                row(level="H", desk="N01", proof="=", when="2026-01-22T10:00+08:00"),
            )["in_window"],
            0,
        )

    def test_totals_and_duplicates(self):
        lines = [
            row(),
            row(
                level="B",
                title="实测",
                desk="practice",
                proof=URL + "2",
                note="编辑亲测对照稿件",
            ),
            row(level="T", when="-", title="时间待核", proof=URL + "3"),
            row(level="H", title="旧闻", when="2025-02-04T00:00:00Z"),
            row(level="C", title="缺原文", note="无正文", proof="-"),
            row(level="X", title="非主题", note="排除"),
        ]
        a = check.audit(offline(), "\n".join(lines))
        self.assertEqual(a["in_window"], 2)
        self.assertEqual(a["errors"], [])
        self.assertEqual(list(a["classes"].values()), [1, 1, 0, 1, 1, 1, 1])
        self.assertEqual(check.audit(offline(), row() + "\n" + row())["in_window"], 1)
        self.assertTrue(
            check.audit(offline(), row() + "\n" + row(title="另一改写"))["errors"]
        )
        self.assertTrue(check.audit(offline(), "# 无记录")["errors"])

    def test_no_quota_for_publication(self):
        r = check.audit(offline(), row())
        self.assertEqual(r["errors"], [])
        self.assertTrue(any("不足8件" in s for s in r["goals"]))

    def test_cli_offline_and_output_protection(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d, "单期")
            cmd = [
                sys.executable,
                "-B",
                str(ROOT / "scripts" / "collect.py"),
                "--start",
                S,
                "--end",
                E,
                "--plan-only",
                "--out",
                str(path),
            ]
            p = subprocess.run(cmd, capture_output=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            initial = (path / "run.json").read_bytes()
            self.assertEqual(json.loads(initial)["metrics"]["sources"], 0)
            self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
            self.assertEqual((path / "run.json").read_bytes(), initial)
            ledger = path / "events.txt"
            ledger.write_text(row(), encoding="utf8")
            cmd = [
                sys.executable,
                "-B",
                str(ROOT / "scripts" / "check.py"),
                str(path / "run.json"),
                str(ledger),
                "--save",
                str(path / "result.json"),
            ]
            self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
            self.assertEqual(
                json.loads((path / "result.json").read_text())["in_window"], 1
            )


class CoverageRegression(TestCase):
    def test_muse_native_routes_are_explicit_and_respect_allowlist(self):
        self.assertEqual(c.native_routes(only=["vllm"], omit=["vllm"]), [])
        links = c.native_routes(only=["vllm", "qbit"])
        self.assertEqual(len(links), 1)
        self.assertTrue(links[0]["url"].endswith("/releases"))
        expected = set(c.NATIVE)
        self.assertEqual(len(c.native_routes()), len(expected))

        def restricted(url, deadline):
            self.assertFalse("github.com" in url or "huggingface.co" in url)
            return rss([])

        r = c.collect(START, END, omit=c.NATIVE, fetch=restricted)
        self.assertFalse(any(a["source"] in expected for a in r["sources"]))

    def test_calendar_is_not_new_event(self):
        html = "<h2>2026-02-01</h2><h3>New Image API</h3><h2>Date: 2026-01-15</h2><h3>Old launch</h3><script>2026-02-01</script>"
        r = c.collect(START, END, only=["deepseek-log"], fetch=stub(html.encode()))
        self.assertEqual(r["metrics"]["calendar_leads"], 1)
        self.assertEqual(r["metrics"]["unique_urls"], 0)
        self.assertFalse(r["queue"])
        self.assertIn("New Image API", c.digest(r, ZoneInfo("Asia/Shanghai")))
        self.assertNotIn("Old launch", c.digest(r, ZoneInfo("Asia/Shanghai")))

    def test_calendar_language_and_format(self):
        import notices

        self.assertEqual(notices.day("February 1, 2026").isoformat(), "2026-02-01")
        self.assertEqual(notices.day("Feb 1, 2026").isoformat(), "2026-02-01")
        self.assertIsNone(notices.day("Feb 31, 2026"))
        self.assertIsNone(notices.day("yesterday"))
        r = c.collect(
            START, END, only=["claude-log"], fetch=stub(b"<title>Error</title>")
        )
        self.assertEqual(r["metrics"]["ok"], 0)

    def test_practice_separate_from_news(self):
        post = "https://www.v2ex.com/t/999"
        a = check.audit(offline(), row(proof=post))
        self.assertTrue(a["errors"])
        b = check.audit(offline(), row(level="P", proof=post))
        self.assertEqual((b["news"], b["practice"], b["in_window"]), (0, 1, 1))
        self.assertTrue(any("实践多于动态" in g for g in b["goals"]))

    def test_not_created_equals_published(self):
        for url in (
            "https://github.com/org/tool",
            "https://api.github.com/repos/org/tool",
            "https://github.com/org/tool/releases.atom",
            "https://www.infoq.cn/feed",
            "https://news.ycombinator.com/item?id=162",
        ):
            r = check.audit(offline(), row(source=url))
            self.assertEqual(r["in_window"], 0)
        self.assertEqual(
            check.audit(
                offline(), row(proof="https://github.com/org/tool/releases/tag/v0.4.0")
            )["news"],
            1,
        )

    def test_authorization_flags_do_not_contact_web(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d, "trial")
            cmd = [
                sys.executable,
                "-B",
                str(ROOT / "scripts" / "collect.py"),
                "--start",
                S,
                "--end",
                E,
                "--only",
                "vllm",
                "--muse",
                "--out",
                str(path),
            ]
            p = subprocess.run(cmd, capture_output=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            r = json.loads((path / "run.json").read_bytes())
            self.assertEqual((r["metrics"]["sources"], len(r["native"])), (0, 1))


class DirectSources(TestCase):
    def test_package_upload_different_from_release(self):
        link = "https://pypi.org/project/vllm/9.1.0/"
        results = c.parse(
            rss([("9.1.0", link, S), ("9.2.0rc1", link + "2", S), ("8.6.9", URL, S)]),
            c.SOURCES["py-vllm"],
        )
        self.assertEqual(len(results), 1)
        self.assertIn("仅证包上传", results[0]["hint"])
        self.assertEqual(
            check.audit(offline(), row(proof=link, title="软件包上架"))["news"], 1
        )
        self.assertEqual(
            check.audit(offline(), row(source=link, title="项目正式发布"))["news"], 0
        )

    def test_window_pending_is_not_for_unsupported_claims(self):
        r = check.audit(offline(), row(level="T", when="-", note="只有转述"))
        self.assertTrue(r["errors"])

    def test_source_timestamp_on_post(self):
        r = {
            "source": "v2-create",
            "format": "author",
            "time": S,
            "url": "https://www.v2ex.com/t/12345",
        }
        html = '<title>AI 小项目</title><span title="2026-02-01 00:00:00 +08:00">1小时前</span><span title="2026-03-01 11:22:33 +08:00">评论</span>'
        pages.scan(
            [r], 1, stub(html.encode()), c.canonical, c.clean, c.parse_time, START, END
        )
        self.assertEqual(r["page"]["published"], [S])

    def episode(self, gid="a" * 24, feed="https://feed.xyzfm.space/test"):
        doc = dict(
            collectionName="AI 电台",
            collectionId=42,
            trackId=333,
            trackName="深度访谈",
            releaseDate=S,
            trackTimeMillis=123000,
            trackViewUrl="https://podcasts.apple.com/cn/podcast/id42?i=333",
            episodeGuid=gid,
            feedUrl=feed,
        )
        _, rows = c.inspect_source(
            c.SOURCES["pod-talks"],
            START,
            END,
            time.monotonic() + 4,
            stub(json.dumps({"results": [doc]}).encode()),
        )
        return rows[0]

    def test_podcast_publisher_must_match_title_and_show(self):
        card = self.episode()
        self.assertEqual(
            pages.article_url(card), "https://www.xiaoyuzhoufm.com/episode/" + "a" * 24
        )
        for title, expect in [
            ("深度访谈 - AI 电台", "metadata"),
            ("深度访谈 - 错频道", "identity-mismatch"),
            ("旧节目 - AI 电台", "identity-mismatch"),
        ]:
            page = f'<title>{title}</title><time dateTime="{S}"></time>'
            pages.scan(
                [card],
                1,
                stub(page.encode()),
                c.canonical,
                c.clean,
                c.parse_time,
                START,
                END,
            )
            self.assertEqual(card["page"]["status"], expect)

    def test_no_arbitrary_podcast_links_followed(self):
        for e in (
            self.episode(gid="../../invalid"),
            self.episode(feed="https://feed.xyzfm.space.example.org/test"),
            self.episode(feed="https://anchor.fm/s/123/rss"),
            self.episode(feed="https://example.org/file.mp3"),
        ):
            self.assertFalse(pages.eligible(e))
            self.assertFalse(pages.article_url(e))

    def test_muse_source_ids_have_no_implicit_overlaps(self):
        self.assertEqual(len(c.SOURCES), len(c.BASE) + len(c.EXTRA))
        self.assertEqual(len(set(c.LANES)), 12)
        self.assertTrue(
            all(
                s[3] in c.LANES and s[4].startswith("https://")
                for s in c.SOURCES.values()
            )
        )


class TemporalCoherence(TestCase):
    def test_unpublished_news_has_no_substitute_timestamp(self):
        a = check.audit(offline(), row(level="A", note="厂商供稿"))
        self.assertEqual(a["news"], 0)
        a = check.audit(
            offline(),
            row(
                level="A", note="厂商供稿", source="https://example.org/news/publisher"
            ),
        )
        self.assertEqual(a["news"], 1)

    def test_unknown_day_is_internal(self):
        a = check.audit(offline(), row(level="T", when="-"))
        self.assertEqual(a["pending_undated"], 1)
        self.assertEqual(a["news"], 0)

    def test_do_not_list_known_old_day_as_pending(self):
        for past in ("2026-01-01", "2025-11-25@Asia/Shanghai", "2026-02-05"):
            a = check.audit(offline(), row(level="T", when=past))
            self.assertTrue(a["errors"])
        a = check.audit(offline(), row(level="T", when="2026-02-01"))
        self.assertEqual(a["pending_undated"], 0)
        self.assertEqual(a["classes"]["T"], 1)
        self.assertEqual(a["in_window"], 0)


class OriginalReporting(TestCase):
    url = "https://zhidx.com/p/456.html"
    title = "示例编辑软件新增局部修改功能"

    def listing(self, title=None, url=None, md="02-01"):
        anchor = f'<a href="{url or self.url}" title="{title or self.title}"></a>'
        return (anchor + anchor + '<div class="ilr-time"> ' + md + " </div>").encode()

    def page(self, stamp=S, title=None, canonical=None, more=""):
        article = {
            "@type": "NewsArticle",
            "url": canonical or self.url,
            "dateModified": E,
            "author": {"name": "测试记者"},
        }
        if stamp is not None:
            article["datePublished"] = stamp
        return (
            f"<title>{title or self.title} - 例刊</title>{more}"
            + '<script type="application/ld+json">'
            + json.dumps(article)
            + "</script>"
            + "<p>编辑第一时间体验了编辑器，试改两个文本框，右侧预览只改了第二个。</p>"
        ).encode()

    def trial(self, data=None, index=None, limit=10):
        self.requested = []

        def get(link, deadline):
            self.requested.append(link)
            if link == c.SOURCES["zhidx"][4]:
                return index if index is not None else self.listing()
            if data is not None:
                return data
            return self.page(canonical=link)

        return c.collect(START, END, only=["zhidx"], fetch=get, scan_limit=limit)

    def test_generic_headline_can_lead_to_a_firsthand_article(self):
        r = self.trial()
        self.assertEqual(r["focus"], ["N01"])
        self.assertEqual(r["metrics"]["probe_pages"], 1)
        self.assertEqual(r["metrics"]["raw_in_window"], 1)
        self.assertEqual(r["metrics"]["field_hints"], 1)
        self.assertEqual(r["metrics"]["desk_recovered"], 1)
        text = c.digest(r, ZoneInfo("Asia/Shanghai"))
        self.assertIn("datePublished", text)
        self.assertIn("测试记者", text)
        self.assertIn("正文有操作线索", text)
        self.assertTrue(check.audit(r, row(level="X", proof="-", when="-"))["errors"])
        decision = row(
            level="B",
            desk="N01",
            proof="=",
            note="记者改动两个文本框，预览只有一个生效",
        )
        self.assertFalse(check.audit(r, decision)["errors"])
        self.assertEqual(check.audit(r, decision)["news"], 1)

    def test_month_and_day_never_become_an_instant(self):
        for date_value in (
            None,
            "2026-02-01",
            "2026-02-01T03:00:00",
            E,
            "2023-02-01T08:00:00+08:00",
        ):
            self.assertEqual(self.trial(self.page(date_value))["queue"], [])
        for md in ("01-31", "02-02"):
            self.assertEqual(self.trial(index=self.listing(md=md))["queue"], [])
            self.assertEqual(len(self.requested), 1)
        self.assertEqual(self.trial(limit=0)["queue"], [])
        self.assertEqual(len(self.requested), 1)

    def test_no_ambiguous_identity_or_time(self):
        for data in (
            self.page(title="另一个产品上线"),
            self.page(canonical=URL),
            self.page(
                more='<meta property="article:published_time" content="2026-02-01T02:30:00+08:00">'
            ),
            b"<title>Access denied</title>",
        ):
            self.assertFalse(self.trial(data)["queue"])

    def test_newsroom_article_cannot_date_the_vendor_release(self):
        r = self.trial()
        for lv, when, note in (
            ("A", S, "官方上线"),
            ("B", S, "只有标题，仅有转述"),
            ("B", "2026-02-01T12:45:00+08:00", "记者上传对照样例，仅命中一个"),
        ):
            result = check.audit(
                r, row(level=lv, desk="N01", proof="=", when=when, note=note)
            )
            self.assertTrue(result["errors"])
            self.assertFalse(result["news"])

    def test_detail_budget_shared_by_all_and_no_third_party_links(self):
        idx = b"".join(
            self.listing(url=f"https://zhidx.com/p/{i}.html") for i in range(12)
        )
        for limit, expected in ((1, 1), (6, 2), (10, 3), (18, 3)):
            trial = self.trial(index=idx, limit=limit)
            self.assertEqual(trial["metrics"]["probe_pages"], expected)
            self.assertEqual(len(self.requested), 1 + expected)
        for u in (
            "https://unrelated.example.org/p/2.html",
            "https://zhidx.com/p/2.html?x=1",
            "https://zhidx.com/p/../2.html",
            "https://zhidx.com/p/2.html#comments",
        ):
            self.assertFalse(self.trial(index=self.listing(url=u))["queue"])
            self.assertEqual(len(self.requested), 1)

    def test_fails_closed_and_does_not_repeat_requests(self):
        r = self.trial(b"<html></html>")
        self.assertFalse(r["queue"])
        self.assertEqual(r["metrics"]["probe_pages"], 1)
        self.assertEqual(r["metrics"]["page_metadata"], 0)
        self.assertEqual(len(self.requested), 2)


class ShowCoverage(TestCase):
    def show(self, id=42, when=S):
        return dict(
            kind="podcast",
            collectionId=id,
            collectionName="AI interview lab",
            releaseDate=when,
        )

    def episode(self, id=42, track=691, when=S, params=None):
        return dict(
            kind="podcast-episode",
            collectionId=id,
            collectionName="AI interview lab",
            trackId=track,
            trackName="AI engineering testimony",
            releaseDate=when,
            trackViewUrl="https://podcasts.apple.com/us/podcast/demo/id"
            + str(id)
            + "?"
            + (params or ("i=" + str(track) + "&uo=4")),
        )

    def examine(self, shows, episodes):
        self.visited = []

        def stub(url, deadline):
            self.visited.append(url)
            v = shows if len(self.visited) == 1 else episodes
            if v is None:
                raise TimeoutError()
            return json.dumps({"results": v}).encode()

        return c.collect(START, END, only=["pod-subject-en"], fetch=stub)

    def test_programme_directory_does_not_prove_an_episode(self):
        r = self.examine([self.show()], [self.show(), self.episode(when=E)])
        self.assertEqual(r["queue"], [])
        self.assertEqual(len(self.visited), 2)
        self.assertEqual(r["metrics"]["show_lookups"], 1)

    def test_check_episode_time_not_latest_show_time(self):
        r = self.examine([self.show(when=E)], [self.episode(when=S)])
        self.assertEqual(len(r["queue"]), 1)
        self.assertEqual(
            r["queue"][0]["url"],
            "https://podcasts.apple.com/us/podcast/demo/id42?i=691",
        )
        self.assertIn("按栏目索引", c.digest(r, ZoneInfo("Asia/Shanghai")))

    def test_only_named_show_and_matching_track_identifier_can_count(self):
        wrong = self.episode()
        wrong["trackViewUrl"] = "https://podcasts.apple.com/us/podcast/demo/id999?i=691"
        r = self.examine(
            [self.show()],
            [
                self.episode(43),
                self.episode(params="uo=4"),
                self.episode(params="i=12"),
                wrong,
            ],
        )
        self.assertFalse(r["queue"])

    def test_bad_ids_and_offsite_feeds_cannot_force_network_reads(self):
        r = self.examine(
            [
                self.show("42&go=elsewhere"),
                self.show("https://other.invalid"),
                self.show(0),
            ],
            [],
        )
        self.assertEqual(len(self.visited), 1)
        self.assertFalse(r["queue"])
        r = self.examine([self.show(i) for i in range(1, 21)], [])
        self.assertEqual(len(self.visited), 2)
        self.assertEqual(
            self.visited[-1],
            "https://itunes.apple.com/lookup?id=1,2,3,4,5,6,7,8&entity=podcastEpisode&limit=4&country=us",
        )

    def test_distinct_directory_ids_for_same_show_dont_crowd_out_other_shows(self):
        r = self.examine(
            [self.show(), self.show(43)], [self.episode(), self.episode(43, 722)]
        )
        self.assertEqual(len(r["queue"]), 1)
        self.assertEqual(r["metrics"]["unique_urls"], 2)
        self.assertEqual(r["metrics"]["show_episode_urls"], 1)

    def test_batch_failure_is_a_gap(self):
        r = self.examine([self.show()], None)
        self.assertEqual(r["metrics"]["ok"], 0)
        self.assertEqual(r["sources"][0]["error"], "TimeoutError")
        self.assertFalse(r["queue"])


class Attribution(TestCase):
    def test_model_last_edit_is_not_weight_availability(self):
        card = "https://huggingface.co/example/demo-model"
        for url in [
            card,
            card + "/commits/main",
            card + "/commit/abcd",
            "https://modelscope.cn/models/example/demo-model",
        ]:
            self.assertTrue(
                check.audit(offline(), row(proof=card, source=url))["errors"]
            )
        self.assertFalse(check.audit(offline(), row(proof=card, source=URL))["errors"])

    def test_social_mirror_does_not_time_an_announcement(self):
        self.assertTrue(
            check.audit(offline(), row(note="时间取自公告镜像页"))["errors"]
        )
        self.assertTrue(
            check.audit(offline(), row(source="https://xcancel.com/post/status/1"))[
                "errors"
            ]
        )

    def test_second_hand_is_not_a_first_person_account(self):
        self.assertTrue(
            check.audit(offline(), row(level="P", note="文章转述腾讯官方公众号"))[
                "errors"
            ]
        )


class ReplayComparison(TestCase):
    def test_baseline_only_replays_the_first_batch(self):
        from compare_coverage import compare

        requested = []

        def fetch(url, deadline):
            requested.append(url)
            if url == c.SOURCES["qbit"][4]:
                return rss([("AI 基础报道", URL, S)])
            if url == c.SOURCES["huxiu"][4]:
                raise TimeoutError()
            return rss([("AI 工程案例复盘", URL + "/new", S)])

        with (
            patch.object(c, "BASE", [c.SOURCES["qbit"], c.SOURCES["huxiu"]]),
            patch.object(c, "EXTRA", [c.SOURCES["tmtpost"]]),
        ):
            result = compare(START, END, fetch)
        self.assertEqual(len(requested), 3)
        self.assertEqual(len(set(requested)), 3)
        self.assertEqual(result["baseline"]["matched_urls"], 1)
        self.assertEqual(result["expanded"]["matched_urls"], 2)
        self.assertEqual(result["additional_urls_in_queue"], 1)
        self.assertEqual(result["baseline"]["failed"], ["huxiu"])
        self.assertEqual(result["expanded"]["failed"], ["huxiu"])
        self.assertNotIn(URL, json.dumps(result))


class FinalEdition(TestCase):
    def test_show_post_time_needs_the_publisher_field(self):
        for tag in ("pubDate", "updated"):
            data = (
                "<rss><item><title>Show HN: AI tool</title><link>https://example.org/one</link>"
                "<comments>https://news.ycombinator.com/item?id=43</comments>"
                f"<{tag}>{S}</{tag}></item></rss>"
            )
            run = c.collect(START, END, only=["hn-show"], fetch=stub(data.encode()))
            report = c.digest(run, ZoneInfo("Asia/Shanghai"))
            self.assertEqual("同站 RSS 原帖 pubDate" in report, tag == "pubDate")
            result = check.audit(run, row(level="T", desk="N01", proof="=", when="-"))
            self.assertEqual(result["display_pending"], [])
            self.assertEqual(
                "同站原帖发布时间" in str(result["goals"]), tag == "pubDate"
            )

    def test_zero_date_and_catalogue_cannot_be_shown_as_time_only_gaps(self):
        for host in ("www.listennotes.com", "podtail.com", "podcasts.apple.com"):
            result = check.audit(
                offline(), row(level="T", proof="https://" + host + "/podcast/episode")
            )
            self.assertTrue(result["errors"])
            self.assertEqual(result["display_pending"], [])
        dated = check.audit(offline(), row(level="T", when="2026-02-01"))
        self.assertEqual(dated["display_pending"], [1])
