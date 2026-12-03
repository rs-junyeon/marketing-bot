"""경쟁사 채널 조사 원자료 → 정리본(CSV·JSON) 생성기.

원자료(raw)는 개인 식별자(댓글 작성자 닉네임·핸들·링크)가 섞여 있어 저장소 밖
scratch 폴더에 둔다. 이 스크립트는 식별자를 빼고 분석용 필드만 남겨
channels/ 아래에 정리본을 만든다.

사용: python3 channels/tools/build_records.py <raw_dir>
  raw_dir: nb_<blogId>.json(글 목록), naver-posts-full.jsonl(본문·댓글 전체), naver-blog-stats.json,
           ig_profiles.json, ig_posts.json, (있으면) ig-manual-*.json·ig-ocr.json 이 있는 폴더(보통 channels/raw)
  self-blog-posts.jsonl 은 collect_self_blogs.py 결과(channels/blogs/)를 그대로 읽는다.
"""

from __future__ import annotations

import csv
import html
import json
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KST = timezone(timedelta(hours=9))

# 네이버 블로그: (경쟁사, 블로그 ID, 계정 성격)
NAVER_BLOGS = [
    ("토스포스 쿠폰", "toss_place", "브랜드 공식(토스플레이스)"),
    ("페이히어", "payhere", "브랜드 공식"),
    ("도도포인트", "runningdodo", "브랜드 공식(도도 솔루션)"),
    ("도도포인트", "placen_offical", "운영사(플레이스엔) 공식"),
    ("단골플러스", "nicedgteam", "브랜드 공식(단골플러스·나이스오더)"),
    ("단골플러스", "okpos_official", "운영사(오케이포스) 공식 - 홈페이지 링크 없음, 참고용"),
    ("단골톡", "omoplay", "운영사(헤드리스·오모플레이) 공식 - 홈페이지 링크 없음, 참고용"),
]

INSTAGRAM = [
    ("단골톡", "dangoltalk", "브랜드 공식"),
    ("토스포스 쿠폰", "toss.place", "브랜드 공식(토스플레이스)"),
    ("페이히어", "payhere.in", "브랜드 공식"),
    ("도도포인트", "dodopoint_official", "브랜드 공식"),
    ("도도포인트", "placen_official", "운영사(플레이스엔) 공식"),
]

SELF_BLOG_HOME = {
    "단골톡 블로그": "https://dangoltalk.co.kr/blog",
    "토스플레이스 사장님 스토리": "https://tossplace.com/story",
    "페이히어 블로그": "https://payhere.in/blog/",
    "페이히어 팀 블로그(티스토리)": "https://blog.payhere.in/",
}

# 쿠핀 PLUS 핵심 주제(쿠폰·단골 관리). 주제별로 나눠 두면 어떤 소재를 다루는지 셀 수 있다.
PLUS_TOPICS = {
    "쿠폰": r"쿠폰",
    "단골·재방문": r"단골|재방문|다시 오|재구매",
    "적립·스탬프": r"적립|스탬프|포인트 ?(적립|사용|제도|서비스|카드)|멤버십",
    "고객관리·CRM": r"고객 ?관리|고객 ?데이터|CRM|고객 ?DB|회원 ?관리",
    "알림톡·카카오채널": r"알림톡|친구톡|카카오 ?(톡 ?)?채널|플러스친구|문자 ?발송|메시지 ?발송",
    "리뷰·이벤트": r"리뷰 ?이벤트|영수증 ?리뷰|생일 ?(쿠폰|혜택)|QR ?이벤트",
    # 경쟁 제품명 자체(도도포인트·단골플러스 등)도 쿠핀 PLUS와 같은 시장 이야기다
    "경쟁 적립·CRM 제품": r"도도 ?포인트|단골플러스|단골톡|오모플레이|매장 ?포인트|고객 ?관리 ?프리미엄",
}
PLUS_RX = re.compile("|".join(f"(?:{p})" for p in PLUS_TOPICS.values()))


