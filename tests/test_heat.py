"""Offline fixtures for interval counts, bounded requests, privacy and editorial disposition."""

import json
import sys
from datetime import timedelta
from pathlib import Path
from unittest import TestCase
from urllib.parse import parse_qs, urlsplit

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "curated-news-briefing/scripts")
)
import check
import collect as c
import heat

START = c.parse_time("2026-01-02T05:30:00+05:30")
END = START + timedelta(minutes=5)
T = int(START.timestamp())


def packed(data):
    return json.dumps(data).encode()


def vtopic(i, t=T, n=1, title="模型 API 测试", body="AI"):
    return dict(id=i, created=t, replies=n, title=title, content=body)


def reply(i, k=8, t=T + 1, content="无"):
    return dict(id=i, topic_id=k, created=t, content=content)


def comment(i, k=20, t=T + 5, title="Building with AI", body=""):
    return dict(
        objectID=str(i),
        story_id=k,
        created_at_i=t,
        story_title=title,
        comment_text=body,
    )


def vrun(topics, replies, quick=False):
    def fetch(url, deadline):
        if url == heat.V2:
            return packed(topics)
        if not url.startswith(heat.REPLIES):
            raise RuntimeError("unexpected URL")
        return packed(replies[int(url.split("=")[-1])])

    return c.collect(START, END, only=["v2-hot"], quick=quick, fetch=fetch)


def hrun(hits, sample=None, only=("hn-heat",)):
    def fetch(url, deadline):
        tags = parse_qs(urlsplit(url).query)["tags"][0]
        selected = hits if tags == "comment" else (sample or [])
        return packed(dict(hits=selected, nbHits=len(selected)))

    return c.collect(START, END, only=only, fetch=fetch)


def vr():
    return vrun([vtopic(8)], {8: [reply(15)]})


def receipt(record):
    return record["heat"]["review"]


