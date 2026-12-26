"""Read the visible headlines on fixed public indexes, without following article links."""

import re
from html.parser import HTMLParser


class Headlines(HTMLParser):
    def __init__(self, provider):
        super().__init__(convert_charrefs=True)
        self.provider = provider
        self.instant = None
        self.rows = []
        self.current = None
        self.in_date = False
        self.seen = set()

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if self.provider == "it-desk" and tag == "li":
            self.instant = None
        if tag == "div" and data.get("data-ot"):
            self.instant = data.get("data-ot")
        if self.provider == "zhidx" and tag == "div":
            self.in_date = "ilr-time" in (data.get("class") or "").split()
        if tag != "a":
            return
        href = data.get("href") or ""
        if self.provider == "it-desk":
            if "title" not in (data.get("class") or "").split() or not re.fullmatch(
                r"https://www\.ithome\.com/\d+/\d+/\d+\.htm", href
            ):
                return
            if data.get("title"):
                self.rows.append((data["title"], href, self.instant))
        if (
            self.provider == "zhidx"
            and re.fullmatch(r"https://zhidx\.com/p/\d+\.html", href)
            and data.get("title")
            and href not in self.seen
        ):
            self.seen.add(href)
            self.rows.append((data["title"], href, None))
            self.current = len(self.rows) - 1
        if self.provider == "aibase":
            label = (data.get("aria-label") or "").strip()
            if re.fullmatch(r"/(?:zh/)?news/\d+", href) and label:
                title = re.sub(r"^阅读文章[：:]\s*", "", label)
                self.rows.append((title, "https://www.aibase.com" + href, None))

    def handle_data(self, data):
        if self.in_date and self.current is not None:
            hint = data.strip()
            if re.fullmatch(r"\d{2}-\d{2}", hint):
                # Only a discovery hint. Never infer a time or a year from this field.
                t, u, _ = self.rows[self.current]
                self.rows[self.current] = (t, u, hint)
            self.current = None

    def handle_endtag(self, tag):
        if tag == "div":
            self.in_date = False


def extract(data, provider):
    doc = Headlines(provider)
    doc.feed(data.decode("utf-8"))
    doc.close()
    if not doc.rows:
        raise ValueError("index format changed")
    return doc.rows[:60]
