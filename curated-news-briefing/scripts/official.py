"""Plan and verify browser-only official update checks. No file or network access."""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from urllib.parse import unquote, urlsplit
from zoneinfo import ZoneInfo

UTC = timezone.utc
PREVIEW = re.compile(
    r"(?:^|[.\-_]|(?<=\d))(?:alpha|beta|rc|nightly|dev|preview|canary)(?:[.\-_]|\d|$)",
    re.IGNORECASE,
)
MARKER = re.compile(r"O[0-9]{1,3}", re.IGNORECASE)
ROLE = {"github-blog": "GitHub Changelog", "hf-blog": "Hugging Face Blog"}


def plan(routes, native):
    """Build the required set only from routes already selected for this run."""
    jobs = []
    for route in routes:
        sid = route["source"]
        if sid not in native:
            continue
        url = route["url"]
        if sid in ROLE:
            name = ROLE[sid]
            fallback = (
                "https://blog.github.com/changelog/feed/"
                if sid == "github-blog"
                else "https://huggingface.co/blog/feed.xml"
            )
        else:
            name = urlsplit(url).path.strip("/").removesuffix("/releases")
            # The browser can inspect the official public listing. Use a small
            # JSON page only when the original HTML lacks absolute timestamps.
            fallback = "https://api.github.com/repos/" + name + "/releases?per_page=2"
        jobs.append(
            dict(
                id=f"O{len(jobs) + 1:02d}",
                source=sid,
                name=name,
                url=url,
                alternate=fallback,
            )
        )
    return jobs


def instructions(jobs, start, end):
    if not jobs:
        return []
    text = [
        f"首轮官方更新，共 {len(jobs)} 个入口。先完成这些，再看社区。窗口 [{start}, {end})。",
        "仅通过已有权限的浏览器分批直开主入口。按发表时间核到起点之前。每个来源保留实际所见的新条目及第一条早于起点的记录。",
        "events.txt 四栏：O编号|带时区的发表时间或日期|版本标签页或具体文章直链|版本/标题与依据。每条一行，可重复来源编号。打不开写 O编号|-|-|受限 原因，未查须明示。",
        "缺时刻先核原站页面的绝对时间。备用只在现有浏览权限内按需读。GitHub 用 published_at、prerelease 和 html_url，博客用 pubDate，Hugging Face 看主博客文章流和同站订阅，忽略 Community/Trending 和置顶顺序。",
    ]
    for i, job in enumerate(jobs):
        if not i % 4:
            text.append(f"第 {i // 4 + 1} 批")
        text.append(f"{job['id']} {job['name']} {job['url']}  备用 {job['alternate']}")
    text.append(
        "先运行 check.py 的 --official-only 模式。受限及日期缺口不算无更新，版本预览不算正式发布。"
    )
    return text


def official_link(job, raw):
    """Validate a concrete publisher article or release, not just an allowed host."""
    if any(c.isspace() or ord(c) < 32 for c in raw):
        raise ValueError("直链不能含空白字符")
    p = urlsplit(raw)
    if p.scheme != "https" or p.query or p.fragment or p.netloc != p.hostname:
        raise ValueError("请用该官方条目的干净 HTTPS 直链")
    path = unquote(p.path).rstrip("/")
    if (
        not path
        or re.search(r"[\s\\|<>?#%\x00-\x1f]", path)
        or any(s in ("", ".", "..") for s in path.split("/")[1:])
    ):
        raise ValueError("无效的条目路径")
    if job["source"] == "github-blog":
        ok = p.hostname in ("github.blog", "blog.github.com") and bool(
            re.fullmatch(r"/changelog/(?:20\d\d-\d\d-\d\d-)[^/]+", path)
        )
    elif job["source"] == "hf-blog":
        ok = (
            p.hostname == "huggingface.co"
            and bool(re.fullmatch(r"/blog/(?:[^/]+/)?[^/]+", path))
            and not re.search(
                r"/(?:feed(?:\.xml)?|community|tag|page|search|category|archive)(?:/|$)",
                path,
            )
        )
    else:
        prefix = urlsplit(job["url"]).path.rstrip("/") + "/tag/"
        ok = (
            p.hostname == "github.com"
            and path.lower().startswith(prefix.lower())
            and len(path) > len(prefix)
        )
    if not ok:
        raise ValueError(
            "给出对应项目的 releases/tag/ 版本直链或该博客的具体文章，目录、第三方和其他项目不算"
        )
    return path.split("/")[-1]


def classify(value, start, end):
    """Unzoned dates represent a conservative interval, never midnight UTC."""
    if value == "-":
        return "unknown"
    if re.fullmatch(r"20\d\d-\d\d-\d\d(?:@[^ ]+)?", value):
        day, _, zone = value.partition("@")
        day = date.fromisoformat(day)
        if zone:
            tz = ZoneInfo(zone)
            a = datetime.combine(day, time.min, tz).astimezone(UTC)
            b = datetime.combine(day + timedelta(days=1), time.min, tz).astimezone(UTC)
        else:
            zero = datetime.combine(day, time.min, UTC)
            a, b = zero - timedelta(hours=14), zero + timedelta(hours=36)
    else:
        if not re.fullmatch(
            r"20\d\d-\d\d-\d\d[T ]\d\d:\d\d(?::\d\d(?:\.\d{1,6})?)?(?:Z|[+-]\d\d:\d\d)",
            value,
        ):
            raise ValueError("时间需带时区，只有日期用 YYYY-MM-DD，无时间填 -")
        a = datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)
        b = a + timedelta(microseconds=1)
    if b <= start:
        return "before"
    if a >= end:
        return "after"
    return "within" if start <= a and b <= end else "boundary"


