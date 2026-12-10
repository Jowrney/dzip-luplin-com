// 될집 Dzip — 관리자 콘솔
import { $, h, api, num, ago, copy, icon, docButtons, docChips } from './common.js?v=3';
import { render } from './chat.js?v=6';
import { viewModels, viewAutorag, viewUpdates } from './admin-settings.js?v=2';

const MENU = [
  { path: '#/', label: '대시보드', icon: 'home' },
  { group: '공고 색인' },
  { path: '#/kb/notice', label: '공고원문', icon: 'doc' },
  { path: '#/kb/law', label: '법령·규정', icon: 'scale' },
  { group: '대화' },
  { path: '#/playground', label: '테스트 채팅', icon: 'flow' },
  { path: '#/logs', label: '현재 대화', icon: 'chat' },
  { group: '설정' },
  { path: '#/models', label: 'AI 모델', icon: 'cpu' },
  { path: '#/autorag', label: 'AutoRAG', icon: 'sliders' },
  { path: '#/updates', label: '자동 갱신', icon: 'clock' },
  { group: '연결' },
  { path: '#/kakao', label: '카카오톡', icon: 'key' },
];

const CHANNEL = { kakao: '카카오톡', web: '웹', admin: '관리자 테스트' };

let dash = null;
let viewToken = 0;

/* ---------- 인증 ---------- */

async function boot() {
  let me;
  try {
    me = await api('/api/admin/me');
  } catch (err) {
    showLogin(err.message);
    return;
  }
  if (me.admin) showShell();
  else showLogin(me.configured === false
    ? '관리자 비밀번호가 아직 설정되지 않았어요. 서버에서 dzip_admin.py --set-password 를 실행해 주세요.'
    : '');
}

function showLogin(message) {
  $('#shell').hidden = true;
  $('#login').hidden = false;
  const err = $('#login-error');
  err.hidden = !message;
  err.textContent = message || '';
  $('#password').focus();
}

$('#login-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const btn = $('#login-btn');
  btn.disabled = true;
  try {
    await api('/api/admin/login', { method: 'POST', body: { password: $('#password').value } });
    $('#password').value = '';
    showShell();
  } catch (err) {
    showLogin(err.message);
  } finally {
    btn.disabled = false;
  }
});

$('#logout').addEventListener('click', async () => {
  try { await api('/api/admin/logout', { method: 'POST', body: {} }); } catch { /* 이미 만료 */ }
  dash = null;
  showLogin('로그아웃했어요.');
});

function onAuthError(err) {
  if (err.status === 401) {
    showLogin('로그인이 만료됐어요. 다시 로그인해 주세요.');
    return true;
  }
  return false;
}

/* ---------- 레이아웃 ---------- */

function showShell() {
  $('#login').hidden = true;
  $('#shell').hidden = false;
  if (!$('#site-link .ic')) {
    $('#site-link').append(icon('out', 14));
    $('#logout').prepend(icon('logout', 16));
  }
  route();
}

function renderMenu(current) {
  $('#menu').replaceChildren(...MENU.map((m) => (m.group
    ? h('div.group', m.group)
    : h('a', { href: m.path, 'aria-current': m.path === current ? 'page' : null }, icon(m.icon, 17), m.label))));
}

async function loadDash(force = false) {
  if (dash && !force) return dash;
  dash = await api('/api/admin/dashboard');
  const g = dash.generation || {};
  const badge = $('#gen-badge');
  badge.hidden = !g.id;
  badge.classList.toggle('ok', !g.mock);
  badge.classList.toggle('warn', !!g.mock);
  badge.replaceChildren(h('i.dot'), `${g.mock ? ' 목업 데이터 ·' : ''} 색인 ${g.id} · ${g.fetchedAt || ''}`);
  badge.title = g.mock ? '서버 색인이 연결되기 전이라 fixtures/ 의 목업 데이터를 보여 주고 있어요.' : '';
  return dash;
}

const ROUTES = {
  '#/': { title: '대시보드', view: viewDashboard },
  '#/kb/notice': { title: '공고원문', view: () => viewDocs('notice') },
  '#/kb/law': { title: '법령·규정', view: () => viewDocs('law') },
  '#/playground': { title: '테스트 채팅', view: viewPlayground },
  '#/logs': { title: '현재 대화', view: viewLogs },
  '#/models': { title: 'AI 모델', view: () => viewModels(route) },
  '#/autorag': { title: 'AutoRAG 설정', view: () => viewAutorag(route) },
  '#/updates': { title: '자동 갱신', view: () => viewUpdates(route) },
  '#/kakao': { title: '카카오톡', view: viewKakao },
};

