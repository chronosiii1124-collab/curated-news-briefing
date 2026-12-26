"""Bounded public discussion index. No comment text, user handles or profiles are saved."""

from __future__ import annotations

import hashlib
import html
import json
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import urlencode

UTC = timezone.utc
HN = "https://hn.algolia.com/api/v1/search_by_date"
V2 = "https://www.v2ex.com/api/topics/hot.json"
REPLIES = "https://www.v2ex.com/api/replies/show.json?topic_id="
SOURCES = [
    ("hn-heat", "heat", "mixed", "community", HN),
    ("v2-hot", "heat", "mixed", "community", V2),
]
# Specific terms for a reply signal. "Machine", "agent", "GPU" alone are too broad.
TERMS = re.compile(
    r"(?<![a-z])(?:ai|agi|llms?|gpts?|rag|mcp|chatgpt|codex|copilot|claude|gemini|"
    r"anthropic|openai|deepseek|qwen|grok|llama|chatbot|sonnet|opus|cursor)(?![a-z])|"
    r"artificial intelligence|machine learning|language models?|coding agents?|"
    r"vibe.?cod|generative (?:ai|model)|diffusion model|agentic|neural net|"
    r"大模型|语言模型|人工智能|智能体|通义千问|豆包|智谱|机器学习|提示词|生成式|多模态",
    re.IGNORECASE,
)


def ident(x):
    return str(x) if re.fullmatch(r"[1-9][0-9]{0,15}", str(x)) else ""


def integer(x):
    return x if type(x) is int and 0 <= x <= 253402300799 else None


def iso(x):
    return datetime.fromtimestamp(x, UTC).isoformat() if x is not None else None


def clock():
    return datetime.now(UTC).isoformat(timespec="seconds")


def hint(value):
    # Do not let quoted HTML or a URL full of keywords supply a topic by themselves.
    raw = html.unescape(str(value or "")[:5000])
    return bool(TERMS.search(re.sub(r"<[^>]*>|https?://\S+", " ", raw)))


def query(lo, hi, key="", size=1000):
    return (
        HN
        + "?"
        + urlencode(
            {
                "tags": "comment" + (",story_" + key if key else ""),
                "hitsPerPage": size,
                "numericFilters": f"created_at_i>={lo},created_at_i<{hi}",
                "attributesToRetrieve": "story_id,created_at_i,story_title"
                + (",comment_text" if key and size < 1000 else ""),
                "attributesToHighlight": "none",
            }
        )
    )


def source_page(site, key):
    return (
        "https://news.ycombinator.com/item?id="
        if site == "hn-heat"
        else "https://www.v2ex.com/t/"
    ) + key


def request(url, fetch, deadline):
    log = {"url": url}
    try:
        if time.monotonic() >= deadline:
            raise TimeoutError
        data = fetch(url, min(deadline, time.monotonic() + 16))
        obj = json.loads(data)
        log.update(bytes=len(data), at=clock())
        return obj, log
    except Exception as error:
        log.update(
            error=(
                "HTTP " + str(error.code)
                if hasattr(error, "code")
                else type(error).__name__
            ),
            at=clock(),
        )
        return None, log


def seed(key, title, post=None, body=False, total=None):
    return dict(key=key, title=title, post=post, body=body, total=total, hits={})


def hn_seeds(data, clean, start, end):
    """The ordinary new-story feed adds dates and a fallback, before any title test."""
    out = {}
    for s in json.loads(data).get("hits", []):
        if not isinstance(s, dict):
            continue
        k, stamp = ident(s.get("objectID")), integer(s.get("created_at_i"))
        if k and stamp is not None and start.timestamp() <= stamp < end.timestamp():
            out[k] = [clean(s.get("title")), stamp, integer(s.get("num_comments"))]
    return out


