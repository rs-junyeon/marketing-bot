/*
 * 인스타그램 게시물 수집 북마클릿 — "IG 저장"
 *
 * 사람이 직접 연 게시물 하나에서만 동작한다.
 *  0) 캐러셀이면 '다음'을 눌러 넘기며 각 장의 이미지 주소·대체 텍스트를 모은다(글자는 나중에 이 맥에서 OCR).
 *  1) 댓글 로딩을 기다린 뒤, 댓글 목록을 스크롤하거나 '댓글 더 읽어들이기'·'답글 보기'를 눌러
 *     1.2~2.2초 간격으로 끝까지 펼친다(새 댓글이 안 늘면 멈춤, 최대 MAX_CLICKS번).
 *  2) 화면에 보이는 캡션·게시일·좋아요·댓글 수·댓글 내용을 읽는다.
 *  3) 브라우저 localStorage(STORE_KEY)에 게시물 단위로 쌓는다. 같은 게시물을 다시 누르면 덮어쓴다.
 * 하지 않는 것: 다른 게시물로 이동, 인스타 내부 API 요청, 계정·토큰 읽기, 댓글 작성자 닉네임 저장.
 */
(async () => {
  const STORE_KEY = 'rsteam_ig_collect_v1';
  const MAX_CLICKS = 40;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const toast = (msg, ms = 2500) => {
    let el = document.getElementById('rsteam-ig-toast');
    if (!el) {
      el = document.createElement('div');
      el.id = 'rsteam-ig-toast';
      el.style.cssText = 'position:fixed;z-index:2147483647;left:50%;top:16px;transform:translateX(-50%);' +
        'background:#111;color:#fff;padding:10px 16px;border-radius:8px;font:14px/1.4 sans-serif;max-width:80vw;white-space:pre-line';
      document.body.appendChild(el);
    }
    el.textContent = msg;
    clearTimeout(el._t);
    if (ms) el._t = setTimeout(() => el.remove(), ms);
  };

  const m = location.pathname.match(/\/(p|reel|tv)\/([^/?#]+)/);
  if (!m) { toast('게시물 화면에서 눌러 주세요 (주소에 /p/ 또는 /reel/ 이 있어야 해요)'); return; }
  const code = m[2];
  // 저장이 끝나기 전에 다음 게시물로 넘기면 앞 게시물의 사진과 뒤 게시물의 캡션·댓글이 섞인다(2026-12-03 실제 발생). 넘어가면 저장하지 않는다.
  const startPath = location.pathname;
  const moved = () => location.pathname !== startPath;
  // 게시물이 들어 있는 영역: 그리드에서 열면 팝업(dialog), 주소로 열면 main. 로그인 안내 같은 다른 팝업은 건너뛴다.
  const candidates = [...document.querySelectorAll('div[role=dialog] article, div[role=dialog], article, main')];
  const root = candidates.find((el) => el.querySelector(`a[href*="/${code}/"]`) && el.querySelector('time')) ||
    document.querySelector('main') || document.body;

  // ---------- 0) 슬라이드(사진·카드뉴스) 주소 모으기 ----------
  // 이미지 속 글자는 나중에 이 맥에서 OCR 한다(tools/ig_images/fetch_ocr.py). 여기서는 각 장의 주소와 대체 텍스트만 남긴다.
  // 캐러셀은 앞뒤 몇 장만 화면에 그려 두므로 '다음' 화살표를 눌러 가며 모은다.
  const otherPost = (el) => { const a = el.closest('a[href]'); return Boolean(a) && /\/(p|reel)\//.test(a.getAttribute('href')) && !a.getAttribute('href').includes(code); };
  const bestSrc = (img) => {
    const set = (img.getAttribute('srcset') || '').split(',').map((x) => x.trim().split(/\s+/)).filter((x) => x[0]);
    set.sort((x, y) => parseInt(y[1] || '0', 10) - parseInt(x[1] || '0', 10));
    return (set[0] && set[0][0]) || img.currentSrc || img.src;
  };
  const slides = new Map();
  const collectSlides = () => {
    root.querySelectorAll('img').forEach((img) => {
      if (otherPost(img) || img.getBoundingClientRect().width < 250 || img.closest('a[href*="/c/"]')) return;
      const src = bestSrc(img);
      const key = (src || '').split('?')[0];
      if (key && !slides.has(key)) slides.set(key, { kind: 'image', src, alt: img.alt || '' });
    });
    root.querySelectorAll('video').forEach((v) => {
      const key = 'video:' + (v.poster || v.currentSrc || slides.size).toString().split('?')[0];
      if (!slides.has(key)) slides.set(key, { kind: 'video', src: v.poster || null, alt: '' });
    });
  };
  const nextBtn = () => [...root.querySelectorAll('button[aria-label="다음"], button[aria-label="Next"]')]
    .find((b) => b.getClientRects().length > 0);
  collectSlides();
  for (let i = 0; i < 20 && !moved(); i++) {
    const nb = nextBtn();
    if (!nb) break;
    toast(`사진을 넘겨 보는 중이에요… (${slides.size}장)`, 0);
    nb.click();
    await sleep(800 + Math.random() * 600);
    collectSlides();
  }

  // ---------- 1) 댓글·답글 펼치기 ----------
  // 로그인 화면: 댓글은 처음에 로딩(스피너) 후 나타나고, 그 뒤는 댓글 목록을 스크롤해야 더 불러온다(무한 스크롤).
  // 로그인 안 한 화면·옛 화면: '댓글 더 읽어들이기(+)'·'답글 보기' 버튼. 둘 다 처리한다.
  const commentLinks = () => root.querySelectorAll('a[href*="/c/"]').length;
  // 로딩 아이콘만 본다(동영상 재생바 같은 progressbar 는 제외 — 릴스에서 계속 '로딩 중'으로 보여 기다림이 길어졌다)
  const spinning = () => [...root.querySelectorAll('svg[aria-label*="로드 중"], svg[aria-label*="Loading"], [data-visualcompletion="loading-state"]')]
    .some((e) => !e.closest('video') && e.getClientRects().length > 0);
  // 스피너가 사라지고 댓글 수가 멈출 때까지 기다린다. 화면에 늘 떠 있는 로딩 표시도 있어서(릴스 영상 자리 등),
  // 2.5초가 지나면 스피너가 있어도 댓글 수가 멈춰 있으면 끝으로 본다.
  const settle = async (maxMs) => {
    let last = -1, stable = 0;
    for (let t = 0; t < maxMs; t += 400) {
      const n = commentLinks();
      stable = n === last ? stable + 1 : 0;
      if (stable >= 2 && (!spinning() || t >= 2500)) return;
      last = n;
      await sleep(400);
    }
  };
  const scrollBox = () => {                     // 댓글 목록을 감싼, 실제로 스크롤되는 상자
    let n = root.querySelector('a[href*="/c/"]');
    while (n && n !== document.body) {
      const oy = getComputedStyle(n).overflowY;
      if (/(auto|scroll)/.test(oy) && n.scrollHeight > n.clientHeight + 10) return n;
      n = n.parentElement;
    }
    return null;
  };
  const clickTargets = () => {
    const out = [];
    root.querySelectorAll('svg[aria-label]').forEach((s) => {
      if (/댓글 더 읽어들이기|Load more comments/i.test(s.getAttribute('aria-label'))) out.push(s.closest('button,[role=button]') || s.parentElement);
    });
    root.querySelectorAll('button,[role=button],span').forEach((b) => {
      const t = (b.textContent || '').trim();
      if (/^(답글 보기|답글 \d+개 모두 보기|View (all )?\d* ?repl|댓글 더 보기|View more comments)/i.test(t) && t.length < 30) out.push(b);
    });
    return out.filter((b) => b && Number(b.dataset.rsNoProgress || 0) < 2);   // 두 번 눌러도 안 늘면 그 버튼은 그만
  };

  toast('댓글을 불러오는 중이에요…', 0);
  await settle(8000);                           // 처음 로딩
  let clicks = 0, idle = 0;
  while (clicks < MAX_CLICKS && idle < 2 && !moved()) {
    const before = commentLinks();
    const t = clickTargets()[0];
    if (t) {
      t.scrollIntoView({ block: 'center' });
      t.click();
    } else {
      const box = scrollBox();
      if (!box) break;                          // 스크롤할 게 없으면 댓글이 다 보이는 것
      box.scrollTop = box.scrollHeight;
    }
    clicks++;
    toast(`댓글을 펼치는 중이에요… (${clicks}번, 지금 ${commentLinks()}개)\n끝날 때까지 다음 게시물로 넘기지 마세요`, 0);
    await sleep(1200 + Math.random() * 1000);
    await settle(5000);
    const grew = commentLinks() > before;
    if (t) t.dataset.rsNoProgress = grew ? '0' : String(Number(t.dataset.rsNoProgress || 0) + 1);
    idle = grew ? 0 : idle + 1;                 // 두 번 연속 안 늘면 끝
  }

  // ---------- 2) 읽기 ----------
  const isProfile = (h) => /^\/[^/]+\/$/.test(h || '') && !/^\/(explore|p|reel|reels|stories|accounts)\//.test(h);
  const ownerFromUrl = (location.pathname.match(/^\/([^/]+)\/(p|reel)\//) || [])[1];
  // 한 덩어리(캡션·댓글·답글) = <time> 하나만 품은 가장 바깥 요소. 위로 올라가다 <time>이 2개가 되기 직전에서 멈춘다.
  const unitOf = (timeEl) => {
    let n = timeEl;
    while (n.parentElement && n.parentElement !== root && n.parentElement.querySelectorAll('time').length === 1) n = n.parentElement;
    return n;
  };
  const authorOf = (unit) => {
    const a = [...unit.querySelectorAll('a[href^="/"]')].find((x) => isProfile(x.getAttribute('href')));
    return a ? a.getAttribute('href').replace(/\//g, '') : '';
  };
  const UI = /^(수정됨([\s·]*\d+(초|분|시간|일|주))?|•|·|좋아요|답글 달기|답글 숨기기|답글 보기.*|번역 보기|See translation|Reply|Like|인증됨|\d+(초|분|시간|일|주)|(\d+(초|분|시간|일|주))?(좋아요 [\d,]+개)?답글 달기|\d+월 \d+일.*|\d{4}년 \d+월 \d+일|좋아요 [\d,]+개|[\d,]+|아직 댓글이 없습니다\.?|댓글을 남겨보세요\.?)$/;
  const cleanText = (unit, author) => unit.innerText.split('\n').map((s) => s.trim())
    .filter((s) => s && s !== author && !UI.test(s)).join('\n').trim();

  const units = [...root.querySelectorAll('time')].map((t) => ({ t, u: unitOf(t) }));
  const linkOf = (t) => (t.closest('a') ? t.closest('a').getAttribute('href') || '' : '');
  const commentUnits = units.filter(({ t, u }) => /\/c\/\d+/.test(linkOf(t)) || u.querySelector('a[href*="/c/"]'));
  const inComment = (el) => commentUnits.some(({ u }) => u.contains(el));

  // 게시일: 게시물 주소로 가는 링크 안의 <time>
  let owner = ownerFromUrl || null, caption = '', posted = null, headerHandles = [];
  const postUnit = units.find(({ t }) => linkOf(t).includes(`/${code}/`) && !linkOf(t).includes('/c/'));
  if (postUnit) posted = postUnit.t.getAttribute('datetime');

  // 캡션: 댓글도 게시일 줄도 아닌, 작성자 링크가 있는 첫 덩어리
  const capUnit = units.find((x) => x !== postUnit && !commentUnits.includes(x) && authorOf(x.u));
  if (capUnit) {
    const handle = authorOf(capUnit.u);
    owner = owner || handle;
    caption = cleanText(capUnit.u, handle);
    if (!posted) posted = capUnit.t.getAttribute('datetime');
  }

  // 공동 게시물은 공동 작성자가 캡션 밖(게시물 머리)에 나온다. 댓글 밖의 계정 링크를 모두 남겨, 어느 경쟁사 글인지 맞출 때 쓴다(가져올 땐 경쟁사 계정만 본다)
  headerHandles = [...new Set([...root.querySelectorAll('a[href^="/"]')].filter((x) => !inComment(x))
    .map((x) => x.getAttribute('href')).filter(isProfile).map((h) => h.replace(/\//g, '')))];

  // 게시물 좋아요·댓글 수: 댓글 덩어리 밖의 '좋아요'/'댓글 달기' 아이콘 옆 숫자, 없으면 '좋아요 N개' 문구
  const num = (s) => { const x = (s || '').replace(/[^\d.만천KM,]/g, ''); return x || null; };
  // 하단 동작 줄은 [좋아요 아이콘][숫자][댓글 아이콘][숫자]… 순서다. 아이콘 버튼 바로 뒤, 다음 아이콘 전에 나오는 숫자를 쓴다.
  const isNum = (t) => /^[\d,.]+(만|천|K|M)?$/.test((t || '').trim());
  const iconNum = (label) => {
    const seq = [...root.querySelectorAll('button,[role=button]')].filter((e) => !inComment(e));
    const i = seq.findIndex((e) => e.querySelector(`svg[aria-label="${label}"]`));
    if (i < 0) return null;
    if (isNum(seq[i].innerText)) return seq[i].innerText.trim();
    for (let j = i + 1; j < seq.length; j++) {
      if (seq[j].querySelector('svg[aria-label]')) break;
      if (isNum(seq[j].innerText)) return seq[j].innerText.trim();
    }
    return null;
  };
  let likes = iconNum('좋아요') || iconNum('Like');
  const commentCount = iconNum('댓글 달기') || iconNum('Comment');
  if (!likes) {
    const t = [...root.querySelectorAll('section span, section a, span')].filter((e) => !inComment(e)).map((e) => e.innerText)
      .find((s) => /^좋아요 [\d,]+개$|^[\d,]+ likes?$/.test(s || ''));
    if (t) likes = num(t);
  }
  const likesHidden = !likes && /좋아요.*(숨김|여러 명)|others/.test(root.innerText);

  // 댓글·답글: 링크 /c/{댓글}/ 또는 /c/{댓글}/r/{답글}/
  const seen = new Map();
  commentUnits.forEach(({ t, u }) => {
    const href = linkOf(t) || (u.querySelector('a[href*="/c/"]')?.getAttribute('href') || '');
    const cm = href.match(/\/c\/(\d+)(?:\/r\/(\d+))?/);
    if (!cm) return;
    const id = cm[2] || cm[1];
    if (seen.has(id)) return;
    const handle = authorOf(u);
    const likeBtn = [...u.querySelectorAll('button,[role=button],span')].map((e) => e.textContent.trim()).find((s) => /^좋아요 [\d,]+개$/.test(s));
    seen.set(id, {
      id,
      parent: cm[2] ? cm[1] : null,
      is_reply: Boolean(cm[2]),
      by_owner: Boolean(owner) && handle === owner,
      text: cleanText(u, handle),
      date: t.getAttribute('datetime'),
      likes: likeBtn ? Number(likeBtn.replace(/[^\d]/g, '')) : 0,
    });
  });
  const comments = [...seen.values()];

  // ---------- 3) 저장 ----------
  if (moved()) {
    toast('⚠ 저장 중에 다른 게시물로 넘어가서 이 게시물은 저장하지 않았어요.\n다시 열고 [IG 저장]을 누른 뒤 "저장했어요"가 뜰 때까지 기다려 주세요.', 0);
    return;
  }
  const store = JSON.parse(localStorage.getItem(STORE_KEY) || '{}');
  store[code] = {
    code,
    url: location.origin + location.pathname,
    account: owner,
    header_handles: headerHandles,
    format: /\/reel\//.test(location.pathname) || root.querySelector('video') ? '릴스·동영상' : '사진·캐러셀',
    posted, caption,
    hashtags: (caption.match(/#[^\s#]+/g) || []),
    slides: [...slides.values()],
    likes, likes_hidden: likesHidden,
    comment_count_shown: commentCount,
    comments_collected: comments.length,
    expand_clicks: clicks,
    expand_capped: clicks >= MAX_CLICKS,
    comments,
    observed_at: new Date().toISOString(),
    method: 'manual_logged_in_bookmarklet_v1',
  };
  try {
    localStorage.setItem(STORE_KEY, JSON.stringify(store));
  } catch (e) {
    toast('⚠ 저장 공간이 가득 찼어요. [IG 내보내기]로 파일을 받고 비운 뒤 이 게시물을 다시 저장해 주세요.', 0);
    return;
  }
  const n = Object.keys(store).length;
  const warn = clicks >= MAX_CLICKS ? '\n⚠ 펼치기 상한에 걸렸어요(댓글이 더 있을 수 있음)' : '';
  toast(`저장했어요 (지금까지 ${n}개)\n사진 ${slides.size}장 · 좋아요 ${likes ?? '-'} · 댓글 ${comments.length}/${commentCount ?? '?'}개 · ${posted ? posted.slice(0, 10) : '날짜 못 찾음'}${warn}`, 4000);
})();
