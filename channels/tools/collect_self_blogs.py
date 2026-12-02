"""경쟁사 자체 블로그 글 메타데이터 수집기 (일회성 조사용).

- 대상: 각 사이트 sitemap에 공개된 글 URL. robots.txt가 허용하는 경로만 읽는다.
- 요청 간격 1.5초, 실패는 기록만 하고 건너뛴다. 이어 받기(resume) 지원.
- 본문 전체는 저장하지 않는다. 제목·날짜·분류·소제목·회사가 쓴 요약(meta description)·
  분량·이미지 수·CTA 링크 같은 '나중에 분석하기 좋은' 필드만 남긴다.

사용: python3 channels/tools/collect_self_blogs.py  →  channels/blogs/self-blog-posts.jsonl
      python3 channels/tools/collect_self_blogs.py --bodies  →  channels/raw/self-blog-bodies.jsonl
      (본문 전체는 경쟁사 저작물 원문이라 커밋하지 않는 raw/에 둔다)
"""

from __future__ import annotations

import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "blogs" / "self-blog-posts.jsonl"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36"
DELAY = 1.5
KST = timezone(timedelta(hours=9))

SOURCES = [
    # (경쟁사, 블로그 이름, sitemap, 글 URL 판별 정규식)
    ("단골톡", "단골톡 블로그", "https://dangoltalk.co.kr/wp-sitemap-posts-post-1.xml", r"^https://dangoltalk\.co\.kr/blog/.+"),
    ("토스포스 쿠폰", "토스플레이스 사장님 스토리", "https://tossplace.com/story/sitemap.xml", r"^https://tossplace\.com/story/[^/?#]+$"),
    ("페이히어", "페이히어 블로그", "https://payhere.in/sitemap.xml", r"^https://payhere\.in/blog/[^/?#]+/?$"),
    ("페이히어", "페이히어 팀 블로그(티스토리)", "https://blog.payhere.in/sitemap.xml", r"^https://blog\.payhere\.in/entry/.+"),
]

CTA_HINTS = re.compile(
    r"(contact|consult|counsel|apply|signup|sign-up|join|start|download|form|inquiry|pf\.kakao|kakao|demo|event|go/|links|구매|상담|신청|문의)",
    re.I,
)


def fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


def meta(h: str, key: str) -> str | None:
    for pat in (
        rf'<meta[^>]+(?:property|name)="{re.escape(key)}"[^>]+content="([^"]*)"',
        rf'<meta[^>]+content="([^"]*)"[^>]+(?:property|name)="{re.escape(key)}"',
    ):
        m = re.search(pat, h)
        if m:
            return html.unescape(m.group(1)).strip()
    return None


def strip_tags(s: str) -> str:
    s = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def body_region(h: str) -> str:
    # 글 본문으로 볼 영역: <article> > 티스토리 본문 > <main> > 전체
    for pat in (
        r"<article[^>]*>(.*?)</article>",
        r'<div[^>]+class="[^"]*(?:tt_article_useless_p_margin|entry-content|contents_style)[^"]*"[^>]*>(.*)',
        r"<main[^>]*>(.*?)</main>",
    ):
        m = re.search(pat, h, re.S | re.I)
        if m and len(strip_tags(m.group(1))) > 200:
            return m.group(1)
    return h


def next_post(h: str) -> dict:
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', h, re.S)
    if not m:
        return {}
    try:
        return json.loads(m.group(1)).get("props", {}).get("pageProps", {}).get("post") or {}
    except json.JSONDecodeError:
        return {}


def jsonld_dates(h: str) -> tuple[str | None, str | None]:
    pub = re.search(r'"datePublished"\s*:\s*"([^"]+)"', h)
    mod = re.search(r'"dateModified"\s*:\s*"([^"]+)"', h)
    return (pub.group(1) if pub else None, mod.group(1) if mod else None)


def parse(url: str, h: str, competitor: str, blog: str) -> dict:
    post = next_post(h)
    tm = re.search(r"<title>(.*?)</title>", h, re.S)
    title = post.get("title") or meta(h, "og:title") or (strip_tags(tm.group(1)) if tm else "")
    title = re.sub(r"\s*[-|]\s*(사장님 스토리|페이히어.*|단골톡.*)$", "", title or "").strip()
    pub, mod = jsonld_dates(h)
    published = post.get("publishedTime") or meta(h, "article:published_time") or pub
    modified = post.get("updatedTime") or meta(h, "article:modified_time") or mod
    cats = [c.get("name") for c in post.get("categories") or [] if c.get("name") and not c["name"].startswith("_")]
    if not cats:
        sec = meta(h, "article:section")
        cats = [sec] if sec else re.findall(r'rel="category tag">([^<]+)<', h)[:3]
    tags = [t.get("content") for t in (post.get("seoConfig") or {}).get("tags") or [] if t.get("content")]
    if not tags:
        tags = re.findall(r'rel="tag">([^<]+)<', h)[:15]
    region = body_region(h)
    text = strip_tags(region)
    heads = [strip_tags(x) for x in re.findall(r"<h[23][^>]*>(.*?)</h[23]>", region, re.S | re.I)]
    heads = [x for x in heads if 1 < len(x) < 120 and x not in ("티스토리툴바", "추천글")][:20]
    links = re.findall(r'<a[^>]+href="([^"#]+)"[^>]*>(.*?)</a>', region, re.S | re.I)
    host = urllib.parse.urlparse(url).netloc
    cta = []
    for href, label in links:
        href = html.unescape(href)
        lab = strip_tags(label)[:40]
        full = urllib.parse.urljoin(url, href)
        same_blog = full.split("?")[0].rstrip("/").startswith(url.rsplit("/", 2)[0]) and "/blog/" in full
        if CTA_HINTS.search(full + " " + lab) and not same_blog:
            cta.append({"label": lab, "href": full})
    bottom = post.get("bottomButtonConfig") or {}
    if bottom.get("title"):
        cta.append({"label": re.sub(r"\s+", " ", bottom["title"]), "href": bottom.get("url") or bottom.get("link")})
    seen, cta_u = set(), []
    for c in cta:
        if c["href"] not in seen:
            seen.add(c["href"])
            cta_u.append(c)
    brand_words = {"단골톡": ["단골톡"], "토스포스 쿠폰": ["토스", "토스포스", "토스 포스"], "페이히어": ["페이히어"]}[competitor]
    return {
        "competitor": competitor,
        "blog": blog,
        "url": url,
        "title": title,
        "published": published,
        "modified": modified,
        "categories": cats,
        "tags": tags,
        "summary_by_company": meta(h, "description") or meta(h, "og:description"),
        "headings": heads,
        "body_chars": len(text),
        "images": len(re.findall(r"<img\b", region, re.I)),
        "brand_mentions": sum(text.count(w) for w in brand_words) if competitor != "토스포스 쿠폰" else text.count("토스"),
        "coupon_mentions": text.count("쿠폰"),
        "cta_links": cta_u[:10],
        "has_faq": bool(re.search(r"자주 묻는|FAQ|Q\.", text)),
        "observed_at": datetime.now(KST).isoformat(timespec="seconds"),
        "evidence": "full_page_fetched",
    }