def hn_index(lo, hi, fetch, deadline, clean, quick):
    # Count every available comment in small half-open slices. The search endpoint
    # caps results at 1000. Split saturated ranges instead of using page=1 blindly.
    n = min(1 if quick else 12, max(1, math.ceil((hi - lo) / 7200)))
    edges = [lo + (hi - lo) * i // n for i in range(n + 1)]
    todo = list(zip(edges, edges[1:]))
    remaining = 4 if quick else 20
    logs, missing, threads, seen = [], [], {}, set()
    retried = set()

    def load(pair):
        a, b = pair
        obj, log = request(query(a, b), fetch, deadline)
        log.update(start=a, end=b)
        if not isinstance(obj, dict) or not isinstance(obj.get("hits"), list):
            log.setdefault("error", "invalid index")
            return [], log
        hits = obj["hits"]
        total = integer(obj.get("nbHits"))
        log.update(records=len(hits), total=total)
        if total is None or total < len(hits) or obj.get("exhaustiveNbHits") is False:
            log["uncertain"] = True
        log["truncated"] = (total is not None and total > len(hits)) or (
            len(hits) >= 1000 and log.get("uncertain", False)
        )
        return hits, log

    with ThreadPoolExecutor(max_workers=3) as pool:
        while todo and remaining > 0 and time.monotonic() < deadline:
            batch, todo = todo[:remaining], todo[remaining:]
            remaining -= len(batch)
            for hits, log in pool.map(load, batch):
                logs.append(log)
                a, b = log["start"], log["end"]
                if (
                    log.get("error")
                    in {"TimeoutError", "HTTP 502", "HTTP 503", "HTTP 504"}
                    and (a, b) not in retried
                    and remaining > len(todo)
                    and time.monotonic() < deadline
                ):
                    retried.add((a, b))
                    todo.append((a, b))
                    continue
                times = []
                for hit in hits:
                    if not isinstance(hit, dict):
                        log["invalid"] = True
                        continue
                    cid, k = ident(hit.get("objectID")), ident(hit.get("story_id"))
                    t = integer(hit.get("created_at_i"))
                    if not cid or not k or t is None or not a <= t < b:
                        log["invalid"] = True
                        continue
                    times.append(t)
                    if cid in seen:
                        continue
                    seen.add(cid)
                    if k not in threads:
                        threads[k] = seed(k, clean(hit.get("story_title")))
                    threads[k]["hits"][cid] = (t, False)
                if log.get("error") or log.get("invalid") or log.get("uncertain"):
                    missing.append([a, b])
                if log.get("truncated"):
                    # Overlap the oldest second to retain equal-timestamp comments.
                    earlier = min(times, default=b) + 1
                    if a < earlier < b and times == sorted(times, reverse=True):
                        todo.append((a, earlier))
                    elif b - a > 1:
                        pivot = (a + b) // 2
                        todo.extend([(a, pivot), (pivot, b)])
                    else:
                        missing.append([a, b])
        # Keep the bulk pass light. For heavily discussed, ambiguous titles only,
        # examine a bounded comment sample. The sample never supplies the count.
        candidates = sorted(
            (
                k
                for k, rec in threads.items()
                if not hint(rec["title"]) and len(rec["hits"]) >= 3
            ),
            key=lambda k: (-len(threads[k]["hits"]), k),
        )
        targets = candidates[: min(remaining, 1 if quick else 6)]

        def clues(k):
            obj, log = request(query(lo, hi, k, 48), fetch, deadline)
            log.update(sample=k)
            if not isinstance(obj, dict) or not isinstance(obj.get("hits"), list):
                log.setdefault("error", "invalid sample")
                return log
            checked = {}
            for hit in obj["hits"][:48]:
                if not isinstance(hit, dict) or ident(hit.get("story_id")) != k:
                    continue
                cid = ident(hit.get("objectID"))
                t = integer(hit.get("created_at_i"))
                if (
                    cid in threads[k]["hits"]
                    and t is not None
                    and lo <= t < hi
                    and threads[k]["hits"][cid][0] == t
                    and hit.get("comment_text")
                ):
                    checked[cid] = hint(hit["comment_text"])
            threads[k]["sample"] = len(checked), sum(checked.values())
            log["records"] = len(checked)
            return log

        if time.monotonic() < deadline:
            logs.extend(pool.map(clues, targets))
    return threads, logs, missing + [list(x) for x in todo]


def v2_index(lo, hi, fetch, deadline, clean, quick):
    obj, index = request(V2, fetch, deadline)
    logs, threads = [index], {}
    if not isinstance(obj, list) or not obj:
        index.setdefault("error", "invalid list")
        return threads, logs, ["hot"]
    index["records"] = len(obj)
    for item in obj[:10]:
        if not isinstance(item, dict) or item.get("deleted"):
            continue
        k, post = ident(item.get("id")), integer(item.get("created"))
        if not k or not post or post >= hi:
            continue
        title = clean(item.get("title"))
        threads[k] = seed(
            k, title, post, hint(item.get("content")), integer(item.get("replies"))
        )
    # The hot list is a changing snapshot. Count reply timestamps, never the total
    # on the snapshot, even for a topic opened in the requested window.
    targets = list(threads)
    if quick:
        targets.sort(
            key=lambda k: not (hint(threads[k]["title"]) or threads[k]["body"])
        )
        targets = targets[:4]

    def load(k):
        data, log = request(REPLIES + k, fetch, deadline)
        rec = threads[k]
        if not isinstance(data, list):
            log.setdefault("error", "invalid replies")
            rec["partial"] = True
            return log
        rows = set()
        for hit in data:
            if not isinstance(hit, dict) or ident(hit.get("topic_id")) != k:
                log["invalid"] = True
                continue
            cid, t = ident(hit.get("id")), integer(hit.get("created"))
            if not cid or t is None or t < rec["post"]:
                log["invalid"] = True
                continue
            if cid in rows:
                continue
            rows.add(cid)
            if lo <= t < hi:
                rec["hits"][cid] = (t, hint(hit.get("content")))
        log.update(records=len(rows), window=len(rec["hits"]))
        rec["partial"] = bool(
            log.get("invalid") or rec["total"] is None or len(rows) < rec["total"]
        )
        if rec["partial"]:
            log["uncertain"] = True
        return log

    with ThreadPoolExecutor(max_workers=2) as pool:
        logs.extend(pool.map(load, targets))
    missing = [k for k, s in threads.items() if k not in targets or s.get("partial")]
    for k in missing:
        threads[k]["partial"] = True
    if not threads:
        missing.append("no matching topics on current snapshot")
    return threads, logs, missing


def summarize(site, rec, lo, hi):
    k, hits = rec["key"], rec["hits"]
    times = [t for t, _ in hits.values()]
    count = len(hits)
    sampled = (
        (count, sum(match for _, match in hits.values()))
        if site == "v2-hot"
        else (0, 0)
    )
    sample, related = rec.get("sample", sampled)
    reason = []
    if hint(rec["title"]):
        reason.append("标题")
    if rec["body"]:
        reason.append("主帖")
    if related >= 3 and related * 5 >= sample:
        reason.append("回复")
    return {
        "site": site,
        "thread": k,
        "title": rec["title"] or "标题待核",
        "url": source_page(site, k),
        "stat_url": query(lo, hi, k) if site == "hn-heat" else REPLIES + k,
        "post": iso(rec["post"]),
        "first": iso(min(times)) if times else None,
        "last": iso(max(times)) if times else None,
        "count": count,
        "partial": rec.get("partial", False),
        "matches": related,
        "sample": sample,
        "clue": "+".join(reason),
        "snapshot_total": rec.get("total"),
        "id_hash": hashlib.sha256(",".join(sorted(hits, key=int)).encode()).hexdigest(),
    }


def rank(site, threads, lo, hi, quick=False):
    # Counts only compete inside a platform. Keep one unrestricted place even if
    # neither title, text nor commenters name the topic. No automatic publication.
    measured, fallback = [], []
    for rec in threads.values():
        if not rec["hits"] and not (rec.get("partial") and rec.get("total")):
            continue
        r = summarize(site, rec, lo, hi)
        if r["count"]:
            measured.append(r)
        else:
            fallback.append(r)
    measured.sort(key=lambda r: (-r["count"], r["partial"], r["thread"]))
    fallback.sort(key=lambda r: (-r["snapshot_total"], r["thread"]))
    rows = measured + fallback
    for i, row in enumerate(measured, 1):
        row["sample_rank"] = i
    # A passing mention in a long post must not outrank a thread about the subject.
    # Replies can independently rescue opaque headlines and topics outside the lexicon.
    relevant = [r for r in rows if r["clue"]]
    clear = [r for r in relevant if "标题" in r["clue"] or "回复" in r["clue"]]
    selected = []

    def pick(pool, limit):
        for r in pool:
            if len(selected) >= limit:
                break
            if r not in selected:
                selected.append(r)

    if quick:
        pick(clear or relevant or rows, 1)
        pick(rows, 2)
    else:
        # Ensure a bounded opportunity for new posts and for older discussions
        # with activity now. Undated posts need a manual date check.
        pick([r for r in clear if r["post"] and r["post"] >= iso(lo)], 3)
        pick(clear, 4)
        if site == "hn-heat":
            pick([r for r in clear if not r["post"] or r["post"] < iso(lo)], 5)
        pick(relevant, 4)
        pick(rows, len(selected) + 1)
    selected.sort(key=lambda x: rows.index(x))
    for r in selected:
        if not r["clue"]:
            r["clue"] = "跨题抽查"
    return selected, [dict(r) for r in rows[:12]]


def gather(site, start, end, fetch, deadline, clean, quick=False):
    lo, hi = math.ceil(start.timestamp()), math.ceil(end.timestamp())
    if hi <= lo:
        return {}, [], []
    if site == "hn-heat":
        return hn_index(lo, hi, fetch, deadline, clean, quick)
    if site == "v2-hot":
        return v2_index(lo, hi, fetch, deadline, clean, quick)
    raise ValueError("unknown community")


def finalize(groups, seeds, start, end, quick=False):
    lo, hi = math.ceil(start.timestamp()), math.ceil(end.timestamp())
    report, picks = {}, []
    for site, (threads, logs, missing) in groups.items():
        if site == "hn-heat":
            for k, (title, stamp, total) in seeds.items():
                if k in threads:
                    threads[k].update(
                        title=title or threads[k]["title"], post=stamp, total=total
                    )
                elif missing and total:
                    threads[k] = seed(k, title, stamp, total=total)
            for rec in threads.values():
                rec["partial"] = bool(missing)
        chosen, leading = rank(site, threads, lo, hi, quick)
        unit = "评论" if site == "hn-heat" else "回复"
        name = "Hacker News" if site == "hn-heat" else "V2EX"
        for i, item in enumerate(chosen, 1):
            item.update(
                id=("RH" if site == "hn-heat" else "RV") + str(i),
                unit=unit,
                platform=name,
            )
        picks.extend(chosen)
        errors = sum("error" in x for x in logs)
        state = (
            "failed"
            if errors and errors == len(logs)
            else "partial"
            if missing
            or any(x.get("sample") and x.get("error") for x in logs)
            or not logs
            else "ok"
        )
        report[site] = dict(
            platform=name,
            status=state,
            requests=len(logs),
            failures=errors,
            gaps=missing,
            sources=logs,
            threads=sum(bool(r["hits"]) for r in threads.values()),
            records=sum(len(r["hits"]) for r in threads.values()),
            sampled_at=max((x["at"] for x in logs), default=None),
            leaders=leading,
            selected=len(chosen),
        )
    return {"platforms": report, "review": picks}


def lines(heat):
    if not heat.get("platforms"):
        return []
    out = [
        "【独立热度必核】只计窗内去重评论／回复，按站排序。话题相关性及事实均待核。"
        "每项在 events.txt 单独写 编号|讨论、合并、排除或待核|具体依据。"
    ]
    for site, data in heat["platforms"].items():
        domain = "讨论索引" if site == "hn-heat" else "当前热榜快照"
        out.append(
            f"{data['platform']} {domain} {data['status']} "
            f"有记录的帖 {data['threads']}，互动 {data['records']}，"
            f"采样 {data['sampled_at']}，缺口 {len(data['gaps'])}。"
        )
        if data["status"] != "ok":
            out.append("本入口有缺口，回原站核对。勿报准确排名或用当前总数补窗内数。")
        for r in heat["review"]:
            if r["site"] != site:
                continue
            n = (
                ("至少" if r["partial"] else "") + str(r["count"])
                if r["count"]
                else "未知"
            )
            out.append(
                f"{r['id']} {r['title'][:88]} {r['url']} "
                f"窗内{r['unit']} {n}（{r['clue']}），发帖 {r['post'] or '待核'}"
            )
    return out
