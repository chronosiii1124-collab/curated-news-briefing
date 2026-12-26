"""Metadata and outgoing evidence links from a few allowlisted public article pages."""

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

# Empty by design for link aggregators, external posts, search hits and all media URLs.
# Links found in an article are displayed as leads, never followed automatically.
PAGES = {
    "zhidx": ("zhidx.com", r"/p/\d+\.html"),
    "v2-create": ("www.v2ex.com", r"/t/\d+"),
    "v2-code": ("www.v2ex.com", r"/t/\d+"),
    "hn-show": ("news.ycombinator.com", r"/item"),
    "dev-llm": ("dev.to", r"/[\w-]+/[\w-]+"),
    "it-desk": ("www.ithome.com", r"/\d+/\d+/\d+\.htm"),
    "tmtpost": ("www.tmtpost.com", r"/\d+\.html"),
    "aws": ("aws.amazon.com", r"/blogs/machine-learning/[\w-]+/?"),
    "cloudflare": ("blog.cloudflare.com", r"/[\w-]+/?"),
    "qbit": ("www.qbitai.com", r"/20\d\d/\d\d/\d+\.html"),
    "ithome": ("www.ithome.com", r"/\d+/\d+/\d+\.htm"),
    "pm": ("www.woshipm.com", r"/[a-zA-Z0-9_-]+/\d+\.html"),
    "geekpark": ("www.geekpark.net", r"/news/\d+"),
    "infoq": ("www.infoq.cn", r"/article/[0-9a-zA-Z_-]+"),
    "ifanr": ("www.ifanr.com", r"/\d+/?"),
    "techcrunch": ("techcrunch.com", r"/20\d\d/\d\d/\d\d/[\w-]+/?"),
    "decoder": ("the-decoder.com", r"/[\w-]+/?"),
    "langchain": ("www.langchain.com", r"/blog/[\w-]+/?"),
    "simon": ("simonwillison.net", r"/20\d\d/[a-zA-Z]+/\d+/[\w-]+/?"),
    "openai": ("openai.com", r"/index/[\w-]+/?"),
    "google": ("blog.google", r"/[\w/-]+/?"),
    "deepmind": ("deepmind.google", r"/blog/[\w-]+/?"),
    "hf-blog": ("huggingface.co", r"/blog/[\w/-]+"),
    "github-blog": ("github.blog", r"/changelog/[\w-]+/?"),
    "workspace": ("workspaceupdates.googleblog.com", r"/20\d\d/\d\d/[\w-]+\.html"),
    "verge": ("www.theverge.com", r"/[\w/-]+"),
    "catalog": ("openrouter.ai", r"/[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.:-]+"),
}
ORIGINAL = re.compile(
    r"https://(?:(?:www\.)?(?:github\.com/[^/]+/[^/?#]+|huggingface\.co/[^/]+/[^?]+|"
    r"arxiv\.org/abs/[\d.]+|x\.com/\w+/status/\d+|youtu\.be/\w+|youtube\.com/watch\?v=)|"
    r"(?:[\w.-]+\.)?(?:openai\.com|googleblog\.com|google|anthropic\.com|deepseek\.com|"
    r"aliyun\.com|microsoft\.com|modelscope\.cn|openrouter\.ai|kimi\.com|qwen\.ai|"
    r"tencent\.com|nvidia\.com|meta\.com|qq\.com|gov\.cn)/[^?]+)",
    re.IGNORECASE,
)


