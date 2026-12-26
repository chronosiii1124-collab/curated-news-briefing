"""Offline checks for a compact, human-reviewed evidence list. Never fetches or publishes."""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from datetime import date, datetime, time, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import official
import review
from collect import LANES, NATIVE, QUERIES, UTC, canonical, parse_time, route


def directory(url):
    u = urlsplit(url)
    host = u.hostname or ""
    return (
        host == "openrouter.ai"
        and (
            u.path.startswith("/api/")
            or (
                len(u.path.strip("/").split("/")) == 2
                and u.path.split("/")[1]
                not in ("announcements", "blog", "changelog", "news")
            )
        )
    ) or host in {
        "itunes.apple.com",
        "news.google.com",
        "www.aibase.com",
        "hn.algolia.com",
    }


def podcast_catalog(url):
    host = (urlsplit(url).hostname or "").removeprefix("www.")
    return host in {
        "podcasts.apple.com",
        "itunes.apple.com",
        "listennotes.com",
        "podtail.com",
        "podchaser.com",
        "podcastrepublic.net",
        "podcastaddict.com",
    }


def hint_for(item):
    if item["format"] == "models":
        return "核分发平台公告，不用目录创建时刻"
    if item["format"] == "episodes":
        return "找节目发布者单集、全文或本人原访谈"
    if item["format"] in ("show", "author"):
        return "只证作者本次公开分享的实做和限制"
    return route(item)


def in_window(value, start, end):
    if "@" in value:
        day, name = value.split("@", 1)
        zone = ZoneInfo(name)
        first = date.fromisoformat(day)
        a = datetime.combine(first, time.min, zone).astimezone(UTC)
        b = datetime.combine(first + timedelta(days=1), time.min, zone).astimezone(UTC)
        return start <= a < b <= end
    instant = parse_time(value)
    if not instant:
        raise ValueError("需带时区的时间，或日期@IANA时区")
    return start <= instant < end


def check_url(value, facts=True):
    url = canonical(value)
    if not url:
        raise ValueError("缺有效公开直链")
    p = urlsplit(url)
    if (p.hostname or "").removeprefix("www.") == "v2ex.com" and p.path.startswith(
        "/api/"
    ):
        raise ValueError("社区接口只核讨论数，事实和时间回到原帖")
    if (p.path in ("", "/") and not p.query) or p.hostname in (
        "news.google.com",
        "hn.algolia.com",
        "www.google.com",
        "www.bing.com",
        "www.baidu.com",
    ):
        raise ValueError("首页或搜索结果不能作证据")
    if p.hostname in ("itunes.apple.com", "api.github.com", "openrouter.ai") and (
        p.path.endswith("/models")
        or p.path.endswith("/releases")
        or p.path == "/search"
    ):
        raise ValueError("列表不能代替单条发布")
    if (
        facts
        and p.hostname == "podcasts.apple.com"
        and not re.search(r"(?:^|&)i=\d+", p.query)
    ):
        raise ValueError("需节目单集直链")
    return url