def sitemap_urls(sm: str, pat: str) -> list[str]:
    xml = fetch(sm)
    urls = [html.unescape(u).strip() for u in re.findall(r"<loc>([^<]+)</loc>", xml)]
    rx = re.compile(pat)
    out = []
    for u in urls:
        if rx.match(u) and u not in out:
            out.append(u)
    return out


def body_text(region: str) -> str:
    """문단·소제목·목록 줄바꿈을 살린 본문 텍스트."""
    s = re.sub(r"<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", region, flags=re.S | re.I)
    s = re.sub(r"<br\s*/?>|</(p|h[1-6]|li|div|blockquote|tr|figcaption)>", "\n", s, flags=re.I)
    s = re.sub(r"<h([1-6])[^>]*>", lambda m: "\n" + "#" * int(m.group(1)) + " ", s, flags=re.I)
    s = re.sub(r"<li[^>]*>", "- ", s, flags=re.I)
    s = html.unescape(re.sub(r"<[^>]+>", "", s))
    lines = [re.sub(r"[ \t\u00a0\u200b]+", " ", l).strip() for l in s.split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def collect_bodies() -> None:
    """self-blog-posts.jsonl의 글마다 본문 전체를 raw/self-blog-bodies.jsonl에 저장(이어 받기 지원)."""
    out = ROOT / "raw" / "self-blog-bodies.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    done = {json.loads(l)["url"] for l in out.read_text(encoding="utf-8").split("\n") if l.strip()} if out.exists() else set()
    posts = [json.loads(l) for l in OUT.read_text(encoding="utf-8").split("\n") if l.strip()]
    with out.open("a", encoding="utf-8") as f:
        for i, p in enumerate(posts, 1):
            if p["url"] in done:
                continue
            try:
                h = fetch(p["url"])
                post = next_post(h)
                # 토스(Next.js)는 본문 HTML이 __NEXT_DATA__ 안에 있을 수 있다
                content = post.get("content")
                region = content if isinstance(content, str) and len(content) > 200 else body_region(h)
                rec = {"url": p["url"], "competitor": p["competitor"], "blog": p["blog"], "title": p["title"],
                       "published": p.get("published"), "body_text": body_text(region),
                       # 토스 사장님 스토리는 화면에 '좋아요' 수가 있다(다른 블로그는 없음)
                       "likes": post.get("likeCount"),
                       "observed_at": datetime.now(KST).isoformat(timespec="seconds")}
            except Exception as e:  # noqa: BLE001
                rec = {"url": p["url"], "error": repr(e)[:200]}
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            f.flush()
            if i % 50 == 0:
                print(f"  bodies {i}/{len(posts)}", flush=True)
            time.sleep(DELAY)
    print("bodies done", flush=True)


def main() -> None:
    if "--bodies" in sys.argv:
        return collect_bodies()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    done = set()
    if OUT.exists():
        for line in OUT.read_text(encoding="utf-8").split("\n"):
            if line.strip():
                done.add(json.loads(line)["url"])
    with OUT.open("a", encoding="utf-8") as f:
        for competitor, blog, sm, pat in SOURCES:
            urls = sitemap_urls(sm, pat)
            print(f"[{blog}] sitemap {len(urls)}건", flush=True)
            time.sleep(DELAY)
            for i, u in enumerate(urls, 1):
                if u in done:
                    continue
                try:
                    rec = parse(u, fetch(u), competitor, blog)
                except Exception as e:  # noqa: BLE001 - 조사용: 실패는 기록하고 다음 글로
                    rec = {"competitor": competitor, "blog": blog, "url": u, "error": repr(e)[:200],
                           "observed_at": datetime.now(KST).isoformat(timespec="seconds")}
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                f.flush()
                if i % 25 == 0:
                    print(f"  {blog} {i}/{len(urls)}", flush=True)
                time.sleep(DELAY)
    print("done", flush=True)


if __name__ == "__main__":
    sys.exit(main())
