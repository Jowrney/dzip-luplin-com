// 될집 Dzip — 공개 사이트
import { $, $$, h, api, num, docButtons, docChips } from './common.js?v=3';
import { mountChat } from './chat.js?v=6';

const FLOW = [
  { title: '말하듯 보내기', body: '지역·나이·소득을 말하거나, 궁금한 공고 이름을 보내요' },
  { title: '공고 고르기', body: '후보 중 하나를 고르면 그 공고문만 기준으로 답해요' },
  { title: '신청 요건 확인', body: '연령·혼인·주택·소득·자산을 공고 기준과 하나씩 비교해요', marks: ['✅', '❌', '❔'] },
  { title: '근거와 함께 답변', body: '접수 일정·서류는 공고문 구절과 쪽수로 답하고, 원하면 AI가 정리해요' },
];

const FEATURES = [
  { title: '쪽수로 확인하는 답', body: '“공고문 3쪽”처럼 근거 위치를 알려 드려요. 아래 데이터 출처에서 같은 쪽을 바로 열어 볼 수 있어요.' },
  { title: '고른 공고만 기준으로', body: '이름이 비슷한 공고가 섞이지 않도록, 고른 공고의 공고문 안에서만 근거를 찾아요.' },
  { title: '공고일 기준 법령', body: '정정공고라도 처음 공고한 날 시행 중이던 법령 판본으로 조항을 인용해요.' },
  { title: '원본 그대로 공개', body: 'LH·마이홈이 올린 공고문 파일과 내려받은 주소를 그대로 보관하고, 누구나 열어 볼 수 있게 공개해요.' },
];

let overview = null;
let tab = 'notice';

function renderFlow() {
  $('#flow').replaceChildren(...FLOW.map((step, i) => h('li',
    h('span.n', i + 1),
    h('h3', step.title),
    h('p', step.body),
    step.marks && h('div.marks', { 'aria-hidden': 'true' }, step.marks.map((m) => h('span', m))))));
  $('#features').replaceChildren(...FEATURES.map((f) => h('div', h('h3', f.title), h('p', f.body))));
}

function applyKakao(kakao) {
  if (!kakao || !kakao.url) return;
  $$('[data-kakao]').forEach((a) => { a.href = kakao.url; });
  $$('[data-kakao-url]').forEach((n) => { n.textContent = kakao.url; });
  if (kakao.name) $$('[data-kakao-name]').forEach((n) => { n.textContent = `${kakao.name} 카카오톡 채널`; });
  if (kakao.searchId) $$('[data-kakao-search]').forEach((n) => { n.textContent = kakao.searchId; });
}

function renderCounts(counts) {
  for (const [key, value] of Object.entries(counts || {})) {
    $$(`[data-count="${key}"]`).forEach((n) => { n.textContent = num(value); });
  }
}

function renderDocs() {
  const grid = $('#doc-grid');
  if (!overview) return;
  const docs = overview.docs.filter((d) => d.category === tab);
  const p = overview.period || {};
  $('#doc-meta').textContent = tab === 'notice'
    ? `공고문 ${num(docs.length)}건 · 게시일 ${p.start || '-'} ~ ${p.end || '-'} · 마지막 수집 ${p.fetchedAt || '-'}`
    : `법령·규정 ${num(docs.length)}건 · 공고 기준일에 시행 중인 판본`;
  if (!docs.length) {
    grid.replaceChildren(h('p.empty', '아직 수록한 문서가 없어요.'));
    return;
  }
  grid.replaceChildren(...docs.map((doc) => h('article.doc-card',
    h('h3', doc.title),
    h('div.chips', docChips(doc)),
    h('div.acts', docButtons(doc)))));
}

function bindTabs() {
  $$('.tabs [data-tab]').forEach((btn) => btn.addEventListener('click', () => {
    tab = btn.dataset.tab;
    $$('.tabs [data-tab]').forEach((b) => b.setAttribute('aria-selected', String(b === btn)));
    renderDocs();
  }));
}

async function load() {
  try {
    overview = await api('/api/public/overview');
  } catch (err) {
    $('#doc-meta').textContent = `목록을 불러오지 못했어요. ${err.message}`;
    return;
  }
  renderCounts(overview.counts);
  applyKakao(overview.kakao);
  if (overview.chat && overview.chat.aiAnswers) {
    $('#try-note').textContent = '‘AI 답변 받기’는 시간당 이용 횟수가 정해져 있어요. 많을 때는 카카오톡 채널을 이용해 주세요.';
  }
  renderDocs();
}

function init() {
  renderFlow();
  bindTabs();
  const chat = mountChat($('#chat'));
  $$('#try-ex [data-say]').forEach((btn) => btn.addEventListener('click', () => {
    chat.send(btn.dataset.say);
    if (window.matchMedia('(max-width: 980px)').matches) $('#chat').scrollIntoView({ behavior: 'smooth', block: 'center' });
  }));
  load();
}

init();
