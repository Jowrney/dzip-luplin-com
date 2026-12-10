// 될집 Dzip — 카카오톡 모양 웹 테스트 채팅 위젯
import { h, api, icon } from './common.js?v=3';

const POLL_LABEL = '답변 확인';
const POLL_LABELS = [POLL_LABEL, '분석 상태 확인']; // 목업 · 운영 엔진
const POLL_EVERY_MS = 3000;
const POLL_MAX = 40; // 3초 × 40회 = 2분

const LI = /^(?:[•▪※*–-]|[①-⑳]|\d{1,2}[.)])\s/;
const CHECK = /^(?:✅|❌|❔)/u;
const HEAD = /^\[[^\]]{1,40}\]$/;

/** 말풍선 텍스트를 줄 단위 요소로 바꿉니다. 판정 순서: head → item → check → li */
export function render(text) {
  const frag = document.createDocumentFragment();
  for (const raw of String(text || '').split('\n')) {
    const line = raw.replace(/\s+$/, '');
    let cls = 'kt-line';
    if (!line.trim()) cls = 'kt-gap';
    else if (HEAD.test(line.trim())) cls = 'kt-head';
    else if (line.startsWith('▪ ')) cls = 'kt-item';
    else if (CHECK.test(line)) cls = 'kt-check';
    else if (LI.test(line)) cls = 'kt-li';
    frag.append(h(`div.${cls}`, line || ' '));
  }
  return frag;
}

/** 대기 상태: 바로연결 버튼이 “답변 확인”(엔진은 “분석 상태 확인”) 하나뿐인 응답 */
export function isPending(reply) {
  const q = reply && reply.quickReplies;
  return Array.isArray(q) && q.length === 1 && (POLL_LABELS.includes(q[0].label) || POLL_LABELS.includes(q[0].text));
}

function newSid() {
  const a = new Uint8Array(16);
  crypto.getRandomValues(a);
  return Array.from(a, (b) => b.toString(16).padStart(2, '0')).join('');
}

function loadSid() {
  try {
    let sid = localStorage.getItem('dzip_sid');
    if (!/^[0-9a-f]{32}$/.test(sid || '')) {
      sid = newSid();
      localStorage.setItem('dzip_sid', sid);
    }
    return sid;
  } catch {
    return newSid();
  }
}

function clock(d = new Date()) {
  const hh = d.getHours();
  const mm = String(d.getMinutes()).padStart(2, '0');
  return `${hh < 12 ? '오전' : '오후'} ${hh % 12 || 12}:${mm}`;
}

/**
 * root 안에 카카오톡 모양 채팅방을 만듭니다.
 * @returns {{ send(text: string, extra?: object): void }}
 */
export function mountChat(root, { endpoint = '/api/chat/message' } = {}) {
  const sid = loadSid();
  const log = h('div.kt-log', { role: 'log', 'aria-live': 'polite' });
  const quick = h('div.kt-quick');
  const input = h('input.kt-input', { type: 'text', placeholder: '메시지 입력', maxlength: '1000', 'aria-label': '메시지 입력' });
  const sendBtn = h('button.kt-send', { type: 'submit', 'aria-label': '보내기' }, icon('arrow', 20));
  const form = h('form.kt-form', input, sendBtn);

  root.replaceChildren(h('div.kt',
    h('div.kt-top',
      h('span.kt-back', { 'aria-hidden': 'true' }, icon('back', 20)),
      h('img', { src: '/brand/dzip-mark.png', alt: '', width: 22, height: 22 }),
      h('strong', '될집'),
      h('small', '카카오톡 채널'),
      h('button.kt-reset', { type: 'button', title: '처음부터', 'aria-label': '처음부터', onclick: reset }, icon('refresh', 18))),
    log, quick, form));

  let busy = false;
  let pollTimer = null;
  let polls = 0;
  let typing = null;

  function scroll() { log.scrollTop = log.scrollHeight; }

  function addMe(text) {
    log.append(h('div.kt-row.me', h('span.kt-time', clock()), h('div.kt-bubble.me', text)));
    scroll();
  }

  function addBot(text) {
    stopTyping();
    log.append(h('div.kt-row.bot',
      h('span.kt-avatar', h('img', { src: '/brand/dzip-mark.png', alt: '' })),
      h('div.kt-col',
        h('span.kt-name', '될집'),
        h('div.kt-bubble.bot', render(text)),
        h('span.kt-time', clock()))));
    scroll();
  }

  function startTyping() {
    if (typing) return;
    typing = h('div.kt-row.bot.kt-typing-row',
      h('span.kt-avatar', h('img', { src: '/brand/dzip-mark.png', alt: '' })),
      h('div.kt-col', h('div.kt-bubble.bot.kt-typing', { 'aria-label': '답변 작성 중' }, h('i'), h('i'), h('i'))));
    log.append(typing);
    scroll();
  }

  function stopTyping() {
    if (typing) { typing.remove(); typing = null; }
  }

  function setQuick(replies) {
    quick.replaceChildren(...(replies || []).map((q) => h('button.kt-chip', {
      type: 'button',
      onclick: () => send(q.text || q.label, q.extra),
    }, q.label)));
  }

  async function post(text, extra) {
    return api(endpoint, { method: 'POST', body: { sid, text, extra: extra || null } });
  }

  function stopPoll() {
    clearTimeout(pollTimer);
    pollTimer = null;
    polls = 0;
  }

  let pollText = POLL_LABEL;

  function schedulePoll(extra) {
    if (polls >= POLL_MAX) {
      stopTyping();
      addBot(`답변이 늦어지고 있어요. 잠시 뒤 ‘${pollText}’을 눌러 주세요.`);
      setQuick([{ label: pollText, text: pollText, extra }]);
      stopPoll();
      return;
    }
    polls += 1;
    pollTimer = setTimeout(async () => {
      try {
        const reply = await post(pollText, extra);
        handle(reply, true);
      } catch (err) {
        stopTyping();
        addBot(err.message);
        stopPoll();
      }
    }, POLL_EVERY_MS);
  }

  function handle(reply, fromPoll) {
    if (isPending(reply)) {
      if (!fromPoll) addBot(reply.text);
      setQuick([]);
      startTyping();
      pollText = reply.quickReplies[0].text || reply.quickReplies[0].label;
      schedulePoll(reply.quickReplies[0].extra);
      return;
    }
    stopPoll();
    addBot(reply.text);
    setQuick(reply.quickReplies);
  }

  async function send(text, extra, { silent = false } = {}) {
    const value = String(text || '').trim();
    if (!value || busy) return;
    stopPoll();
    stopTyping();
    busy = true;
    sendBtn.disabled = true;
    if (!silent) addMe(value);
    setQuick([]);
    startTyping();
    try {
      handle(await post(value, extra), false);
    } catch (err) {
      stopTyping();
      addBot(err.message);
    } finally {
      busy = false;
      sendBtn.disabled = false;
    }
  }

  function reset() {
    stopPoll();
    log.replaceChildren();
    send('처음부터', null, { silent: true });
  }

  form.addEventListener('submit', (e) => {
    e.preventDefault();
    const text = input.value;
    input.value = '';
    send(text);
  });

  send('도움말', null, { silent: true });
  return { send: (text, extra) => send(text, extra) };
}