class Discovery(TestCase):
    def test_no_replies_outside_or_exactly_at_right_edge(self):
        r = vrun(
            [vtopic(8, T - 999, 4)],
            {
                8: [
                    reply(1, t=T - 1),
                    reply(2, t=T),
                    reply(2, t=T),
                    reply(3, t=T + 299),
                    reply(4, t=T + 300),
                ]
            },
        )
        entry = receipt(r)[0]
        self.assertEqual(
            (entry["count"], entry["first"], entry["last"]),
            (2, heat.iso(T), heat.iso(T + 299)),
        )
        self.assertFalse(entry["partial"])
        self.assertEqual(entry["snapshot_total"], 4)
        self.assertLess(entry["post"], r["start"])

    def test_hn_same_comment_only_once(self):
        r = hrun([comment(5), comment(5), comment(6), comment(7, t=T + 300)])
        self.assertEqual(receipt(r)[0]["count"], 2)
        self.assertTrue(receipt(r)[0]["partial"])
        self.assertEqual(r["metrics"]["queue"], 0)

    def test_blind_title_can_enter_via_replies(self):
        other = [comment(i, k=30, title="How to make bread") for i in range(1, 12)]
        blind = [comment(i, k=40, title="The last mile") for i in range(20, 30)]
        signals = [dict(x, comment_text="LLM evaluation when shipping") for x in blind]
        r = hrun(other + blind, signals)
        rows = {x["thread"]: x for x in receipt(r)}
        self.assertEqual(rows["40"]["clue"], "回复")
        self.assertEqual(rows["40"]["count"], 10)
        self.assertEqual(rows["30"]["clue"], "跨题抽查")
        self.assertNotIn("when shipping", json.dumps(r))

    def test_other_threads_cannot_manufacture_relevance(self):
        entries = [comment(x, title="Books I love") for x in range(1, 9)]
        poison = [dict(x, story_id=17, comment_text="AI") for x in entries]
        self.assertEqual(receipt(hrun(entries, poison))[0]["clue"], "跨题抽查")

    def test_v2_body_title_or_replies(self):
        topics = [
            vtopic(2, n=7, title="My story", body="With local LLM"),
            vtopic(3, n=4, title="编写插件", body=""),
            vtopic(4, n=1, title="AI 真有用吗", body=""),
        ]
        replies = {
            i: [
                reply(100 * i + j, i, content="Codex" if i == 3 else "")
                for j in range(n)
            ]
            for i, n in [(2, 7), (3, 4), (4, 1)]
        }
        rows = receipt(vrun(topics, replies))
        self.assertEqual([r["clue"] for r in rows], ["主帖", "回复", "标题"])
        self.assertNotIn("With local LLM", json.dumps(rows))

    def test_ranking_changes_with_window_comments_not_with_total(self):
        topics = [vtopic(3, n=12), vtopic(4, n=12)]

        def ranks(n):
            replies = {
                k: [
                    reply(k * 100 + i, k, t=T + (2 if i < m else 400))
                    for i in range(12)
                ]
                for k, m in ((3, n), (4, 5))
            }
            return [r["thread"] for r in receipt(vrun(topics, replies))]

        self.assertEqual(ranks(3), ["4", "3"])
        self.assertEqual(ranks(7), ["3", "4"])

    def test_mixed_communities_cannot_displace_each_other(self):
        def fetch(url, deadline):
            if url == heat.V2:
                return packed([vtopic(8, n=1)])
            if url == heat.REPLIES + "8":
                return packed([reply(15)])
            hits = [comment(k * 100 + j, k) for k in range(1, 13) for j in range(50)]
            return packed(dict(hits=hits, nbHits=len(hits)))

        r = c.collect(START, END, only=["v2-hot", "hn-heat"], fetch=fetch)
        self.assertEqual({x["site"] for x in receipt(r)}, {"hn-heat", "v2-hot"})
        self.assertLessEqual(len(receipt(r)), 11)
        self.assertIn("RV1", c.digest(r, c.UTC))
        self.assertEqual(len(r["focus"]), 0)

    def test_hn_partial_page_overlap_same_second(self):
        calls = []

        def fetch(url, deadline):
            calls.append(url)
            if len(calls) == 1:
                return packed(
                    dict(nbHits=3, hits=[comment(1, t=T + 9), comment(2, t=T + 8)])
                )
            return packed(
                dict(nbHits=2, hits=[comment(2, t=T + 8), comment(3, t=T + 8)])
            )

        r = c.collect(START, END, only=["hn-heat"], fetch=fetch)
        self.assertEqual(receipt(r)[0]["count"], 3)
        self.assertFalse(receipt(r)[0]["partial"])
        self.assertEqual(len(calls), 2)
        self.assertTrue(
            parse_qs(urlsplit(calls[1]).query)["numericFilters"][0].endswith(
                "<" + str(T + 9)
            )
        )

    def test_timeout_recovery_bounded(self):
        calls = []

        def fetch(url, deadline):
            calls.append(url)
            if len(calls) == 1:
                raise TimeoutError()
            return packed(dict(nbHits=1, hits=[comment(1)]))

        r = c.collect(START, END, only=["hn-heat"], fetch=fetch)
        self.assertEqual(len(calls), 2)
        self.assertFalse(receipt(r)[0]["partial"])
        self.assertEqual(r["metrics"]["heat_failures"], 1)

    def test_damaged_index_cannot_hide_under_complete_flag(self):
        r = vrun([vtopic(8, n=2)], {8: [reply(3), reply(4, k=9)]})
        self.assertTrue(receipt(r)[0]["partial"])
        self.assertEqual(receipt(r)[0]["count"], 1)
        self.assertIn("至少1", c.digest(r, c.UTC))

    def test_quick_caps_and_unchecked_topics(self):
        r = vrun(
            [vtopic(k) for k in range(1, 11)],
            {k: [reply(12, k)] for k in range(1, 11)},
            True,
        )
        self.assertLessEqual(len(receipt(r)), 2)
        self.assertEqual(r["metrics"]["heat_requests"], 5)
        self.assertEqual(r["heat"]["platforms"]["v2-hot"]["status"], "partial")

    def test_request_cap_saturated(self):
        def fetch(url, deadline):
            return packed(dict(nbHits=5000, hits=[]))

        r = c.collect(START, START + timedelta(days=7), only=["hn-heat"], fetch=fetch)
        self.assertEqual(r["metrics"]["heat_requests"], 20)
        self.assertEqual(r["heat"]["platforms"]["hn-heat"]["status"], "partial")

    def test_index_failure_never_uses_total_as_window(self):
        def fetch(url, deadline):
            if "tags=story" in url:
                return packed(
                    dict(
                        hits=[
                            dict(
                                title="AI project",
                                objectID="8",
                                created_at_i=T + 5,
                                created_at=heat.iso(T + 5),
                                num_comments=9001,
                            )
                        ]
                    )
                )
            raise PermissionError("not allowed")

        r = c.collect(START, END, only=["hn", "hn-heat"], fetch=fetch)
        self.assertEqual(receipt(r)[0]["count"], 0)
        self.assertIn("窗内评论 未知", c.digest(r, c.UTC))
        self.assertNotIn("9001", c.digest(r, c.UTC))
        self.assertTrue(r["queue"])

    def test_no_arbitrary_urls_or_private_content(self):
        urls = []

        def fetch(url, deadline):
            urls.append(url)
            if url == heat.V2:
                return packed(
                    [
                        vtopic("1&redirect=foo"),
                        dict(
                            vtopic(8, body="USER MESSAGE"),
                            title="AI |\\n\\u202emodel",
                            url="https://other.invalid/",
                        ),
                    ]
                )
            return packed([reply(4, 8, content="PRIVATE MESSAGE")])

        r = c.collect(START, END, only=["v2-hot"], fetch=fetch)
        self.assertEqual(urls, [heat.V2, heat.REPLIES + "8"])
        self.assertNotIn("MESSAGE", json.dumps(r))
        self.assertNotIn("other.invalid", json.dumps(r))
        self.assertNotIn("|", receipt(r)[0]["title"])

    def test_allowlist_omission_and_offline(self):
        calls = []

        def fetch(url, deadline):
            calls.append(url)

        for ids, omit in [
            ([], []),
            (["hn-heat"], ["hn"]),
            (["v2-hot"], ["v2-create", "v2-code"]),
        ]:
            r = c.collect(START, END, only=ids, omit=omit, fetch=fetch)
            self.assertEqual(receipt(r), [])
        self.assertEqual(calls, [])
        self.assertFalse(c.native_routes(only=["hn-heat"], omit=["hn"], plan_only=True))