async function route() {
  if ($('#shell').hidden) return;
  const path = ROUTES[location.hash] ? location.hash : '#/';
  const r = ROUTES[path];
  renderMenu(path);
  $('#page-title').textContent = r.title;
  document.title = `${r.title} · 될집 Admin`;
  const token = ++viewToken;
  const view = $('#view');
  view.replaceChildren(h('p.empty', '불러오는 중…'));
  try {
    const node = await r.view();
    if (token === viewToken) view.replaceChildren(node);
  } catch (err) {
    if (onAuthError(err)) return;
    if (token === viewToken) view.replaceChildren(h('div.panel', h('p.empty', err.message)));
  }
}

window.addEventListener('hashchange', route);

/* ---------- 대시보드 ---------- */

async function viewDashboard() {
  const d = await loadDash(true);
  const c = d.counts || {};
  const g = d.generation || {};
  const s = d.server || {};
  const v = d.conversations || {};
  const onOff = (on) => h(`span.chip.round${on ? '.ok' : ''}`, on ? '켜짐' : '꺼짐');
  return h('div.grid',
    h('div.grid.c4',
      stat('공고원문', c.notices), stat('법령·규정', c.laws), stat('색인한 쪽', c.pages), stat('원본 파일', c.files)),
    h('div.grid.c2',
      h('section.panel',
        h('h2', '공고 색인'),
        h('p.desc', '지금 검색과 답변에 쓰는 세대입니다. 이 화면은 색인을 바꾸지 않아요.'),
        h('dl.kv',
          kv('세대', h('span.mono', g.id || '-')),
          kv('게시일 범위', `${g.start || '-'} ~ ${g.end || '-'}`),
          kv('마지막 수집', g.fetchedAt || '-')),
        h('p.note', `새 공고는 운영 PC의 ${d.appDir || 'app'} 에서 반영합니다.`),
        cmd(d.refreshCommand || 'python -B -X utf8 dzip.py refresh')),
      h('section.panel',
        h('h2', '서버'),
        h('p.desc', `시작 ${s.startedAt || '-'} · ${uptime(s.uptimeSeconds)}`),
        h('dl.kv',
          kv(h('span', '카카오톡 AI 답변', h('small', s.kakaoSol?.model || '-')), onOff(s.kakaoSol?.on)),
          kv(h('span', '웹 채팅 AI 답변', h('small', `${s.webSol?.model || '-'} · 시간당 ${num(s.webSol?.hourly)}회`)), onOff(s.webSol?.on)),
          kv(h('span', '공고 자동 갱신', h('small', '관리자 › 자동 갱신')), s.autoUpdate ? h('span.chip.round.ok', `다음 ${s.autoUpdate}`) : onOff(false)),
          kv(h('span', '카카오 스킬 호출', h('small', '서버 시작 이후')), `${num(s.skillCalls)}건`),
          kv(h('span', '웹 채팅 메시지', h('small', '서버 시작 이후')), `${num(s.webMessages)}건`)))),
    h('section.panel',
      h('h2', '현재 대화'),
      h('p.desc', '마지막 메시지 뒤 15분 동안만 서버 메모리에 남습니다. 대화 기록은 저장하지 않아요.'),
      h('div.tools', h('a.pill.md', { href: '#/logs' }, '열기')),
      h('div.counts',
        count('카카오톡', v.kakao), count('웹', v.web), count('관리자 테스트', v.admin), count('처리 중', v.busy))));
}

function stat(label, value) { return h('div.stat', h('span', label), h('b', num(value))); }
function count(label, value) { return h('div', h('span', label), h('b', num(value))); }
function kv(k, v) { return h('div', h('dt', k), h('dd', v)); }
function cmd(text) {
  return h('div.cmd', h('code', text), h('button.pill.md', { type: 'button', onclick: () => copy(text) }, '복사'));
}
function uptime(sec) {
  if (sec == null) return '-';
  if (sec < 60) return '방금 시작';
  if (sec < 3600) return `${Math.floor(sec / 60)}분째 실행 중`;
  if (sec < 86400) return `${Math.floor(sec / 3600)}시간째 실행 중`;
  return `${Math.floor(sec / 86400)}일째 실행 중`;
}

/* ---------- 공고원문 · 법령 ---------- */