def plus_relevance(title: str, text: str) -> tuple[str, list[str]]:
    """쿠핀 PLUS 관련도.

    - 핵심: 제목에 핵심 주제(쿠폰·단골·적립·고객관리·알림톡·경쟁 제품명)가 있다.
    - 관련: 제목엔 없지만 본문에서 한 주제가 2번 이상, 핵심 단어가 모두 4번 이상 나온다.
    - 무관: 그 밖(포스·세금·창업 등 같은 사장님 고객을 대상으로 한 일반 글).
    """
    t, b = title or "", text or ""
    topics = [k for k, p in PLUS_TOPICS.items() if re.search(p, t) or len(re.findall(p, b)) >= 2]
    if PLUS_RX.search(t):
        return "핵심", topics
    if topics and len(PLUS_RX.findall(b)) >= 4:
        return "관련", topics
    return "무관", []


URL_RX = re.compile(r"https?://\S+|www\.\S+|blog\.naver\.com/\S+")
MENTION_RX = re.compile(r"@[\w.]+")
PHONE_RX = re.compile(r"0\d{1,2}[\s.-]?\d{3,4}[\s.-]?\d{4}")
EMAIL_RX = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")


# 로그인한 인스타 화면은 '2일좋아요 13개답글 달기'처럼 시간·좋아요·답글 버튼이 한 줄로 붙어 댓글 끝에 딸려 온다
IG_UI_TAIL_RX = re.compile(r"\s*(\d+(초|분|시간|일|주)|\d+월 \d+일)?\s*(좋아요 [\d,]+개)?\s*답글 달기\s*$")


def clean_comment(text: str) -> str:
    """댓글에서 다른 사람 블로그·계정 링크, 멘션, 전화번호, 이메일을 지운다."""
    t = IG_UI_TAIL_RX.sub("", text or "")
    t = URL_RX.sub("[링크]", t)
    t = EMAIL_RX.sub("[이메일]", t)
    t = PHONE_RX.sub("[전화번호]", t)
    t = MENTION_RX.sub("@[계정]", t)
    return re.sub(r"\s+", " ", t).strip()[:120]


def comment_theme(c: dict) -> str:
    if c.get("by_owner"):
        return "운영자 답글"
    if c.get("secret"):
        return "비밀 댓글"
    if c.get("deleted"):
        return "삭제됨"
    t = c.get("text") or ""
    if re.search(r"참여|완료|응모|신청했|공유했|스크랩|당첨", t):
        return "이벤트 참여"
    if c.get("commenter_is_business") or re.search(r"서로이웃|이웃추가|놀러|방문해|소통해|홍보|대행|문의주", t):
        return "홍보·영업성"
    if re.search(r"\?|궁금|문의|어떻게|되나요|가능한가|있나요|얼마", t):
        return "질문·문의"
    if re.search(r"감사|좋은 ?글|유익|잘 ?보|응원|대박|축하|번창|최고|좋네|좋아요|멋져", t):
        return "칭찬·응원"
    return "기타"


def kst(ms_or_iso) -> str | None:
    if ms_or_iso in (None, ""):
        return None
    if isinstance(ms_or_iso, (int, float)) or str(ms_or_iso).isdigit():
        return datetime.fromtimestamp(int(ms_or_iso) / 1000, KST).isoformat(timespec="minutes")
    try:
        return datetime.fromisoformat(str(ms_or_iso).replace("Z", "+00:00")).astimezone(KST).isoformat(timespec="minutes")
    except ValueError:
        return str(ms_or_iso)


def to_int(v) -> int | None:
    if v in (None, "", "None"):
        return None
    try:
        return int(str(v).replace(",", ""))
    except ValueError:
        return None


def write_csv(path: Path, rows: list[dict], cols: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:  # 엑셀 한글 깨짐 방지 BOM
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: ("; ".join(map(str, v)) if isinstance(v, list) else v) for k, v in r.items()})


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


