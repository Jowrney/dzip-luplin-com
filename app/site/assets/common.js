// 될집 Dzip — 사이트·관리자 공통 도우미

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

/** h('div.card', {onclick}, child, ...) 형태의 작은 요소 생성기 */
export function h(tag, attrs, ...children) {
  const [name, ...classes] = tag.split('.');
  const node = document.createElement(name || 'div');
  if (classes.length) node.className = classes.join(' ');
  if (attrs && (typeof attrs !== 'object' || attrs instanceof Node || Array.isArray(attrs))) {
    children.unshift(attrs);
    attrs = null;
  }
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value == null || value === false) continue;
    if (key.startsWith('on') && typeof value === 'function') node.addEventListener(key.slice(2), value);
    else if (key === 'html') node.innerHTML = value;
    else if (key === 'class') node.className += (node.className ? ' ' : '') + value;
    else node.setAttribute(key, value === true ? '' : value);
  }
  append(node, children);
  return node;
}

function append(node, children) {
  for (const child of children.flat(Infinity)) {
    if (child == null || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
}

/** JSON API 호출. 오류 응답은 {error} 문구를 담은 Error로 던집니다. */
export async function api(path, { method = 'GET', body, signal } = {}) {
  const init = { method, credentials: 'same-origin', signal, headers: { Accept: 'application/json' } };
  if (body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  const res = await fetch(path, init);
  let data = null;
  try { data = await res.json(); } catch { /* 본문 없음 */ }
  if (!res.ok) {
    const err = new Error((data && data.error) || `요청을 처리하지 못했어요 (${res.status})`);
    err.status = res.status;
    throw err;
  }
  return data;
}

export function bytes(n) {
  if (!Number.isFinite(n) || n <= 0) return '';
  if (n >= 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)}MB`;
  return `${Math.max(1, Math.round(n / 1024))}KB`;
}

export const num = (n) => Number(n || 0).toLocaleString('ko-KR');

export function ago(seconds) {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s}초 전`;
  if (s < 3600) return `${Math.floor(s / 60)}분 전`;
  return `${Math.floor(s / 3600)}시간 전`;
}

export async function copy(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast('복사했어요');
  } catch {
    toast('복사하지 못했어요. 직접 선택해 주세요');
  }
}

let toastTimer;
export function toast(message) {
  let node = $('.toast');
  if (!node) {
    node = h('div.toast', { role: 'status' });
    document.body.append(node);
  }
  node.textContent = message;
  node.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { node.hidden = true; }, 1800);
}

/** 문서 본문 모달 (사이트·관리자 공통) */
export function openDocModal(doc) {
  const body = h('div.modal-body', '불러오는 중…');
  const close = () => { back.remove(); document.removeEventListener('keydown', onKey); };
  const onKey = (e) => { if (e.key === 'Escape') close(); };
  const back = h('div.modal-back', { onclick: (e) => { if (e.target === back) close(); } },
    h('div.modal', { role: 'dialog', 'aria-modal': 'true', 'aria-label': doc.title },
      h('div.modal-head',
        h('h3', doc.title),
        h('button.pill.close', { type: 'button', onclick: close }, '닫기')),
      h('div.modal-actions', docButtons(doc, { withText: false })),
      body));
  document.body.append(back);
  document.addEventListener('keydown', onKey);
  api(`/api/public/docs/${encodeURIComponent(doc.id)}/text`)
    .then((data) => {
      body.textContent = (data.pages || [])
        .map((p) => `── ${p.label || `${p.page}쪽`} ──\n${(p.text || '').trim()}`)
        .join('\n\n') || '추출한 본문이 없어요.';
    })
    .catch((err) => { body.textContent = err.message; });
}