async function viewDocs(category) {
  const [data] = await Promise.all([api(`/api/admin/docs?category=${category}`), loadDash()]);
  const docs = data.docs || [];
  const list = h('div.doc-rows');
  const search = h('input.input', { type: 'search', placeholder: '제목·지역·유형 검색', 'aria-label': '문서 검색' });
  const draw = () => {
    const q = search.value.trim().toLowerCase();
    const rows = docs.filter((d) => !q || [d.title, d.region, d.kind, d.id].join(' ').toLowerCase().includes(q));
    list.replaceChildren(...(rows.length ? rows.map((doc) => h('div.doc-row',
      h('div.info', h('h3', doc.title), h('div.chips', docChips(doc, { admin: true }))),
      h('div.acts', docButtons(doc)))) : [h('p.empty', '맞는 문서가 없어요.')]));
  };
  search.addEventListener('input', draw);
  draw();
  const isNotice = category === 'notice';
  return h('section.panel',
    h('h2', isNotice ? '공고원문' : '법령·규정', h('span.chip', num(docs.length))),
    h('p.desc', isNotice
      ? 'LH청약플러스·마이홈에서 수집한 공고와 첨부 공고문입니다. 공고문은 실제 PDF 쪽 단위로 색인합니다.'
      : '공고 기준일에 시행 중인 법령·행정규칙 판본입니다. 본문은 국가법령정보센터에서 확인합니다.'),
    h('div.doc-tools', search, h('span.hint', '목록은 dzip.py refresh 로 바뀝니다')),
    list);
}

/* ---------- 테스트 채팅 ---------- */

async function viewPlayground() {
  await loadDash().catch(() => {});
  const log = h('div.play-log', { role: 'log', 'aria-live': 'polite' });
  const quick = h('div.play-quick');
  const input = h('input.input', { type: 'text', placeholder: '메시지 입력', maxlength: '1000', 'aria-label': '메시지 입력' });
  const sendBtn = h('button.btn.btn-primary', { type: 'submit' }, '보내기');
  const modelSel = h('select.input.model-sel', { 'aria-label': 'AI 답변 모델' },
    h('option', { value: '' }, 'AI 모델: 웹 설정 따름'),
    h('option', { value: 'sol' }, 'AI 모델: Sol'),
    h('option', { value: 'qwen' }, 'AI 모델: Qwen'),
    h('option', { value: 'compare' }, 'AI 모델: 둘 다 비교'));
  if (dash?.server?.engineRelay) modelSel.hidden = true; // 운영 엔진 중계 중에는 엔진 모델을 따름
  let busy = false;

  const add = (who, text) => {
    log.append(who === 'me' ? h('div.pb.me', text) : h('div.pb.bot', render(text)));
    log.scrollTop = log.scrollHeight;
  };

  async function send(text, extra, silent) {
    const value = String(text || '').trim();
    if (!value || busy) return;
    busy = true;
    sendBtn.disabled = true;
    if (!silent) add('me', value);
    quick.replaceChildren();
    const wait = h('div.pb.bot.wait', '…');
    log.append(wait);
    try {
      const reply = await api('/api/admin/chat', { method: 'POST', body: { text: value, extra: extra || null, model: modelSel.value || null } });
      wait.remove();
      add('bot', reply.text);
      quick.replaceChildren(...(reply.quickReplies || []).map((q) => h('button.pill.md', {
        type: 'button', onclick: () => send(q.text || q.label, q.extra),
      }, q.label)));
    } catch (err) {
      wait.remove();
      if (!onAuthError(err)) add('bot', err.message);
    } finally {
      busy = false;
      sendBtn.disabled = false;
    }
  }

  const form = h('form.play-form', input, sendBtn);
  form.addEventListener('submit', (e) => { e.preventDefault(); const t = input.value; input.value = ''; send(t); });
  const reset = () => { log.replaceChildren(); send('처음부터', null, true); };
  send('도움말', null, true);

  return h('section.panel',
    h('h2', '카카오 채널과 같은 스킬로 대화'),
    h('p.desc', '운영 중인 스킬에 직접 묻습니다. ‘AI 답변 받기’도 카카오톡과 똑같이 동작해요. 처리 중이면 ‘답변 확인’을 눌러 결과를 받습니다.'),
    h('div.tools', modelSel, h('button.pill.md', { type: 'button', onclick: reset }, icon('refresh', 14), '처음부터')),
    h('div.play', log, quick, form));
}

/* ---------- 현재 대화 ---------- */

