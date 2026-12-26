"""Compare discovery modes on one set of public responses. No accounts or disk cache."""

import argparse
import json
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1] / "curated-news-briefing"
sys.path.insert(0, str(ROOT / "scripts"))
import collect as c


def compare(start, end, fetch):
    """Retrieve once. Baseline can only replay, even when a public endpoint fails."""
    cache = {}
    absent = []

    def capture(url, deadline):
        try:
            cache[url] = fetch(url, deadline)
            return cache[url]
        except Exception:
            cache[url] = None
            raise

    def replay(url, deadline):
        if url not in cache:
            absent.append(url)
            raise ValueError("unavailable for replay")
        if cache[url] is None:
            raise TimeoutError("failed during capture")
        return cache[url]

    try:
        full = c.collect(start, end, omit=c.NATIVE, fetch=capture, scan_limit=10)
        drops = c.NATIVE | set(c.SHOW_MARKETS) | {"zhidx"}
        with patch.object(c, "EXTRA", []):
            basic = c.collect(start, end, omit=drops, fetch=replay)
        if absent:
            raise RuntimeError("baseline requested an uncaptured source")
    finally:
        cache.clear()

    def urls(run):
        return {x["url"] for x in run["queue"] + run["overflow"]}

    def stats(run):
        m = run["metrics"]
        return {
            "entries_ok": m["ok"],
            "entries_tried": m["sources"],
            "matched_urls": m["unique_urls"],
            "in_queue": len(run["queue"]),
            "priority": len(run["focus"]),
            "directions": len(run["queue_counts"]),
            "failed": [x["source"] for x in run["sources"] if x["status"] != "ok"],
        }

    extra = urls(full) - urls(basic)
    fresh = [r for r in full["queue"] if r["url"] in extra]
    if urls(basic) - urls(full):
        raise RuntimeError("baseline data missing in the expanded pool")
    return {
        "window": [full["start"], full["end"]],
        "baseline": stats(basic),
        "expanded": stats(full),
        "additional_urls": len(extra),
        "additional_urls_in_queue": len(fresh),
        "additional_outlets_in_queue": sorted({x["source"] for x in fresh}),
        "additional_priority_urls": sum(bool(x.get("focus")) for x in fresh),
        "directions_gained": sorted(
            set(full["queue_counts"]) - set(basic["queue_counts"])
        ),
        "directions_lost": sorted(
            set(basic["queue_counts"]) - set(full["queue_counts"])
        ),
        "note": "只比较候选发现。标题命中不等于事实已核，需另读原文。",
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--start", required=True, help="Inclusive ISO datetime with offset")
    p.add_argument("--end", required=True, help="Exclusive ISO datetime with offset")
    p.add_argument("--live", action="store_true", help="Run one public collection")
    args = p.parse_args()
    start, end = c.parse_time(args.start), c.parse_time(args.end)
    if not start or not end or not start < end:
        p.error("supply a valid interval with explicit offsets")
    if not args.live:
        p.error("no requests made. Use --live for one public comparison")
    report = compare(start, end, c.get_bytes)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not report["baseline"]["entries_ok"]:
        raise SystemExit("no working baseline source")


if __name__ == "__main__":
    main()