# ---------- 자체 블로그 ----------
def build_self_blogs(raw: Path) -> list[dict]:
    bodies_path = raw / "self-blog-bodies.jsonl"
    bodies = {}
    if bodies_path.exists():
        for line in bodies_path.read_text(encoding="utf-8").split("\n"):
            if line.strip():
                b = json.loads(line)
                bodies[b["url"]] = b.get("body_text") or ""
    rows = [json.loads(l) for l in (ROOT / "blogs" / "self-blog-posts.jsonl").read_text(encoding="utf-8").split("\n") if l.strip()]
    # 사이트 공통 메뉴 링크(글의 절반 이상에 나오는 링크)는 CTA에서 뺀다
    by_blog: dict[str, Counter] = {}
    for r in rows:
        by_blog.setdefault(r["blog"], Counter()).update({c["href"] for c in r.get("cta_links") or [] if c.get("href")})
    counts = Counter(r["blog"] for r in rows)
    out = []
    for r in rows:
        common = {h for h, n in by_blog[r["blog"]].items() if n > counts[r["blog"]] * 0.5}
        cta = [c for c in r.get("cta_links") or [] if c.get("href") not in common or not c.get("href")]
        rel, topics = plus_relevance(r.get("title") or "", bodies.get(r["url"]) or r.get("summary_by_company") or "")
        out.append({
            "plus_relevance": rel, "plus_topics": topics,
            **{k: r.get(k) for k in ("competitor", "blog", "url", "title", "categories", "tags", "summary_by_company",
                                     "headings", "body_chars", "images", "brand_mentions", "coupon_mentions", "has_faq",
                                     "observed_at", "evidence")},
            "published": kst(r.get("published")),
            "cta": [f"{c['label']} → {c['href']}" for c in cta][:6],
            "engagement": "자체 블로그라 공감·댓글 수가 화면에 없음",
        })
    out.sort(key=lambda r: (r["competitor"], r["blog"], r["published"] or ""), reverse=False)
    return out


# ---------- 네이버 블로그 ----------
def load_naver_full(raw: Path) -> dict[str, dict]:
    """naver-posts-full.jsonl(본문·댓글 전체) — 같은 글이 여러 번 있으면 마지막 정상 기록을 쓴다."""
    path = raw / "naver-posts-full.jsonl"
    full: dict[str, dict] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").split("\n"):
            if not line.strip():
                continue
            r = json.loads(line)
            if not r.get("error") and r.get("v") == 2:
                full[f"{r['blog_id']}/{r['logNo']}"] = r
    return full


def naver_comment_text(c: dict) -> str:
    return re.sub(r"<br\s*/?>", " ", html.unescape(c.get("text") or ""))


