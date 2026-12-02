"""경쟁사 네이버 블로그 글의 본문 전체와 댓글 전체 수집기 (일회성 조사용).

- 입력: channels/blogs/naver-blog-posts.json (글 목록, build_records.py 결과)
       channels/raw/naver-blog-stats.json (블로그 닉네임 → 운영자 답글 판별용)
- 출력: channels/raw/naver-posts-full.jsonl  (글마다 한 줄, 이어 받기 지원)
- 요청: 모바일 글 페이지 1회 + 댓글이 있는 글만 댓글 목록 API(100개씩). 글 사이 2~3초 쉰다.
- 댓글 작성자 닉네임·ID·프로필은 저장하지 않는다. 운영자 여부·사업자 추정 플래그만 남긴다.
- 원문(본문·댓글)이 들어 있어 raw/ 는 .gitignore 대상이다.

사용: python3 channels/tools/collect_naver_posts.py
"""

from __future__ import annotations

import html
import json
import random
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POSTS = ROOT / "blogs" / "naver-blog-posts.json"
STATS = ROOT / "raw" / "naver-blog-stats.json"
OUT = ROOT / "raw" / "naver-posts-full.jsonl"
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
      "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")
KST = timezone(timedelta(hours=9))
BUSINESS_NICK = re.compile(r"(서비스|대행|마케팅|컨설팅|세무|법률|렌탈|카드|POS|포스|광고|체험단)")
BLOCK_TAGS = {"p", "div", "li", "h1", "h2", "h3", "h4", "tr", "blockquote", "br"}
BODY_STARTS = ('class="se-main-container"', 'id="viewTypeSelector"', 'class="post_ct', 'id="postViewArea"')


def get(url: str, referer: str | None = None) -> str:
    headers = {"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9"}
    if referer:
        headers["Referer"] = referer
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
        return r.read().decode("utf-8", "replace")