def timing_guard(level, proof, source, note, title):
    fact, clock = urlsplit(proof), urlsplit(source)
    if level == "T" and (
        podcast_catalog(proof) or fact.hostname in {"www.aibase.com", "news.google.com"}
    ):
        raise ValueError("目录或聚合不证明事实，仅有线索应列 C")
    if level == "T" and re.search(
        "只有转述|仅有转述|原文未核|未能打开原文|原帖打不开|只有转载|未核到原文", note
    ):
        raise ValueError("缺事实原件，转述单独列 C")
    if level not in {"A", "B", "P"}:
        return
    if (
        level == "A"
        and source == proof
        and re.search(r"转载|转发|厂商供稿|二次发布", title + " " + note)
    ):
        raise ValueError("转载或供稿页只证内容，另查发布者原始时间")
    if level == "A" and clock.hostname in {
        "huggingface.co",
        "www.huggingface.co",
        "hf.co",
        "modelscope.cn",
        "www.modelscope.cn",
    }:
        path = clock.path.strip("/")
        if (
            re.fullmatch(r"(?:(?:models|datasets|spaces)/)?[^/]+/[^/]+", path)
            or re.search(r"/(?:commits?|tree|blob|files)(?:/|$)", path)
            or path.startswith("api/models/")
        ):
            raise ValueError("模型页或提交时刻不证对外开放。另查带时间的发布公告或原帖")
    if level in {"A", "P"} and (
        clock.hostname
        in {"xcancel.com", "nitter.net", "twstalker.com", "x.com.twstalker.com"}
        or re.search(
            r"时间(?:依据|来源)?[为是]?[^。，]{0,6}镜像|公告镜像|仅据镜像|原帖镜像",
            note,
        )
    ):
        raise ValueError("镜像只供查漏，需发布者公告或已核原帖时刻")
    if level == "P" and re.search(
        "媒体转述|转述自|转述.{0,10}公众号|二手转述|非作者原帖", note
    ):
        raise ValueError("作者实践须有作者或团队原页，不能用转述补数")
    if clock.hostname in ("pypi.org", "www.pypi.org") and (
        not re.search("(?i)包上传|软件包|上架|分发|上传|pypi", title)
        or re.search("(?i)正式发布|正式版发布|release date", title)
    ):
        raise ValueError("包上传不证项目正式发布时间，查标签或注明实际分发动作")
    if clock.hostname in ("github.com", "www.github.com", "api.github.com") and (
        re.fullmatch(r"/(?:repos/)?[^/]+/[^/]+/?", clock.path)
        or clock.path.endswith("/releases.atom")
    ):
        raise ValueError("仓库创建或订阅更新时间不证公开，找版本、作者公告或原帖")
    if (
        clock.hostname in ("news.ycombinator.com", "www.v2ex.com", "v2ex.com")
        and source != proof
    ):
        raise ValueError(
            "社区转帖不能证明站外原作日期，另查原作。本人分享以原帖为事实页"
        )
    if (
        clock.hostname in ("news.ycombinator.com", "www.v2ex.com", "v2ex.com")
        and level == "A"
    ):
        raise ValueError("社区创作只证本次分享，改核 P 或提供直接发布依据")
    if (
        clock.hostname in ("www.infoq.cn", "infoq.cn")
        and clock.path.rstrip("/") == "/feed"
    ):
        raise ValueError("该源有时区疑点，不能单独补出版时刻")
    if level == "A" and re.search(
        r"仓库创建|仓库.{0,6}创建公开|仓库创建即公开|仅有转述|仅有转载|原帖未核|原文未核|仅凭目录",
        title + " " + note,
    ):
        raise ValueError("证据与所称动作不符，补一手材料或改类")
    if (
        clock.hostname in ("www.ithome.com", "www.infoq.cn")
        and level == "A"
        and (fact.hostname != clock.hostname or "转述" in note)
    ):
        raise ValueError("转述时刻不能证明发布")
    if level == "A" and clock.hostname == "zhidx.com":
        raise ValueError("媒体发稿不能当厂商发布时间，实测或采访应核 B")
    if level == "B" and re.search(
        "仅有转述|只转述|仅引述|没有实测或采访|转载自|无独立取证", note
    ):
        raise ValueError("仅转述不构成独立取证")
    if level == "P" and re.search("无实际|仅链接|只发链接|纯推广", note):
        raise ValueError("实做需有作者具体做法或结果")


def audit_heat(run, lines, chosen, issues):
    """Review status lives outside the event ledger. A discussion cannot upgrade a fact."""
    required = {x["id"]: x for x in run.get("heat", {}).get("review", [])}
    events = {
        ref
        for x in chosen
        for ref in (x["fact"], x.get("queue_id"), "#" + str(x["row"]))
        if ref
    }
    reviewed = {}
    for n, f in lines:
        try:
            if len(f) != 3:
                raise ValueError("热度项需三栏：RH1|讨论、合并、排除或待核|具体依据")
            key, action, reason = f
            key = key.upper()
            if key not in required or key in reviewed:
                raise ValueError("未知或重复的热度编号")
            item = required[key]
            if action not in ("讨论", "合并", "排除", "待核"):
                raise ValueError("社区热度不升级为新闻，使用讨论、合并、排除或待核")
            if len(reason) < 4 or reason in ("不符合要求", "已完成核查"):
                raise ValueError("写具体内容判断、合并对象或缺口")
            if action in ("讨论", "合并") and not item.get("count"):
                raise ValueError("无窗内计数，仅可待核或排除")
            if action == "合并":
                target, _, basis = reason.partition(" ")
                if target not in events or not basis.strip():
                    raise ValueError(
                        "合并须用已入选的 N 编号、#行号或事实直链，空格后说明关联"
                    )
            if action == "讨论" and item["url"] in events:
                raise ValueError("原帖已进正文，改为合并，避免重复")
            reviewed[key] = dict(item, action=action, reason=reason, row=n)
        except ValueError as e:
            issues.append("第%d行 %s" % (n, str(e)))
    missing = [k for k in required if k not in reviewed]
    if missing:
        issues.append(
            "热度项未处置 " + " ".join(missing) + "。逐条核对，没有查就明示缺口"
        )
    counts = Counter(x["action"] for x in reviewed.values())
    return {
        "required": len(required),
        "reviewed": len(reviewed),
        "missing": missing,
        "decisions": {k: counts[k] for k in ("讨论", "合并", "排除", "待核")},
        "items": list(reviewed.values()),
    }


