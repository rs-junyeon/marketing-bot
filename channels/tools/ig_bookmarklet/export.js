/*
 * 인스타그램 수집 북마클릿 — "IG 내보내기"
 * localStorage 에 쌓인 게시물을 JSON 파일 하나로 내려받는다. 내려받은 뒤 비울지 묻는다.
 */
(() => {
  const STORE_KEY = 'rsteam_ig_collect_v1';
  const store = JSON.parse(localStorage.getItem(STORE_KEY) || '{}');
  const posts = Object.values(store);
  if (!posts.length) { alert('저장된 게시물이 없어요. 게시물에서 [IG 저장]을 먼저 눌러 주세요.'); return; }
  const stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
  const blob = new Blob([JSON.stringify({ exported_at: new Date().toISOString(), count: posts.length, posts }, null, 1)],
    { type: 'application/json' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = `ig-manual-${stamp}.json`;
  document.body.appendChild(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
  setTimeout(() => {
    if (confirm(`${posts.length}개를 내려받았어요.\n파일을 channels/raw/ 에 옮긴 뒤 [확인]을 누르면 브라우저에 쌓인 기록을 비워요.\n(아직 안 옮겼으면 [취소])`)) {
      localStorage.removeItem(STORE_KEY);
    }
  }, 800);
})();
