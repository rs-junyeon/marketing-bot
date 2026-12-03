"""회의 자료(report/meeting.md)를 HTML로 만든다. PDF 인쇄와 final/ 복사는 final.sh가 한다.

스타일과 마크다운 변환은 competitors/build_reports.py 것을 그대로 써서 final/의 다른 문서와 모양을 맞춘다.
"""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]

_spec = importlib.util.spec_from_file_location("competitor_reports", REPO / "competitors" / "build_reports.py")
if _spec is None or _spec.loader is None:
    raise SystemExit("competitors/build_reports.py 를 찾지 못했습니다")
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)  # __main__ 가드가 있어 함수·스타일만 불러온다
md_to_html, page, esc = _mod.md_to_html, _mod.page, _mod.esc

TITLE = "경쟁사 채널 조사와 쿠핀 PLUS 봇 적용 방안"
EYEBROW = "알에스팀 마케팅 봇 · 2026-12-01 회의 후속 · 작성 전준연 · 2026-12-03"
LEAD = "2026-12-01 회의에서 받은 할 일 4가지(채널 조사, 자동화 나열, 방향, 봇 적용)를 정리했습니다. 목표는 쿠핀 PLUS 사장님 초기 유입입니다."

SUMMARY = [
    "<b>채널 조사</b>: 경쟁사 블로그 2,224개, 인스타그램 207개(댓글 1,713개)를 봤습니다. 블로그는 반응보다 검색 유입용이고, 인스타그램 팔로워는 사장님보다 손님입니다. 유튜브는 경쟁사 모두 약합니다. 카페는 회사 계정을 기다리는 중입니다.",
    "<b>방향(의견)</b>: ① 검색 콘텐츠 ② 손님 쿠폰 화면·가게 이벤트로 사장님 유입 ③ 문의·가입 중단 사장님 회수 ④ 지원사업·제휴 모니터링. 경쟁사 분석은 광고 역추적보다 콘텐츠·불만 모니터링이 실제로 쓸모 있었습니다.",
    "<b>봇 적용</b>: 봇 7개를 '언제 → 입력 → 하는 일 → 사람 확인 → 측정' 순서로 적었습니다. 게시·발송·연락은 모두 사람이 승인한 뒤에 합니다.",
    "<b>먼저 정할 것</b>: 가입 UTM 데이터 열람, 쿠핀 채널 운영 여부, 손님 쿠폰 화면 문구, 모니터링 수집 방식입니다(5장).",
]

# 문서에 나오는 공개 사실의 출처(2026-12-02~03 확인)
SOURCES = [
    ("경쟁사 네이버 블로그", "https://blog.naver.com/toss_place · https://blog.naver.com/payhere · https://blog.naver.com/runningdodo · https://blog.naver.com/nicedgteam"),
    ("경쟁사 자체 블로그", "https://tossplace.com/story · https://payhere.in/blog/ · https://blog.payhere.in/ · https://dangoltalk.co.kr/blog"),
    ("경쟁사 인스타그램", "https://www.instagram.com/toss.place/ · /payhere.in/ · /dangoltalk/ · /placen_official/ · /dodopoint_official/"),
    ("경쟁사 유튜브", "https://www.youtube.com/@payhere_in · https://www.youtube.com/@toss_place · https://www.youtube.com/@dangoltok_official"),
    ("도도포인트 손님 앱", "https://play.google.com/store/apps/details?id=com.fnb.dodo (설치 수), AppInsider 집계(앱스토어 평점)"),
    ("네이버 robots.txt", "https://m.blog.naver.com/robots.txt · https://rss.blog.naver.com/robots.txt"),
]


def build() -> str:
    md = (HERE / "meeting.md").read_text(encoding="utf-8")
    summary = '<div class="answer"><h2>한눈에 보기</h2><ul>' + "".join(f"<li>{s}</li>" for s in SUMMARY) + "</ul></div>"
    src_rows = "".join(f"<tr><td>{esc(k)}</td><td>{esc(v)}</td></tr>" for k, v in SOURCES)
    sources = (
        "<h2>근거 출처</h2><p class=\"muted\">수치는 2026-12-02~03에 공개 화면에서 확인했습니다. "
        "블로그·인스타그램 글별 주소는 수집 데이터의 각 행에 있습니다.</p>"
        f"<table><thead><tr><th>항목</th><th>주소</th></tr></thead><tbody>{src_rows}</tbody></table>"
    )
    # 1단계 표시를 배지로
    body = md_to_html(md)
    body = body.replace("<b>[확인]</b>", '<span class="tag">확인</span>').replace("<b>[의견]</b>", '<span class="tag in">의견</span>')
    body = body.replace("[확인", '<span class="tag">확인').replace("[의견]", '<span class="tag in">의견</span>')
    body = re.sub(r'<span class="tag">확인([^\]<]*)\]', r'<span class="tag">확인\1</span>', body)
    # 첫 칸이 짧은 이름표(묶음·순서·단계)인 표는 글자가 쪼개지지 않게 줄바꿈을 막는다
    for head in ("묶음", "순서", "단계", "경쟁사"):
        body = body.replace(f"<table><thead><tr><th>{head}</th>", f'<table class="nowrap1"><thead><tr><th>{head}</th>')
    style = "<style>.nowrap1 td:first-child{white-space:nowrap}</style>"
    return page(TITLE, EYEBROW, esc(LEAD), style + summary + body + sources)


if __name__ == "__main__":
    out = HERE / "out"
    out.mkdir(exist_ok=True)
    html_text = build()
    left = re.findall(r"\[확인|\[의견|\*\*|\{\{", html_text)
    (out / "channels-meeting.html").write_text(html_text, encoding="utf-8")
    print(f"channels-meeting.html  leftover_markup={len(left)}")