async function viewLogs() {
  loadDash().catch(() => {});
  const listBox = h('div.conv-list');
  const detail = h('div.detail', h('p.empty', '왼쪽에서 대화를 고르세요'));
  const countChip = h('span.chip', '0');
  let selected = null;

  async function open(user) {
    selected = user;
    [...listBox.children].forEach((n) => n.setAttribute('aria-current', String(n.dataset.user === user)));
    detail.replaceChildren(h('p.empty', '불러오는 중…'));
    try {
      const c = await api(`/api/admin/conversations?user=${encodeURIComponent(user)}`);
      const parts = [];
      if (c.selected) parts.push(h('div.pb.bot.sel', h('b', '선택한 공고'), c.selected));
      if (c.question) parts.push(h('div.pb.me', c.question));
      (c.replies || []).forEach((t) => parts.push(h('div.pb.bot', render(t))));
      if (!parts.length) parts.push(h('p.empty', '아직 답변이 없어요.'));
      detail.replaceChildren(...parts);
    } catch (err) {
      if (onAuthError(err)) return;
      detail.replaceChildren(h('p.empty', err.message));
    }
  }

  async function refresh() {
    const data = await api('/api/admin/conversations');
    const items = data.items || [];
    countChip.textContent = num(items.length);
    listBox.replaceChildren(...(items.length ? items.map((c) => h('button.conv', {
      type: 'button', 'data-user': c.user, 'aria-current': String(c.user === selected), onclick: () => open(c.user),
    },
      h('h3', c.title || '(공고 찾는 중)'),
      h('div.chips',
        h('span.chip.round', CHANNEL[c.channel] || c.channel),
        h('span.mono.doc-id', c.user),
        c.busy && h('span.chip.round.warn', '처리 중'),
        c.pages > 0 && h('span.chip.round.ok', `답변 ${c.pages}쪽`),
        h('span.t', ago(c.ageSeconds))))) : [h('p.empty', '최근 15분 안에 대화가 없어요.')]));
  }

  await refresh();
  const refreshBtn = h('button.pill.md', { type: 'button', onclick: () => refresh().catch(onAuthError) }, icon('refresh', 14), '새로 고침');
  return h('div.grid.c2.start',
    h('section.panel',
      h('h2', '대화', countChip),
      h('p.desc', '마지막 메시지 뒤 15분 동안의 상태입니다. 이용자 식별값은 줄여서 보여 줍니다.'),
      h('div.tools', refreshBtn),
      listBox),
    h('section.panel', h('h2', '내용'), detail));
}

/* ---------- 카카오톡 ---------- */

async function viewKakao() {
  const d = await loadDash();
  const k = d.kakao || {};
  const skillUrl = k.skillUrl || `${location.origin}/kakao/skill`;
  return h('div.grid',
    h('div.grid.c2',
      h('section.panel',
        h('h2', '채널 정보'),
        h('p.desc', '사이트의 QR과 ‘카카오톡 채널 추가’ 버튼이 이 채널로 연결됩니다. 값은 서버의 dzip-settings.json 에 있어요.'),
        h('dl.kv',
          kv('채널 이름', k.name || '-'),
          kv('검색용 아이디', k.searchId || '-'),
          kv('채널 주소', k.url ? h('a', { href: k.url, target: '_blank', rel: 'noopener' }, k.url) : '-'),
          kv('봇 ID', h('span.mono', k.botId || '-')))),
      h('section.panel',
        h('h2', 'QR'),
        h('p.desc', '채널 주소로 연결'),
        h('div.tools', h('a.pill.md', { href: '/api/public/qr.svg', download: 'dzip-channel-qr.svg' }, 'SVG 받기')),
        h('div.qr-box', h('img', { src: '/api/public/qr.svg', alt: '채널 QR 코드' })))),
    h('section.panel',
      h('h2', '챗봇 관리자센터 스킬 연결'),
      h('p.desc', '스킬의 URL과 Test URL에 아래 주소를 넣고, 헤더 X-Dzip-Skill-Key 에 서버 소유자가 공유한 키를 넣습니다. 키 값은 이 화면에 보이지 않아요.'),
      h('div.tools', h('a.pill.md', { href: 'https://chatbot.kakao.com/', target: '_blank', rel: 'noopener' }, '챗봇 관리자센터', icon('out', 14))),
      cmd(skillUrl),
      h('ol.steps',
        h('li', h('b', '스킬'), ' — URL과 Test URL 모두 위 주소, 헤더 이름은 X-Dzip-Skill-Key. 요청은 헤더 키와 봇 ID를 함께 검사합니다.'),
        h('li', h('b', '폴백 블록'), ' — 이 스킬을 연결하고 봇 응답은 ‘스킬데이터 사용’.'),
        h('li', h('b', '배포'), ' — 스킬이나 블록을 바꾸면 배포해야 운영 채널에 반영됩니다.'),
        h('li', h('b', '채널 1:1 채팅은 꺼 두기'), ' — 카카오비즈니스 파트너센터 › 채팅 › 채팅 설정의 ‘채팅’이 켜져 있으면 메시지가 상담함으로 가서 챗봇이 답하지 않습니다.'),
        h('li', h('b', '스킬 테스트'), ' — 요청 JSON은 기본으로 채워지는 전체 형식을 두고 utterance만 바꿉니다. 줄이면 “Invalid Json”이 나오고 서버로 가지 않아요.'))));
}

boot();