def build_naver(raw: Path) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    full = load_naver_full(raw)
    stats_path = raw / "naver-blog-stats.json"
    stats = json.loads(stats_path.read_text(encoding="utf-8"))["blogs"] if stats_path.exists() else {}
    posts, detail_rows, comment_rows, accounts = [], [], [], []
    for competitor, blog, label in NAVER_BLOGS:
        st = json.loads((raw / f"nb_{blog}.json").read_text(encoding="utf-8"))
        items = list(st["items"].values())
        for it in items:
            url = f"https://blog.naver.com/{blog}/{it['logNo']}"
            title = html.unescape(it.get("title") or "")
            d = full.get(f"{blog}/{it['logNo']}")
            cs = []
            if d:
                for c in d.get("comments") or []:
                    c = dict(c, text=naver_comment_text(c))
                    cs.append(c)
            themes = Counter(comment_theme(c) for c in cs)
            body = (d or {}).get("body_text") or ""
            ext_links = [u for u in (d or {}).get("links") or [] if "blog.naver.com" not in u]
            rel, topics = plus_relevance(title, body or html.unescape(it.get("brief") or ""))
            posts.append({
                "plus_relevance": rel, "plus_topics": topics,
                "competitor": competitor, "blog_id": blog, "account_type": label, "url": url,
                "published": kst(it.get("addDate")), "category": it.get("category"), "title": title,
                "excerpt": html.unescape(it.get("brief") or "")[:300],
                "likes": to_int(it.get("likes")), "comments": to_int(it.get("comments")), "shares": to_int(it.get("shares")),
                "photos": to_int(it.get("photos")), "video_thumbnail": it.get("video") in (True, "True"),
                "body_chars": len(body) if d else None, "images": (d or {}).get("images"), "videos": (d or {}).get("videos"),
                "tags": (d or {}).get("tags") or [], "headings": (d or {}).get("headings") or [],
                "external_links": ext_links[:15],
                "comments_collected": len(cs) if d else None,
                "secret_comments": sum(1 for c in cs if c.get("secret")),
                "owner_replies": sum(1 for c in cs if c.get("by_owner")),
                "comment_themes": dict(themes.most_common()),
                "evidence": "list_feed+full_post" + ("+all_comments" if cs else "") if d else "list_feed",
            })
            for c in cs:
                comment_rows.append({
                    "competitor": competitor, "blog_id": blog, "post_url": url, "post_title": title,
                    "post_published": kst(it.get("addDate")), "comment_date": kst(c.get("date")),
                    "is_reply": (c.get("level") or 1) > 1, "by_owner": c.get("by_owner"), "secret": c.get("secret"),
                    "deleted": c.get("deleted"), "commenter_looks_business": c.get("commenter_is_business"),
                    "sympathy": c.get("sympathy"), "theme": comment_theme(c),
                    "text": clean_comment(c.get("text") or "") if not c.get("secret") else "",
                })
            if cs:
                public = [c for c in cs if c.get("text") and not c.get("by_owner") and not c.get("secret")]
                detail_rows.append({
                    "competitor": competitor, "blog_id": blog, "url": url, "published": kst(it.get("addDate")),
                    "title": title, "category": it.get("category"), "likes": to_int(it.get("likes")),
                    "comments_listed": to_int(it.get("comments")), "comments_collected": len(cs),
                    "comment_themes": dict(themes.most_common()),
                    "comment_examples": [clean_comment(c["text"]) for c in public][:8],
                    "owner_reply_examples": [clean_comment(c["text"]) for c in cs if c.get("by_owner") and c.get("text")][:3],
                    "body_chars": len(body), "tags": (d or {}).get("tags"), "body_opening": re.sub(r"\s+", " ", body)[:300],
                })
        dates = sorted(p["published"] for p in posts if p["blog_id"] == blog and p["published"])
        s = stats.get(blog) or {}
        n_full = sum(1 for p in posts if p["blog_id"] == blog and p["body_chars"] is not None)
        accounts.append({
            "competitor": competitor, "channel": "네이버 블로그", "account": blog, "account_type": label,
            "url": f"https://blog.naver.com/{blog}", "total_posts_shown": len(items), "collected": len(items),
            "first_post": dates[0][:10] if dates else None, "last_post": dates[-1][:10] if dates else None,
            "followers": s.get("subscriberCount"), "total_visitors": s.get("totalVisitorCount"),
            "official_badge": s.get("officialBlog"),
            "coverage": f"전체 글 목록(공감·댓글·공유 수) + 본문 전체 {n_full}/{len(items)} + 댓글 전체",
        })
    return posts, detail_rows, comment_rows, accounts


# ---------- 인스타그램 ----------
UI_LINES = {"좋아요", "답글 달기", "팔로우", "•", "로그인", "가입하기", "수정됨", "오리지널 오디오", "인증됨"}


def parse_ig(v: dict, handle: str) -> dict:
    og = v.get("og") or ""
    m = re.match(r"([\d,.KM]+) likes?, ([\d,.KM]+) comments? - ([\w.]+) - ([^:]+): \"(.*)", og, re.S)
    og_likes, og_comments, author = (m.group(1), m.group(2), m.group(3)) if m else (None, None, None)
    title = v.get("title") or ""
    cap = re.search(r":\s*\"(.*)\"\s*$", title, re.S)
    caption = (cap.group(1) if cap else (m.group(5) if m else "")).strip().rstrip('"')
    lines = [l.strip() for l in (v.get("text") or "").split("\n")]
    # 화면 숫자(좋아요/댓글) — 날짜 줄 바로 위 숫자 1~2개
    page_likes = page_comments = None
    for i, l in enumerate(lines):
        if l.startswith("좋아요 또는 댓글을 남기려면"):
            nums = [x for x in lines[max(0, i - 4):i - 1] if re.fullmatch(r"[\d,]+", x)]
            if nums:
                page_likes = to_int(nums[0])
                page_comments = to_int(nums[1]) if len(nums) > 1 else None
            break
    # 댓글: '답글 달기' 앞 블록에서 본문 줄만 (작성자 핸들은 저장하지 않음)
    comments, owner_replies = [], 0
    for i, l in enumerate(lines):
        if l != "답글 달기":
            continue
        j = i - 1
        while j > 0 and (lines[j].startswith("좋아요") or lines[j] in UI_LINES):
            j -= 1
        text_end = j
        k = j
        while k > 0 and not re.fullmatch(r"\d+(주|일|시간|분|초)|\d+월 \d+일", lines[k]):
            k -= 1
        who = lines[k - 2] if k >= 2 else ""
        body = " ".join(x for x in lines[k + 1:text_end + 1] if x)
        if who == handle:
            owner_replies += 1
        elif body:
            comments.append(clean_comment(body))
    likes = page_likes if page_likes is not None else to_int(og_likes)
    n_comments = page_comments if page_comments is not None else to_int(og_comments)
    if "아직 댓글이 없습니다" in (v.get("text") or ""):
        n_comments = 0 if n_comments is None else n_comments
    return {
        "url": v["url"], "posted": kst(v.get("datetime")),
        "format": "릴스" if "/reel/" in v["url"] else ("동영상" if v.get("video") else "사진·캐러셀"),
        "collab_with_other_account": bool(author and author != handle),
        "caption": caption[:1200], "hashtags": re.findall(r"#[^\s#]+", caption),
        "likes": likes, "likes_source": "화면" if page_likes is not None else ("og 메타(캐시일 수 있음)" if og_likes else "비공개(계정이 좋아요 수를 숨김)"),
        "comments": n_comments, "comment_examples": comments[:5], "owner_replies_seen": owner_replies,
    }