class Review(TestCase):
    def test_failure_to_review_is_detected(self):
        a = check.audit(vr(), "")
        self.assertIn("RV1", a["heat"]["missing"])
        self.assertTrue(a["errors"])

    def test_discussion_does_not_promote(self):
        a = check.audit(vr(), "RV1|讨论|开发者比较本地部署和在线推理的取舍")
        self.assertEqual(a["errors"], [])
        self.assertEqual(
            (a["news"], a["practice"], a["in_window"], a["total_rows"]), (0, 0, 0, 1)
        )

    def test_merge_requires_valid_event(self):
        row = (
            "A|cn|模型正式可用|"
            + heat.iso(T + 2)
            + "|https://example.org/news/new|=|厂商声明"
        )
        a = check.audit(vr(), row + "\nRV1|合并|#1 用户讨论上述模型的实际效果")
        self.assertEqual(a["errors"], [])
        self.assertEqual(a["in_window"], 1)
        self.assertEqual(a["added_eligible"], [1])
        self.assertTrue(check.audit(vr(), row + "\nRV1|合并|#3 用户讨论应用")["errors"])

    def test_spurious_rows_error(self):
        for line in [
            "RV4|排除|主题不相符",
            "RV1|讨论|-",
            "RV1|A|错误的级别",
            "RV1|待核|缺少原始出处\nRV1|讨论|重复报告同一件事",
        ]:
            self.assertTrue(check.audit(vr(), line)["errors"])

    def test_no_counter_as_fact(self):
        row = (
            "A|cn|模型正式可用|" + heat.iso(T + 1) + "|" + heat.REPLIES + "8|=|厂商声明"
        )
        self.assertTrue(check.audit(vr(), row + "\nRV1|排除|话题不相关")["errors"])

    def test_no_old_post_promoted_by_reply(self):
        r = vrun([vtopic(8, t=T - 500)], {8: [reply(25)]})
        row = (
            "P|community|我的亲身实测|"
            + heat.iso(T + 1)
            + "|https://www.v2ex.com/t/8|=|自述体验"
        )
        a = check.audit(r, row + "\nRV1|讨论|仅限社区讨论")
        self.assertEqual(a["in_window"], 0)
        self.assertTrue(a["errors"])

    def test_unknown_volume_is_not_a_confirmed_discussion(self):
        r = vrun([vtopic(8, n=50)], {8: []})
        self.assertTrue(check.audit(r, "RV1|讨论|网友正在讨论工具")["errors"])
        self.assertFalse(check.audit(r, "RV1|待核|查不到时间戳")["errors"])