class Page(HTMLParser):
    def __init__(self, base, canonical, clean):
        super().__init__(convert_charrefs=True)
        self.base, self.canonical, self.clean = base, canonical, clean
        self.dates, self.links, self.title = [], [], []
        self.publication_fields = []
        self.in_title = False
        self.banned = None
        self.visible = []
        self.bylines = []
        self.ld = False
        self.scripts = []

    def handle_starttag(self, tag, attrs):
        x = dict(attrs)
        if (
            tag in ("script", "style", "noscript", "svg", "template")
            and not self.banned
        ):
            self.banned = tag
        if tag == "title":
            self.in_title = True
        if tag == "script":
            self.ld = (x.get("type") or "").lower() == "application/ld+json"
        if tag == "meta":
            key = (
                x.get("property") or x.get("name") or x.get("itemprop") or ""
            ).lower()
            if (
                key in ("article:author", "author", "byl")
                and x.get("content")
                and "://" not in x["content"]
            ):
                self.bylines.append(self.clean(x["content"], 30))
            if key in (
                "article:published_time",
                "datepublished",
                "publishdate",
                "parsely-pub-date",
                "og:article:published_time",
            ):
                self.dates.append(x.get("content") or "")
                if x.get("content"):
                    self.publication_fields.append(
                        "datePublished" if key == "datepublished" else key
                    )
        host = urlsplit(self.base).hostname
        if not self.dates and host == "www.v2ex.com" and tag == "span":
            ts = x.get("title") or ""
            if re.fullmatch(r"\d{4}-\d{2}-\d{2} \d\d:\d\d:\d\d [+-]\d\d:\d\d", ts):
                self.dates.append(ts[:10] + "T" + ts[11:19] + ts[-6:])
        if (
            tag == "time"
            and host == "www.xiaoyuzhoufm.com"
            and not self.dates
            and x.get("datetime")
        ):
            self.dates.append(x["datetime"])
        if tag == "time" and (
            (x.get("itemprop") or "").lower() == "datepublished"
            or (
                "data-relative" in x and urlsplit(self.base).hostname == "www.ifanr.com"
            )
        ):
            self.dates.append(x.get("datetime") or "")
        if tag == "a" and x.get("href") and len(self.links) < 6:
            link = self.canonical(urljoin(self.base, x["href"]))
            if (
                ORIGINAL.match(link)
                and link not in self.links
                and len(link) < 245
                and urlsplit(link).hostname != urlsplit(self.base).hostname
            ):
                self.links.append(link)

    def handle_endtag(self, tag):
        if self.banned == tag:
            self.banned = None
        if tag == "title":
            self.in_title = False
        if tag == "script":
            self.ld = False

    def handle_data(self, s):
        if self.in_title:
            self.title.append(s[:200])
        if not self.banned and len(self.visible) < 1250 and s.strip():
            self.visible.append(s.strip()[:420])
        if self.ld and len(s) < 300000:
            self.scripts.append(s)

    def fields(self):
        for block in self.scripts[:10]:
            try:
                x = json.loads(block)
                nodes = (
                    x
                    if isinstance(x, list)
                    else [x] + (x.get("@graph") or [])
                    if isinstance(x, dict)
                    else []
                )
                for obj in nodes[:40]:
                    if (
                        isinstance(obj, dict)
                        and str(obj.get("@type", "")).endswith(("Article", "Posting"))
                        and isinstance(obj.get("datePublished"), str)
                    ):
                        if isinstance(obj.get("url"), str):
                            candidate = self.canonical(urljoin(self.base, obj["url"]))
                            if candidate.split("#")[0].rstrip("/") != self.base.split(
                                "#"
                            )[0].rstrip("/"):
                                continue
                        self.dates.append(obj["datePublished"])
                        self.publication_fields.append("datePublished")
                        a = obj.get("author")
                        if isinstance(a, list):
                            a = next(iter(a), {})
                        if isinstance(a, dict) and a.get("name"):
                            self.bylines.append(self.clean(a["name"], 30))
            except (ValueError, TypeError, RecursionError):
                continue
        value = self.clean(" ".join(self.visible), 9300)
        hints = []
        if self.bylines:
            hints.append("署名 " + self.bylines[0])
        if urlsplit(self.base).hostname in (
            "www.ithome.com",
            "www.qbitai.com",
            "www.tmtpost.com",
            "www.infoq.cn",
            "www.woshipm.com",
            "www.v2ex.com",
        ):
            m = re.search(
                r"\b20\d\d[-./年]\s?\d{1,2}[-./月]\s?\d{1,2}日?\s+\d{1,2}:\d\d(?::\d\d)?",
                value[:1250],
            )
            if m:
                hints.append("核页面时区与用途 " + m.group(0))
        for label, pattern in [
            (
                "核供稿归属",
                r"本文由|厂商供稿|转自|转载自|来自微信公众号|授权发布|sponsored by|press release",
            ),
            (
                "核作者及方法",
                r"第一时间(?:上手|体验|测试|试用)|(?:亲自|记者|我们|笔者)(?:上手|体验|测试|试用|对比|实测)|我试了|我用|我们做了|我做了|我们测试|我自己|我们采访|在采访中|独家获悉|实测发现|第一手|we (?:built|found|tested|interviewed|measured)|i (?:made|built|tested|tried|measured)",
            ),
        ]:
            m = re.search(pattern, value, re.IGNORECASE)
            if m:
                hints.append(
                    label + " " + self.clean(value[m.start() : m.start() + 35], 35)
                )
        return {
            "title": self.clean(" ".join(self.title), 105),
            "clues": hints,
            "publication_fields": list(dict.fromkeys(self.publication_fields)),
            "published": list(
                dict.fromkeys(self.clean(x, 54) for x in self.dates if x)
            )[:3],
            "links": self.links[:4],
        }