def ig_count(v) -> int | None:
    """인스타 화면 숫자('1,234', '1.2만', '3천', '1.5K')를 정수로."""
    if v in (None, ""):
        return None
    t = str(v).replace(",", "").strip()
    for unit, mul in (("만", 10_000), ("천", 1_000), ("K", 1_000), ("M", 1_000_000)):
        if t.endswith(unit):
            try:
                return int(float(t[:-1]) * mul)
            except ValueError:
                return None
    return to_int(t)


def load_ig_manual(raw: Path) -> dict[str, dict]:
    """북마클릿 내보내기(raw/ig-manual-*.json)를 게시물 코드별로 모은다. 같은 게시물은 나중에 본 기록을 쓴다."""
    out: dict[str, dict] = {}
    mixed: list[str] = []
    for f in sorted(raw.glob("ig-manual-*.json")):
        for p in json.loads(f.read_text(encoding="utf-8")).get("posts", []):
            # 저장 도중 다음 게시물로 넘긴 기록: 코드(사진)와 주소(캡션·댓글)가 서로 다른 게시물이라 쓰지 않는다
            if p["code"] not in p.get("url", ""):
                mixed.append(p["code"])
                continue
            prev = out.get(p["code"])
            if not prev or (p.get("observed_at") or "") >= (prev.get("observed_at") or ""):
                out[p["code"]] = p
    missing = sorted(set(mixed) - set(out))
    if missing:
        print(f"섞인 인스타 기록 {len(mixed)}개 제외, 다시 저장할 게시물: " + ", ".join(f"https://www.instagram.com/p/{c}/" for c in missing))
    return out