class BodyParser(HTMLParser):
    """본문 영역(첫 번째 div)의 텍스트·이미지·링크·소제목을 뽑는다."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.done = False
        self.parts: list[str] = []
        self.images = 0
        self.videos = 0
        self.links: list[str] = []
        self.heads: list[str] = []
        self._head_depth: int | None = None
        self._head_buf: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if self.done:
            return
        a = dict(attrs)
        cls = a.get("class") or ""
        if tag == "div":
            self.depth += 1
            if self._head_depth is None and ("se-section-sectionTitle" in cls or "se-quotation-line" in cls):
                self._head_depth = self.depth
                self._head_buf = []
        if tag in ("script", "style"):
            self._skip += 1
        if tag == "img":
            self.images += 1
        if tag in ("iframe", "video") or "se-video" in cls:
            self.videos += 1
        href = a.get("href") or ""
        if tag == "a" and href.startswith("http"):
            self.links.append(href)
        if tag in BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if self.done:
            return
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        if tag in BLOCK_TAGS:
            self.parts.append("\n")
        if tag == "div":
            if self._head_depth == self.depth:
                h = re.sub(r"\s+", " ", "".join(self._head_buf)).strip()
                if h and len(h) < 120:
                    self.heads.append(h)
                self._head_depth = None
            self.depth -= 1
            if self.depth <= 0:
                self.done = True

    def handle_data(self, data):
        if self.done or self._skip:
            return
        self.parts.append(data)
        if self._head_depth is not None:
            self._head_buf.append(data)

    def text(self) -> str:
        t = "".join(self.parts).replace("\u200b", "")
        lines = [re.sub(r"[ \t\u00a0]+", " ", l).strip() for l in t.split("\n")]
        return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def parse_post(page: str) -> dict:
    start = -1
    for marker in BODY_STARTS:
        i = page.find(marker)
        if i >= 0:
            start = page.rfind("<", 0, i)
            break
    body = {"body_text": None, "chars": 0, "images": 0, "videos": 0, "links": [], "headings": []}
    if start >= 0:
        p = BodyParser()
        p.feed(page[start:])
        text = p.text()
        body = {"body_text": text, "chars": len(text), "images": p.images, "videos": p.videos,
                "links": list(dict.fromkeys(p.links))[:40], "headings": p.heads[:30]}
    tags: list[str] = []
    ti = page.find("tagNames")
    if ti >= 0:
        seg = re.sub(r"\\+u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), page[ti:ti + 3000])
        m = re.search(r'tagNames\\*"\s*:\s*\\*"([^"\\]*)', seg)
        if m and m.group(1):
            tags = ["#" + s.strip() for s in m.group(1).split(",") if s.strip()]
    blog_no = re.search(r"blogNo[\"']?\s*[=:]\s*['\"]?(\d+)", page)
    directory = re.search(r'directoryName="([^"]*)"', page)
    return {**body, "tags": tags, "blogNo": blog_no.group(1) if blog_no else None,
            "directory": urllib.parse.unquote(directory.group(1)) if directory else None}


def fetch_comments(blog: str, log_no: str, blog_no: str, owner: str) -> tuple[list[dict], dict | None]:
    ref = f"https://m.blog.naver.com/PostView.naver?blogId={blog}&logNo={log_no}"
    out: list[dict] = []
    count = None
    for page in range(1, 31):
        u = ("https://apis.naver.com/commentBox/cbox/web_naver_list_jsonp.json?ticket=blog&templateId=default"
             f"&pool=blogid&lang=ko&country=&objectId={blog_no}_201_{log_no}&pageSize=100&indexSize=10"
             f"&page={page}&sort=NEW&includeAllStatus=true&_callback=cb")
        s = get(u, referer=ref)
        j = json.loads(s[s.index("(") + 1:s.rindex(")")])
        if not j.get("success"):
            raise RuntimeError(f"comment api {j.get('code')} {j.get('message')}")
        count = j["result"].get("count")
        items = j["result"].get("commentList") or []
        for c in items:
            nick = c.get("userName") or ""
            out.append({
                "no": c.get("commentNo"),
                "parent": c.get("parentCommentNo") if c.get("parentCommentNo") != c.get("commentNo") else None,
                "level": c.get("replyLevel"),
                "text": html.unescape(re.sub(r"<br\s*/?>", "\n", c.get("contents") or "")),
                "date": c.get("regTime"),
                "secret": bool(c.get("secret")),
                "deleted": bool(c.get("deleted")) or c.get("status") not in (0, None),
                "sympathy": c.get("sympathyCount"),
                "by_owner": bool(owner) and nick == owner,
                "has_image": (c.get("imageCount") or 0) > 0,
                "sticker": bool(c.get("sticker")),
                "commenter_is_business": bool(BUSINESS_NICK.search(nick)),
            })
        if len(items) < 100:
            break
        time.sleep(1.2)
    return out, count


def main() -> None:
    posts = json.loads(POSTS.read_text(encoding="utf-8"))
    owners = {k: (v or {}).get("nickName") or "" for k, v in json.loads(STATS.read_text(encoding="utf-8"))["blogs"].items()}
    done = set()
    if OUT.exists():
        for line in OUT.read_text(encoding="utf-8").split("\n"):
            if line.strip():
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue  # 중단 때 반쯤 쓰인 줄은 건너뛰고 다시 받는다
                if not r.get("error") and r.get("v") == 2:
                    done.add(f"{r['blog_id']}/{r['logNo']}")
    todo = [p for p in posts if f"{p['blog_id']}/{p['url'].rsplit('/', 1)[1]}" not in done]
    print(f"done {len(done)} / todo {len(todo)}", flush=True)
    with OUT.open("a", encoding="utf-8") as f:
        for i, p in enumerate(todo, 1):
            blog, log_no = p["blog_id"], p["url"].rsplit("/", 1)[1]
            try:
                page = get(f"https://m.blog.naver.com/PostView.naver?blogId={blog}&logNo={log_no}")
                rec = {"blog_id": blog, "logNo": log_no, **parse_post(page), "comments": None, "comment_count": None}
                if (p.get("comments") or 0) > 0 and rec["blogNo"]:
                    time.sleep(1.0)
                    rec["comments"], rec["comment_count"] = fetch_comments(blog, log_no, rec["blogNo"], owners.get(blog, ""))
                rec["v"] = 2
                rec["observed_at"] = datetime.now(KST).isoformat(timespec="seconds")
            except Exception as e:  # noqa: BLE001 - 조사용: 실패는 기록하고 다음 글로
                rec = {"blog_id": blog, "logNo": log_no, "error": repr(e)[:300]}
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            f.flush()
            if i % 50 == 0:
                print(f"  {i}/{len(todo)}", flush=True)
            time.sleep(2 + random.random())
    print("done", flush=True)


if __name__ == "__main__":
    sys.exit(main())