def article_url(item):
    # The only generated cross-host lookup is a fixed public episode route. No media URLs.
    if item.get("format") == "episodes":
        url = item.get("extra", "")
        if re.fullmatch(r"https://www\.xiaoyuzhoufm\.com/episode/[0-9a-f]{24}", url):
            return url
        return ""
    return item["url"]


def eligible(item):
    if item.get("format") == "episodes":
        return item["source"] in (
            "pod-en",
            "pod-cn",
            "pod-talks",
            "pod-subject-cn",
            "pod-subject-en",
        ) and bool(article_url(item))
    pair = PAGES.get(item["source"])
    if not pair:
        return False
    p = urlsplit(item["url"])
    valid_query = (
        not p.query
        if item["source"] != "hn-show"
        else bool(re.fullmatch(r"id=\d+", p.query))
    )
    return (
        not any(part in (".", "..") for part in p.path.split("/"))
        and p.scheme == "https"
        and p.netloc == pair[0]
        and valid_query
        and not p.fragment
        and re.fullmatch(pair[1], p.path) is not None
    )


def scan(queue, limit, fetch, canonical, clean, parse_time, start, end):
    """Return hints only. This is not an assessment of content, originality or date."""
    chosen = []
    used = {}

    def rank(row):
        score = bool(row.get("focus")) * 8
        if row.get("focus") in ("一线实践", "工程与访谈", "可用范围", "实测线索"):
            score += 5
        if row["format"] == "episodes" and article_url(row):
            return score + 12
        if row["format"] in ("models", "episodes"):
            score -= 16
        return score

    for item in sorted(queue, key=rank, reverse=True):
        if len(chosen) >= limit:
            break
        host = urlsplit(article_url(item)).hostname
        if not eligible(item) or used.get(host, 0) >= 3:
            continue
        used[host] = used.get(host, 0) + 1
        chosen.append(item)
    deadline = time.monotonic() + 22

    def inspect(item):
        try:
            endpoint = article_url(item)
            data = fetch(endpoint, min(deadline, time.monotonic() + 10))
            doc = Page(endpoint, canonical, clean)
            doc.feed(data.decode("utf-8", "replace"))
            doc.close()
            result = doc.fields()
            if not result["title"] or re.search(
                r"just a moment|captcha|access denied|安全验证|访问受限|验证码|登录后访问|403 forbidden|not found",
                result["title"],
                re.IGNORECASE,
            ):
                return {"status": "unreadable"}
            if item["source"] == "zhidx":
                expected = re.sub(r"\W+", "", item["title"]).casefold()
                observed = re.sub(r"\W+", "", result["title"]).casefold()
                if not expected or not observed.startswith(expected):
                    return {
                        "status": "identity-mismatch",
                        "error": "专栏标题与详情页不一致",
                    }
            if item["format"] == "episodes":

                def plain(value):
                    return re.sub(r"\W+", "", value).casefold()

                show, _, episode = item["title"].partition(" · ")
                observed = plain(result["title"])
                if (
                    not show
                    or not episode
                    or plain(episode)[:18] not in observed
                    or plain(show)[:12] not in observed
                ):
                    return {
                        "status": "identity-mismatch",
                        "error": "节目名或单集标题未匹配，勿引用",
                    }
                result["clues"].append("节目与标题初步匹配，检查原访谈和二次解读的日期")
            actual = {t for t in (parse_time(x) for x in result["published"]) if t}
            feed_time = parse_time(item["time"])
            result["status"] = "metadata"
            if result["publication_fields"]:
                result["clues"].append(
                    "原页发布字段 " + "/".join(result["publication_fields"])
                )
            if not actual:
                result["flag"] = "没有精确发稿时刻"
            elif any(not start <= t < end for t in actual):
                result["flag"] = "页面日期在窗外，不能按索引时间收"
            elif not feed_time and len(actual) == 1:
                result["flag"] = "原文发布字段，仅核该篇发表，须回读正文"
            elif len(actual) > 1 or any(
                abs((feed_time - t).total_seconds()) > 300 for t in actual
            ):
                result["flag"] = "页面与索引时刻有差异，需回读"
            else:
                result["flag"] = "页面与索引时刻相近，仍需读正文"
            return result
        except Exception as exc:
            return {
                "status": "failed",
                "error": "HTTP " + str(exc.code)
                if hasattr(exc, "code")
                else type(exc).__name__,
            }

    with ThreadPoolExecutor(max_workers=4) as pool:
        for item, metadata in zip(chosen, pool.map(inspect, chosen)):
            item["page"] = metadata
    return {
        "probe_pages": len(chosen),
        "page_metadata": sum(i["page"]["status"] == "metadata" for i in chosen),
    }