def manual_row(p: dict, handle: str, ocr: dict[str, list[str]]) -> tuple[dict, list[dict]]:
    """북마클릿 기록 → instagram-posts 행 + 댓글 행(작성자 식별자 없음).

    이미지 속 글자(OCR)는 raw/ig-ocr.json 에 전체가 있고, 정리본에는 블로그 본문처럼 앞 300자만 넣는다.
    """
    # 로그인 화면은 캡션 끝에 '수정됨 · 1주' 같은 표시가 붙어 온다
    caption = re.sub(r"\s*(수정됨)?[\s\xa0·]*\d+(초|분|시간|일|주)\s*$", "", p.get("caption") or "").strip()
    slides = p.get("slides") or []
    image_text = "\n\n".join(t for t in ocr.get(p["code"], []) if t.strip())
    comments = p.get("comments") or []
    public = [c for c in comments if c.get("text") and not c.get("by_owner")]
    row = {
        "url": f"https://www.instagram.com/{handle}/{'reel' if '/reel/' in p['url'] else 'p'}/{p['code']}/",
        "posted": kst(p.get("posted")),
        # 로그인 화면은 릴스도 /p/ 주소로 열려서 북마클릿이 본 형식(영상 유무)을 따른다
        "format": "릴스" if "/reel/" in p["url"] or "릴스" in (p.get("format") or "") else ("동영상" if "동영상" in (p.get("format") or "") else "사진·캐러셀"),
        "collab_with_other_account": bool(p.get("account")) and p.get("account") != handle,
        "caption": caption[:1200], "hashtags": p.get("hashtags") or re.findall(r"#[^\s#]+", caption),
        "likes": ig_count(p.get("likes")),
        "likes_source": "화면(로그인)" if p.get("likes") not in (None, "") else ("비공개(계정이 좋아요 수를 숨김)" if p.get("likes_hidden") else None),
        "comments": ig_count(p.get("comment_count_shown")) if p.get("comment_count_shown") not in (None, "") else len(comments),
        "comments_collected": len(comments),
        "comment_examples": [clean_comment(c["text"]) for c in public][:5],
        "owner_replies_seen": sum(1 for c in comments if c.get("by_owner")),
        "slides": len(slides),
        "image_text_chars": len(image_text) if p["code"] in ocr else None,
        "image_text_excerpt": PHONE_RX.sub("[전화번호]", EMAIL_RX.sub("[이메일]", re.sub(r"\s+", " ", image_text)))[:300],
        "_image_text": image_text,
    }
    crow = [{
        "post_url": row["url"], "post_posted": row["posted"], "comment_date": kst(c.get("date")),
        "is_reply": c.get("is_reply"), "by_owner": c.get("by_owner"), "likes": c.get("likes"),
        "theme": comment_theme(c), "text": clean_comment(c.get("text") or ""),
    } for c in comments]
    return row, crow


def build_instagram(raw: Path) -> tuple[list[dict], list[dict], list[dict]]:
    profiles = json.loads((raw / "ig_profiles.json").read_text(encoding="utf-8"))
    posts_raw = json.loads((raw / "ig_posts.json").read_text(encoding="utf-8"))
    manual = load_ig_manual(raw)
    ocr_path = raw / "ig-ocr.json"
    ocr = json.loads(ocr_path.read_text(encoding="utf-8")) if ocr_path.exists() else {}
    rows, comment_rows, accounts = [], [], []
    for competitor, handle, label in INSTAGRAM:
        p = profiles[handle]
        m = re.match(r"팔로워 ([\d,.K만천]+)명, 팔로잉 ([\d,.K]+)명, 게시물 ([\d,]+)개", p.get("og") or "")
        # 로그인 없이 본 기록(최근 12개) + 로그인해서 북마클릿으로 본 기록. 같은 게시물이면 북마클릿 기록을 쓴다.
        by_code: dict[str, tuple[dict, str, list[dict]]] = {}
        for v in posts_raw.values():
            if v.get("handle") == handle:
                r = parse_ig(v, handle)
                code = r["url"].rstrip("/").rsplit("/", 1)[-1]
                by_code[code] = (r, "logged_out_post_page", [])
        for code, mp in manual.items():
            owner_in_url = (re.search(r"instagram\.com/([^/]+)/(p|reel)/", mp.get("url") or "") or [None, None])[1]
            if handle in {mp.get("account"), owner_in_url, *(mp.get("header_handles") or [])}:
                r, crow = manual_row(mp, handle, ocr)
                by_code[code] = (r, "manual_logged_in_bookmarklet", crow)
        for r, evidence, crow in by_code.values():
            image_text = r.pop("_image_text", "")
            rel, topics = plus_relevance(r["caption"].split("\n")[0], r["caption"] + "\n" + image_text)
            rows.append({"competitor": competitor, "account": handle, "account_type": label, **r,
                         "plus_relevance": rel, "plus_topics": topics, "evidence": evidence})
            comment_rows += [{"competitor": competitor, "account": handle, **c} for c in crow]
        mine = [r for r, _, _ in by_code.values()]
        n_manual = sum(1 for _, e, _ in by_code.values() if e.startswith("manual"))
        accounts.append({
            "competitor": competitor, "channel": "인스타그램", "account": handle, "account_type": label,
            "url": f"https://www.instagram.com/{handle}/",
            "total_posts_shown": to_int(m.group(3)) if m else None, "collected": len(mine),
            "followers": m.group(1) if m else None,
            "first_post": min((r["posted"] or "")[:10] for r in mine) if mine else None,
            "last_post": max((r["posted"] or "")[:10] for r in mine) if mine else None,
            "coverage": (f"로그인해서 직접 연 게시물 {n_manual}개(댓글 펼침) + " if n_manual else "")
                        + "로그인 없이 보이는 최근 게시물 12개",
        })
    rows.sort(key=lambda r: (r["competitor"], r["account"], r["posted"] or ""), reverse=False)
    return rows, comment_rows, accounts