class Quality(TestCase):
    def test_distribution_across_stations_when_new_posts_exist(self):
        threads = {}
        for i in range(13):
            k = str(i + 30)
            rec = heat.seed(k, "模型的实际使用方法 AI", T - 500 if i > 4 else T + 1)
            rec["hits"] = {str(j + 1): (T + 20, False) for j in range(5 + i)}
            threads[k] = rec
        chosen, _ = heat.rank("hn-heat", threads, T, T + 300)
        self.assertGreaterEqual(sum(r["post"] >= heat.iso(T) for r in chosen), 3)
        self.assertGreaterEqual(sum(r["post"] < heat.iso(T) for r in chosen), 1)
        self.assertLessEqual(len(chosen), 6)

    def test_single_mentions_do_not_exclude_central_topics(self):
        topics = [
            vtopic(k, n=25, title="旅游装备", body="AI 生成的插图") for k in range(1, 8)
        ]
        topics.extend(
            [
                vtopic(8, n=7, title="一个判断", body="Codex"),
                vtopic(9, n=3, title="AI 教育"),
            ]
        )
        responses = {k: [reply(i + 1, k) for i in range(25)] for k in range(1, 8)}
        responses[8] = [reply(j + 1, 8, content="我在用一个 LLM") for j in range(7)]
        responses[9] = [reply(j + 1, 9) for j in range(3)]
        result = vrun(topics, responses)
        self.assertLessEqual(len(receipt(result)), 5)
        self.assertTrue({"8", "9"} <= {r["thread"] for r in receipt(result)})

    def test_zero_activity_cannot_make_the_hotlist(self):
        result = vrun(
            [vtopic(8, n=10)], {8: [reply(j + 1, 8, t=T + 301) for j in range(10)]}
        )
        self.assertEqual(receipt(result), [])
        self.assertEqual(result["heat"]["platforms"]["v2-hot"]["records"], 0)

    def test_editorial_queue_unchanged_by_heat(self):
        xml = b"<rss><channel><item><title>AI news</title><link>https://test.example/news</link><pubDate>Fri, 02 Jan 2026 00:01:00 GMT</pubDate></item></channel></rss>"

        def fetch(url, deadline):
            if url == heat.V2:
                return packed([vtopic(8)])
            if url == heat.REPLIES + "8":
                return packed([reply(1)])
            return xml

        without = c.collect(START, END, only=["qbit"], fetch=fetch)
        with_heat = c.collect(START, END, only=["qbit", "v2-hot"], fetch=fetch)
        self.assertTrue(without["queue"])
        self.assertEqual(without["queue"], with_heat["queue"])
        self.assertEqual(without["focus"], with_heat["focus"])
        self.assertEqual(len(receipt(with_heat)), 1)