def official_review(run, rows):
    start, end = [parse_time(run[k]) for k in ("start", "end")]
    if not start or not end or start >= end:
        raise ValueError("invalid run window")
    lines = []
    for n, line in enumerate(rows.splitlines(), 1):
        parts = [x.strip() for x in line.split("|")]
        if official.MARKER.fullmatch(parts[0]):
            lines.append((n, parts))
    expected = run.get("official", [])
    if "official_required" in run.get("metrics", {}):
        jobs = official.plan(run.get("native", []), NATIVE)
        if jobs != expected or len(jobs) != run["metrics"]["official_required"]:
            raise ValueError("官方计划与范围不一致，请使用原始 run.json")
    return official.audit(expected, lines, start, end)


def audit(run, rows):
    start, end = [parse_time(run[k]) for k in ("start", "end")]
    if not start or not end or start >= end:
        raise ValueError("invalid run window")
    coverage = official_review(run, rows)
    screen = review.audit(run, rows) if review.enabled(run) else None
    official_records = {
        x["url"].rstrip("/"): x for job in coverage["sources"] for x in job["evidence"]
    }
    heat_lines = []
    discussions = {x["url"]: x for x in run.get("heat", {}).get("review", [])}
    q = {x["id"]: x for x in run["queue"]}
    issues, valid, seen, links, reviewed = [], [], set(), {}, set()
    counts = Counter()
    reverse = {v: k for k, v in LANES.items()}
    for n, line in enumerate(rows.splitlines(), 1):
        if not line.strip() or line.strip().startswith("#"):
            continue
        try:
            f = [s.strip() for s in line.split("|")]
            if screen is not None and review.MARKER.fullmatch(f[0]):
                continue
            if official.MARKER.fullmatch(f[0]):
                continue
            if re.fullmatch(r"R[HV][0-9]+", f[0], re.IGNORECASE):
                heat_lines.append((n, f))
                continue
            if len(f) != 7:
                raise ValueError("应为七栏，用半角竖线隔开")
            level, desk, title, when, proof, source, note = f
            desk = desk.upper() if re.fullmatch(r"[Nn]\d+", desk) else desk
            row = q.get(desk)
            if row and desk in reviewed:
                raise ValueError("同一候选编号已用")
            lane = row["lane"] if row else reverse.get(desk, desk)
            if lane not in LANES:
                raise ValueError("未知方向或编号 " + desk[:12])
            if level not in ("A", "B", "P", "T", "H", "C", "X"):
                raise ValueError("分类应为 A B P T H C X")
            if not title or not note or title == "-" or note == "-":
                raise ValueError("缺事件或核验说明")
            key = re.sub(r"\W+", "", title).casefold()
            if not key or key in seen:
                raise ValueError("空标题或重复事件")
            if proof == "=" and row:
                proof = row["url"]
            if source == "同页":
                source = "="
            if level in ("A", "B", "P", "T", "H"):
                proof = check_url(proof)
            if screen is not None:
                review.guard(
                    screen,
                    q,
                    row,
                    level,
                    proof,
                    proof if source == "=" else canonical(source),
                    title,
                    note,
                )
            if level == "T":
                timing_guard(level, proof, proof, note, title)
                if when and when != "-":
                    if "@" in when:
                        d, z = when.split("@", 1)
                        day = date.fromisoformat(d)
                        a = datetime.combine(day, time.min, ZoneInfo(z)).astimezone(UTC)
                        b = datetime.combine(
                            day + timedelta(days=1), time.min, ZoneInfo(z)
                        ).astimezone(UTC)
                    elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", when):
                        midnight = datetime.combine(
                            date.fromisoformat(when), time.min, UTC
                        )
                        a, b = (
                            midnight - timedelta(hours=14),
                            midnight + timedelta(hours=36),
                        )
                    else:
                        a = parse_time(when)
                        if not a:
                            raise ValueError("待核时刻格式不清，改填原始日期或 -")
                        b = a + timedelta(microseconds=1)
                    if a >= end or b <= start:
                        raise ValueError("日期明显不在窗口，不能列 T")
            if level in ("A", "B", "P"):
                if not in_window(when, start, end):
                    raise ValueError("时间在窗外或日期跨界，改补证或移出")
                source = check_url(proof if source == "=" else source, False)
                evidence = official_records.get(source.rstrip("/"))
                if evidence and evidence["scope"] != "within":
                    raise ValueError(
                        "对应官方条目未证实在窗内，不能用作这条新增的发布时间"
                    )
                if evidence and parse_time(evidence["time"]) and parse_time(when):
                    if (
                        abs(
                            (
                                parse_time(evidence["time"]) - parse_time(when)
                            ).total_seconds()
                        )
                        >= 60
                    ):
                        raise ValueError("发表时间与官方记录不符，请核对来源和时区")
                release = official_records.get(proof.rstrip("/"))
                if release and release["preview"] and level == "A":
                    if (
                        not re.search(
                            r"预览|预发|测试版|beta|alpha|候选版|nightly|[.-]rc",
                            title,
                            re.I,
                        )
                        or "正式版" in title
                    ):
                        raise ValueError("预览标签不能宣称正式发布，明确标为预览或排除")
                if source in discussions:
                    post = parse_time(discussions[source].get("post"))
                    if post and (not start <= post < end or parse_time(when) != post):
                        raise ValueError(
                            "互动时刻不证原帖发布，只可用原帖对应的发表时刻"
                        )
                timing_guard(level, proof, source, note, title)
                if directory(source):
                    raise ValueError("目录创建或汇总不证发布时间，需直接公告时刻")
                if podcast_catalog(proof):
                    raise ValueError(
                        "目录只能核单集元数据，事实请用创作者单集或访谈正文"
                    )
                if urlsplit(proof).hostname in ("www.aibase.com", "news.google.com"):
                    raise ValueError("汇总只供查漏")
                if proof in links:
                    raise ValueError(
                        "与第 "
                        + str(links[proof])
                        + " 行共用事实链接，合并同一事件或另给直链"
                    )
                if row and source == row["url"] and row["format"] == "models":
                    raise ValueError("目录创建不证明开通，需平台或厂商公告时刻")
                if (
                    row
                    and row.get("page", {}).get("flag", "").startswith("页面日期在窗外")
                    and source == row["url"]
                ):
                    raise ValueError("页面日期冲突，请换该变化的直接时间证据")
                if (
                    row
                    and source == row["url"]
                    and row.get("source") == "zhidx"
                    and parse_time(when) != parse_time(row["time"])
                ):
                    raise ValueError("本页精确发表时刻不同，请核页面来源或另给时间依据")
                links[proof] = n
            elif level == "H" and when not in ("", "-") and in_window(when, start, end):
                raise ValueError("补漏时间在窗口内，请检查事件身份")
            seen.add(key)
            counts[level] += 1
            if row:
                reviewed.add(desk)
            if screen is None:
                for identity, original in q.items():
                    if original["url"] in (proof, source) and original["url"]:
                        reviewed.add(identity)
            valid.append(
                {
                    "row": n,
                    "queue_id": desk if row else None,
                    "level": level,
                    "lane": lane,
                    "title": title,
                    "time": when,
                    "fact": proof,
                    "time_source": source,
                    "note": note,
                }
            )
        except (ValueError, OverflowError, ZoneInfoNotFoundError) as e:
            issues.append("第%d行 %s" % (n, str(e)[:110]))
    issues.extend(coverage["errors"])
    issues.extend(official.disposition(coverage, valid))
    if screen is not None:
        issues.extend(screen["errors"])
        issues.extend(review.reconcile(screen, valid))
        reviewed = set(q) - set(screen["unread"])
    if (
        not valid
        and not heat_lines
        and not issues
        and not coverage["required"]
        and not (screen and screen["required"])
    ):
        issues.append("未登记任何评审结果")
    missing = [k for k in run.get("focus", []) if k not in reviewed]
    if missing and screen is None:
        issues.append(
            "优先项未处置 "
            + " ".join(missing)
            + "。核过再记录，重复或无关用 X，证据不足用 C，未查要明示。"
        )
    chosen = [r for r in valid if r["level"] in ("A", "B", "P")]
    heat = audit_heat(run, heat_lines, chosen, issues)
    news = counts["A"] + counts["B"]
    lanes = Counter(r["lane"] for r in chosen)
    uncovered = [l for l in LANES if not lanes[l]]
    weak = [l for l in LANES if run["source_counts"].get(l, 0) < 2]
    goals = list(official.next_steps(coverage))
    for k in screen["unread"] if screen is not None else missing:
        goals.append(k + " " + q[k]["title"][:24] + " " + hint_for(q[k]))
    if not run["quick"]:
        if counts["P"] > news:
            goals.append(
                "实践多于动态，回查官方更新日志、行业变化与独立采访，避免让小项目代替主新闻"
            )
        if not counts["B"]:
            goals.append(
                "无独立取证，反查重要产品的实测／对照／采访，找到方法和新结果再收"
            )
        if len(chosen) < 8:
            goals.append("不足8件，换来源补查，不能凑数")
        if not lanes["av"]:
            goals.append("回节目官方单集和创作者频道，检查节目时间、简介或逐字稿")
        if not lanes["practice"] and not lanes["research"]:
            goals.append("补原始工程复盘、实测或研究材料")
        if any(x * 2 > len(chosen) for x in lanes.values()):
            goals.append("单一方向过半，复查被挤出的方向")
    for r in valid:
        if r["level"] == "T":
            for item in q.values():
                if (
                    item["url"] == r["fact"]
                    and item["format"] == "show"
                    and "原帖 pubDate" in item["hint"]
                ):
                    goals.append(
                        item["id"]
                        + " 同站原帖发布时间 "
                        + item["time"]
                        + " 可反查作者本次分享，核实内容后再考虑 P"
                    )
            goals.append(
                "缺原始时刻 " + r["title"][:45] + "，反查主体公告、分发平台和更早记录"
            )
    for site in run.get("heat", {}).get("platforms", {}).values():
        if site["status"] != "ok":
            goals.append(
                site["platform"] + " 热度有缺口，回原站查漏，不能引用累计数代替窗内数"
            )
    assessed = len(valid) + heat["reviewed"]
    if screen is not None:
        # A follow-up row is the same candidate. Only genuinely new leads add slots.
        assessed = (
            screen["attempted"]
            + heat["reviewed"]
            + sum(not r["queue_id"] for r in valid)
        )
    if assessed > (30 if run["quick"] else 80):
        issues.append("超过人工评审上限，披露超限，不要删改计数")
    # Pointers only. Unlisted candidates may already have been read.
    actions = []
    for lane in sorted(
        set(uncovered + weak),
        key=lambda l: (l not in uncovered, l not in weak, list(LANES).index(l)),
    ):
        lead = next(
            (
                r
                for r in q.values()
                if r["id"] not in reviewed
                and r["lane"] == lane
                and not r.get("page", {}).get("flag", "").startswith("页面日期在窗外")
            ),
            None,
        )
        nxt = (
            (lead["id"] + " " + route(lead))
            if lead
            else (
                "仅在受限源内补查" if run.get("restricted_sources") else QUERIES[lane]
            )
        )
        actions.append(LANES[lane] + " " + nxt)
    return {
        "errors": issues,
        "checked": len(valid),
        "heat": heat,
        "official": coverage,
        "queue_review": screen,
        "total_rows": assessed,
        "unreviewed_queue": [k for k in q if k not in reviewed],
        "added_eligible": [
            v["row"]
            for v in chosen
            if not v["queue_id"] and v["fact"] not in {x["url"] for x in q.values()}
        ],
        "in_window": len(chosen),
        "pending_undated": sum(
            x["level"] == "T" and x["time"] in ("-", "") for x in valid
        ),
        "display_pending": [
            x["row"] for x in valid if x["level"] == "T" and x["time"] not in ("-", "")
        ],
        "news": news,
        "practice": counts["P"],
        "unreviewed": missing,
        "classes": {k: counts[k] for k in "ABPTHCX"},
        "goals": goals,
        "next": actions,
        "items": valid,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("run", type=Path)
    p.add_argument("ledger", type=Path, help="UTF-8, one row per event, see SKILL.md")
    p.add_argument(
        "--save", type=Path, help="optional new JSON file, never overwritten"
    )
    p.add_argument(
        "--retry-plan",
        type=Path,
        help="write a new serial follow-up plan without making requests",
    )
    modes = p.add_mutually_exclusive_group()
    modes.add_argument(
        "--queue-only",
        action="store_true",
        help="check every N reading record before writing events",
    )
    p.add_argument(
        "--queue-report",
        type=Path,
        help="write a new public evidence sheet during the final check",
    )
    modes.add_argument(
        "--official-only",
        action="store_true",
        help="check first-pass official evidence only, before editorial selection",
    )
    a = p.parse_args()
    run = json.loads(a.run.read_text("utf-8"))
    rows = a.ledger.read_text("utf-8-sig") if a.ledger.is_file() else ""
    if a.queue_report and (a.queue_only or a.official_only or not review.enabled(run)):
        p.error("--queue-report needs a full run from the current collector")
    if a.retry_plan and (a.official_only or not review.enabled(run)):
        p.error("--retry-plan needs queue evidence from the current collector")
    outputs = [x for x in (a.queue_report, a.save, a.retry_plan) if x]
    if any(x.exists() for x in outputs):
        p.error("output exists, use a fresh path")
    if len({x.resolve() for x in outputs}) != len(outputs):
        p.error("use distinct paths for the report, retry plan and JSON")
    if not a.ledger.is_file() and not (a.official_only or a.queue_only):
        p.error("ledger does not exist")
    try:
        if a.official_only:
            coverage = official_review(run, rows)
            r = {"official": coverage, "errors": coverage["errors"]}
        elif a.queue_only:
            screen = review.audit(run, rows)
            r = {"queue_review": screen, "errors": screen["errors"]}
        else:
            r = audit(run, rows)
            coverage = r["official"]
            screen = r["queue_review"]
    except (KeyError, ValueError) as exc:
        print("输入检查失败", str(exc)[:160])
        return 1
    if a.save:
        with a.save.open("x", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, indent=1)
    if a.retry_plan:
        with a.retry_plan.open("x", encoding="utf-8") as target:
            target.write(review.recovery(run, r, rows))
    if a.queue_only:
        review.display(screen)
        for err in screen["errors"]:
            print(err)
        if not screen["required"]:
            print("无常规队列，无法据此判断采集是否充分。")
        return 1 if screen["errors"] else 2 if screen["unread"] else 0
    if a.queue_report:
        with a.queue_report.open("x", encoding="utf-8") as f:
            f.write(review.export(run, r))
    if coverage["required"]:
        print(
            "官方入口 应查",
            coverage["required"],
            "有可核记录",
            coverage["opened"],
            "时间范围已核",
            coverage["covered"],
            "窗内条目",
            len(coverage["window_items"]),
            "其中预览",
            coverage["previews"],
            "缺口",
            " ".join(coverage["gaps"]) or "无",
        )
    if a.official_only:
        for item in coverage["errors"] + list(official.next_steps(coverage)):
            print(item)
        for item in coverage["window_items"]:
            print(
                item["id"],
                "预览" if item["preview"] else "需核实质变化",
                item["time"],
                item["url"],
            )
        print("依据所登记的条目核对，不能证明已浏览每一页或可直接刊发。")
        return 1 if r["errors"] else 2 if coverage["gaps"] else 0
    if screen is not None:
        review.display(screen)
    elif run["queue"]:
        print("旧版清单，仅按事件链接粗查，不能证明逐页读过。")
    print(
        "优先项未读",
        len(r["unreviewed"]),
        "登记",
        r["checked"],
        "仅内部待查（缺日期）",
        r["pending_undated"],
        "可候选展示的有日期 T 行号（再核正文）",
        r["display_pending"],
        "动态登记",
        r["news"],
        "作者实践",
        r["practice"],
        "登记中窗内合计",
        r["in_window"],
        json.dumps(r["classes"]),
    )
    heat = r["heat"]
    print(
        "热度单列",
        str(heat["reviewed"]) + "/" + str(heat["required"]),
        json.dumps(heat["decisions"], ensure_ascii=False),
        "补查合格行",
        r["added_eligible"],
        "未读到内容的候选" if screen is not None else "未登记队列",
        len(r["unreviewed_queue"]),
        " ".join(r["unreviewed_queue"]),
    )
    for k in ("errors", "goals", "next"):
        if r[k]:
            print(k + " / " + "；".join(r[k]))
    print(
        "只检查清单格式、显性冲突及缺口。此结果不证明事实、独立性、时间出处或全网覆盖。"
    )
    gaps = coverage["gaps"] or (screen and screen["unread"])
    return 1 if r["errors"] else 2 if gaps else 0


if __name__ == "__main__":
    raise SystemExit(main())