def main(raw_dir: str) -> None:
    raw = Path(raw_dir).expanduser()
    self_rows = build_self_blogs(raw)
    write_csv(ROOT / "blogs" / "self-blog-posts.csv", self_rows,
              ["competitor", "blog", "published", "plus_relevance", "plus_topics", "title", "categories", "tags", "summary_by_company", "headings",
               "body_chars", "images", "brand_mentions", "coupon_mentions", "has_faq", "cta", "url", "engagement",
               "observed_at", "evidence"])

    nposts, ndetail, ncomments, naccounts = build_naver(raw)
    write_csv(ROOT / "blogs" / "naver-blog-posts.csv", nposts,
              ["competitor", "blog_id", "account_type", "published", "plus_relevance", "plus_topics", "category", "title", "excerpt", "likes",
               "comments", "shares", "photos", "video_thumbnail", "body_chars", "images", "videos", "tags", "headings",
               "external_links", "comments_collected", "secret_comments", "owner_replies", "comment_themes", "url",
               "evidence"])
    write_json(ROOT / "blogs" / "naver-blog-posts.json", nposts)
    write_json(ROOT / "blogs" / "naver-blog-post-details.json", ndetail)
    write_csv(ROOT / "blogs" / "naver-blog-comments.csv", ncomments,
              ["competitor", "blog_id", "post_published", "post_title", "comment_date", "is_reply", "by_owner", "secret",
               "deleted", "commenter_looks_business", "sympathy", "theme", "text", "post_url"])

    igrows, igcomments, igaccounts = build_instagram(raw)
    write_csv(ROOT / "instagram" / "instagram-posts.csv", igrows,
              ["competitor", "account", "account_type", "posted", "plus_relevance", "plus_topics", "format", "collab_with_other_account", "caption",
               "hashtags", "likes", "likes_source", "comments", "comments_collected", "comment_examples", "owner_replies_seen",
               "slides", "image_text_chars", "image_text_excerpt", "url", "evidence"])
    write_json(ROOT / "instagram" / "instagram-posts.json", igrows)
    write_csv(ROOT / "instagram" / "instagram-comments.csv", igcomments,
              ["competitor", "account", "post_posted", "comment_date", "is_reply", "by_owner", "likes", "theme", "text", "post_url"])

    self_accounts = []
    for blog in sorted({r["blog"] for r in self_rows}):
        rs = [r for r in self_rows if r["blog"] == blog]
        dates = sorted(r["published"] for r in rs if r["published"])
        self_accounts.append({
            "competitor": rs[0]["competitor"], "channel": "자체 블로그", "account": blog,
            "account_type": "채용·팀 문화" if "팀 블로그" in blog else "브랜드 공식",
            "url": SELF_BLOG_HOME.get(blog),
            "total_posts_shown": len(rs), "collected": len(rs),
            "first_post": dates[0][:10] if dates else None, "last_post": dates[-1][:10] if dates else None,
            "followers": None, "coverage": "sitemap 전체 글(제목·날짜·회사 요약문·소제목·분량·CTA) + 본문 전체(raw/)",
        })
    accounts = self_accounts + naccounts + igaccounts
    write_csv(ROOT / "accounts.csv", accounts,
              ["competitor", "channel", "account", "account_type", "url", "total_posts_shown", "collected",
               "first_post", "last_post", "followers", "total_visitors", "official_badge", "coverage"])
    print(f"self {len(self_rows)} / naver {len(nposts)} (with comments {len(ndetail)}, comments {len(ncomments)})"
          f" / instagram {len(igrows)} (comments {len(igcomments)}) / accounts {len(accounts)}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