def audit(jobs, ledger, start, end):
    """A recorded attempt, an observed item and a covered interval are different."""
    by_id = {job["id"]: job for job in jobs}
    evidence = defaultdict(list)
    failures, invalid, issues, seen = {}, set(), [], set()
    for n, fields in ledger:
        k = fields[0].upper()
        try:
            if k not in by_id:
                raise ValueError("不在本次官方清单中")
            if len(fields) != 4:
                raise ValueError("官方项用四栏：O编号|发表时间|具体直链|说明")
            _, when, link, note = fields
            if len(note) < 4 or note in {
                "已查无更新",
                "未发现更新",
                "没有新版本",
                "已检查完毕",
            }:
                raise ValueError("写明所见版本、标题、时间依据或实际障碍")
            if k in failures:
                raise ValueError("失败记录与其他记录冲突，补查后替换原行")
            if when == "-" and link == "-":
                if evidence[k] or not re.match(r"^(受限|未查)[ ：:，,].+", note):
                    raise ValueError("无直链需注明受限或未查及原因，不能代替已有证据")
                failures[k] = note
                continue
            if note.startswith(("未查", "受限")):
                raise ValueError("未读到条目时用两个 - 标注，不能凭猜测的直链算已打开")
            key = official_link(by_id[k], link)
            ident = (k, unquote(urlsplit(link).path).rstrip("/"))
            if ident in seen:
                raise ValueError("同一条目的记录重复，合并后再核对")
            seen.add(ident)
            scope = classify(when, start, end)
            if by_id[k]["source"] == "github-blog" and when != "-":
                # A dated slug catches a common year/day typo. Allow for time zone edges.
                if (
                    abs(
                        (
                            date.fromisoformat(key[:10]) - date.fromisoformat(when[:10])
                        ).days
                    )
                    > 1
                ):
                    raise ValueError("文章路径日期与登记日期不符")
            if (
                re.search(
                    r"仅(?:有|据|用)?\s*(?:搜索摘要|updated|created_at|标签时间|快照|提交时间|抓取时间)",
                    note,
                    re.IGNORECASE,
                )
                and when != "-"
            ):
                raise ValueError("该字段不能证实发布时间，改用发布时刻或填 -")
            preview = by_id[k]["source"] not in ROLE and bool(
                PREVIEW.search(key)
                or re.search(
                    r"(?<!非)预览版|(?<!非)预发行|(?<!非)预发布|prerelease\s*[:=]?\s*true|pre-release",
                    note,
                    re.IGNORECASE,
                )
            )
            evidence[k].append(
                dict(
                    row=n,
                    time=when,
                    url=link,
                    note=note,
                    scope=scope,
                    preview=preview,
                    entry=key,
                )
            )
        except (ValueError, OverflowError, KeyError) as exc:
            invalid.add(k)
            issues.append(f"第{n}行 {k} {str(exc)[:94]}")
    results = []
    for k, job in by_id.items():
        entries = evidence[k]
        problem = failures.get(k, "")
        if k in invalid:
            state = "invalid"
        elif not entries:
            state = "blocked" if problem.startswith("受限") else "missing"
        elif any(x["scope"] in ("unknown", "boundary") for x in entries):
            state = "uncertain"
        elif not any(x["scope"] == "before" for x in entries):
            state = "partial"
        else:
            state = "covered"
        results.append(dict(**job, state=state, evidence=entries, reason=problem))
    missing = [x["id"] for x in results if x["state"] == "missing"]
    if missing:
        issues.append(
            "官方入口未查 "
            + " ".join(missing)
            + "。回清单分批打开并核对，不得登记成无更新。"
        )
    gaps = [x["id"] for x in results if x["state"] != "covered"]
    inside = [
        dict(id=x["id"], **r)
        for x in results
        if x["state"] != "invalid"
        for r in x["evidence"]
        if r["scope"] == "within"
    ]
    return dict(
        required=len(jobs),
        opened=sum(bool(x["evidence"]) and x["state"] != "invalid" for x in results),
        covered=len(jobs) - len(gaps),
        gaps=gaps,
        missing=missing,
        blocked=[x["id"] for x in results if x["state"] == "blocked"],
        window_items=inside,
        previews=sum(x["preview"] for x in inside),
        errors=issues,
        sources=results,
    )


def next_steps(report):
    labels = {
        "partial": "列表尚未覆盖到起点，继续往前查",
        "uncertain": "日期跨界或时间未知，补发行时间或保留待核",
        "blocked": "原站受限，标缺口，不填无更新",
        "invalid": "修正记录",
        "missing": "先打开官方入口",
    }
    for x in report["sources"]:
        if x["state"] in labels:
            yield x["id"] + " " + labels[x["state"]] + " " + x["url"]


def disposition(report, events):
    """Require follow-up or a substantive exclusion for dated, non-preview leads."""
    pending = []
    urls = {
        v["fact"].rstrip("/")
        for v in events
        if v["level"] in ("A", "B", "P", "T", "C", "H", "X")
    }
    for item in report["window_items"]:
        if (
            item["preview"]
            or item["url"].rstrip("/") in urls
            or re.search(
                r"(?:排除|跳过|未收|并入|待核|不收|未选|未入选)[，,：: ]*[^，。\s]{3,}",
                item["note"],
            )
        ):
            continue
        pending.append(
            f"{item['id']} {item['entry']} 窗内条目需读详情并登记，或在官方行写明排除、待核或合并依据"
        )
    return pending