/** [본문] [원본 파일] [출처 ↗] 버튼 묶음 */
export function docButtons(doc, { withText = true } = {}) {
  const out = [];
  if (withText && doc.hasText) {
    out.push(h('button.pill', { type: 'button', onclick: () => openDocModal(doc) }, icon('doc'), '본문'));
  }
  const files = doc.files || [];
  files.forEach((file, i) => {
    const label = files.length > 1 ? `원본 ${i + 1}` : '원본 파일';
    out.push(h('a.pill', { href: `/api/public/docs/${encodeURIComponent(doc.id)}/raw?file=${i}`, target: '_blank', rel: 'noopener', title: file.name }, label));
  });
  if (doc.source) {
    out.push(h('a.pill.bare', { href: doc.source, target: '_blank', rel: 'noopener noreferrer' }, '출처', icon('out')));
  }
  return out;
}

/** 공고·법령 칩 목록 */
export function docChips(doc, { admin = false } = {}) {
  const chips = [];
  if (doc.category === 'law') {
    if (doc.effective) chips.push(h('span.chip', `시행 ${doc.effective}`));
    if (admin) chips.push(h('span.mono.doc-id', doc.id));
    return chips;
  }
  if (doc.kind) chips.push(h('span.chip', doc.kind));
  if (doc.region) chips.push(h('span.chip', doc.region));
  if (doc.status) chips.push(h('span.chip', doc.status));
  if (doc.deadline) chips.push(h('span.chip', `마감 ${doc.deadline}`));
  if (doc.posted) chips.push(h('span.chip', `게시 ${doc.posted}`));
  const file = (doc.files || [])[0];
  if (admin) {
    if (file) chips.push(h('span.chip', `${file.format || 'PDF'} · ${bytes(file.bytes)}`));
    if (doc.pages) chips.push(h('span.chip.ok', `색인 ${doc.pages.searchable}/${doc.pages.total}쪽`));
    chips.push(h('span.mono.doc-id', doc.id));
  } else if (file) {
    chips.push(h('span.chip', file.format || 'PDF'));
    chips.push(h('span.chip', bytes(file.bytes)));
  }
  return chips;
}

const ICONS = {
  cpu: '<rect x="5" y="5" width="14" height="14" rx="2"/><path d="M9 9h6v6H9zM9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3"/>',
  sliders: '<path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0"/><circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  doc: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 13h6M9 17h6"/>',
  out: '<path d="M7 17 17 7M9 7h8v8"/>',
  home: '<path d="M4 10.5 12 4l8 6.5V19a1 1 0 0 1-1 1h-5v-6h-4v6H5a1 1 0 0 1-1-1z"/>',
  scale: '<path d="M12 4v16M8 20h8M5 7h14M5 7l-3 6a3 3 0 0 0 6 0zM19 7l-3 6a3 3 0 0 0 6 0z"/>',
  flow: '<circle cx="6" cy="6" r="2.2"/><circle cx="18" cy="18" r="2.2"/><path d="M6 8.2V12a3 3 0 0 0 3 3h3a3 3 0 0 1 3 3"/>',
  chat: '<path d="M20 11.5a7.5 7.5 0 0 1-11 6.6L4 19.5l1.4-4.4A7.5 7.5 0 1 1 20 11.5z"/>',
  key: '<circle cx="7.5" cy="15.5" r="3.5"/><path d="m10 13 9-9M16 7l2.5 2.5M14 9l2 2"/>',
  logout: '<path d="M10 4H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h4M15 16l4-4-4-4M19 12H9"/>',
  refresh: '<path d="M20 12a8 8 0 1 1-2.3-5.7M20 4v5h-5"/>',
  back: '<path d="m15 5-7 7 7 7"/>',
  send: '<path d="M5 12h14M13 6l6 6-6 6"/>',
  arrow: '<path d="M5 12h13M13 7l5 5-5 5"/>',
};

export function icon(name, size) {
  const span = document.createElement('span');
  span.className = `ic ic-${name}`;
  span.innerHTML = `<svg viewBox="0 0 24 24" width="${size || 16}" height="${size || 16}" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ''}</svg>`;
  span.style.display = 'inline-flex';
  return span;
}
