"""Visible, dated release-note headings. No inference of exact publication times."""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from html.parser import HTMLParser

# id, desk, public schedule of changes; credentials are not supported.
ENDPOINTS = [
    ("deepseek-log", "cn", "https://api-docs.deepseek.com/updates/"),
    (
        "bailian-log",
        "cn",
        "https://help.aliyun.com/zh/model-studio/newly-released-models",
    ),
    (
        "claude-log",
        "world",
        "https://platform.claude.com/docs/en/release-notes/overview",
    ),
    ("codex-log", "code", "https://learn.chatgpt.com/docs/changelog"),
    ("mistral-log", "world", "https://docs.mistral.ai/resources/release-notes"),
    ("cursor-log", "code", "https://cursor.com/changelog"),
    ("notion-log", "office", "https://www.notion.com/releases"),
]
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
DATE = re.compile(
    r"^(?:date\s*:\s*)?(?:(20\d\d)-(\d\d)-(\d\d)|([a-z]{3,9})\s+(\d{1,2}),?\s+(20\d\d))$",
    re.IGNORECASE,
)


def day(s):
    m = DATE.fullmatch(s.strip().replace("\u200b", "").strip())
    if not m:
        return None
    y, mo, d, month, number, year = m.groups()
    try:
        if y:
            return date(int(y), int(mo), int(d))
        return date(int(year), MONTHS.index(month.lower()[:3]) + 1, int(number))
    except ValueError:
        return None


class Dated(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ignore = None
        self.tokens = []
        self.current = ""

    def handle_starttag(self, tag, attrs):
        if (
            tag
            in (
                "head",
                "script",
                "style",
                "svg",
                "noscript",
                "template",
                "nav",
                "footer",
            )
            and not self.ignore
        ):
            self.ignore = tag
        if not self.ignore and tag in ("h1", "h2", "h3", "h4", "time"):
            self.current = tag

    def handle_endtag(self, tag):
        if self.ignore == tag:
            self.ignore = None
        if self.current == tag:
            self.current = ""

    def handle_data(self, text):
        if not self.ignore and text.strip() and len(self.tokens) < 12000:
            self.tokens.append((self.current, text.strip()[:160]))


def extract(raw, source, start, end, clean):
    doc = Dated()
    doc.feed(raw.decode("utf-8"))
    doc.close()
    stamps = []
    for i, (tag, text) in enumerate(doc.tokens):
        if source in ("deepseek-log", "bailian-log", "claude-log") and tag not in (
            "h2",
            "h3",
        ):
            continue
        if source in ("cursor-log", "notion-log") and tag != "time":
            continue
        when = day(text)
        if when:
            stamps.append((i, when))
    if not stamps:
        raise ValueError("unrecognized release notes")
    entries = []
    # Only candidate intersection. The publisher's actual zone still needs verification.
    for index, (i, dt) in enumerate(stamps):
        midnight = datetime.combine(dt, time.min, timezone.utc)
        if (
            midnight - timedelta(hours=14) >= end
            or midnight + timedelta(hours=36) <= start
        ):
            continue
        j = stamps[index + 1][0] if index + 1 < len(stamps) else len(doc.tokens)
        block = doc.tokens[i + 1 : min(i + 13, j)]
        if source == "bailian-log":
            fragments = [s for tag, s in block if tag == "h4"]
        else:
            fragments = [
                s for tag, s in block if s not in ("#", "·", "$", "\u200b", "Changelog")
            ]
        summary = clean(" ".join(fragments), 94)
        stamp = {"date": dt.isoformat(), "lead": summary}
        if summary and stamp not in entries:
            entries.append(stamp)
    return len(stamps), entries[:6]
