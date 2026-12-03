"""collect.js / export.js 를 북마클릿 설치 페이지(install.html)로 만든다.

사용: python3 channels/tools/ig_bookmarklet/build.py
     → channels/tools/ig_bookmarklet/install.html 을 Chrome 으로 열고 버튼 두 개를 북마크바로 끌어다 놓는다.
"""

import html
import re
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent


def bookmarklet(js_path: Path) -> str:
    src = js_path.read_text(encoding="utf-8")
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)  # 블록 주석 제거(크기 줄이기). 줄바꿈은 %0A 로 보존돼 // 주석도 안전하다
    src = "\n".join(line for line in src.split("\n") if line.strip() and not line.strip().startswith("//"))
    return "javascript:" + urllib.parse.quote(src, safe="")


def main() -> None:
    collect = bookmarklet(HERE / "collect.js")
    export = bookmarklet(HERE / "export.js")
    page = f"""<!doctype html><meta charset="utf-8"><title>IG 수집 북마클릿 설치</title>
<style>body{{font:15px/1.6 sans-serif;max-width:720px;margin:40px auto;padding:0 16px}}
a.bm{{display:inline-block;padding:10px 16px;margin:6px 8px 6px 0;border-radius:8px;background:#111;color:#fff;text-decoration:none}}
code{{background:#f2f2f2;padding:1px 4px;border-radius:4px}}</style>
<h1>인스타그램 수집 북마클릿</h1>
<p>아래 두 버튼을 Chrome 북마크바로 <b>끌어다 놓으세요</b>(북마크바가 안 보이면 ⌘+Shift+B).</p>
<p><a class="bm" href="{html.escape(collect)}">IG 저장</a><a class="bm" href="{html.escape(export)}">IG 내보내기</a></p>
<ol>
<li>인스타그램에 로그인하고 경쟁사 게시물을 하나 엽니다(주소에 <code>/p/</code> 또는 <code>/reel/</code>).</li>
<li><b>IG 저장</b>을 누르면 그 게시물의 댓글·답글을 펼친 뒤 저장해요. 화면 위에 결과가 떠요.</li>
<li>다 모으면 <b>IG 내보내기</b> → 받은 <code>ig-manual-….json</code> 을 <code>marketing-bot/channels/raw/</code> 에 넣어요.</li>
</ol>
<p>버튼은 지금 열린 게시물만 읽고, 다른 게시물로 넘어가거나 따로 데이터를 요청하지 않아요.</p>
"""
    (HERE / "install.html").write_text(page, encoding="utf-8")
    print(f"install.html 생성 (IG 저장 {len(collect):,}자, IG 내보내기 {len(export):,}자)")


if __name__ == "__main__":
    main()
