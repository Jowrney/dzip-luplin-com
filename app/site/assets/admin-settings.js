// 될집 Dzip — 관리자 설정 화면: AI 모델 · AutoRAG · 자동 갱신
import { h, api, num, copy, toast } from './common.js?v=3';

const MODE_LABEL = { sol: 'Sol', qwen: 'Qwen', compare: '둘 다 비교', off: '끄기' };

/* ---------- 작은 폼 부품 ---------- */

function field(label, control, hint) {
  return h('div.f', h('span.f-label', label), control, hint && h('small.f-hint', hint));
}

function seg(name, options, value, onchange) {
  const box = h('div.seg', { role: 'radiogroup' });
  for (const [val, label] of options) {
    const input = h('input', { type: 'radio', name, value: val, checked: val === value });
    input.addEventListener('change', () => onchange && onchange(val));
    box.append(h('label', input, h('span', label)));
  }
  box.value = () => box.querySelector('input:checked')?.value;
  return box;
}

function toggle(checked, label) {
  const input = h('input', { type: 'checkbox', checked: !!checked });
  const node = h('label.switch', input, h('i'), h('span', label));
  node.input = input;
  return node;
}

const numInput = (value, min, max, step = 1) => h('input.input.num', { type: 'number', value, min, max, step });
const select = (options, value) => h('select.input', ...options.map((o) => h('option', { value: o, selected: o === value }, o)));

async function save(path, body, button) {
  button.disabled = true;
  try {
    const data = await api(path, { method: 'POST', body });
    toast('저장했어요');
    return data;
  } catch (err) {
    toast(err.message);
    throw err;
  } finally {
    button.disabled = false;
  }
}

/* ---------- AI 모델 ---------- */

export async function viewModels(rerender) {
  const cfg = await api('/api/admin/settings');
  const { sol, qwen } = cfg.llm.providers;
  const ch = cfg.llm.channels;
  const modes = cfg.options.channelModes.map((m) => [m, MODE_LABEL[m]]);

  const kakao = seg('ch-kakao', modes, ch.kakao);
  const web = seg('ch-web', modes, ch.web);
  const saveCh = h('button.btn.btn-primary.sm', { type: 'button' }, '저장');
  saveCh.onclick = () => save('/api/admin/settings/llm', { channels: { kakao: kakao.value(), web: web.value() } }, saveCh).then(rerender, () => {});

  const effort = select(['low', 'medium', 'high'], sol.effort);
  const saveSol = h('button.btn.btn-primary.sm', { type: 'button' }, '저장');
  saveSol.onclick = () => save('/api/admin/settings/llm', { providers: { sol: { effort: effort.value } } }, saveSol).then(rerender, () => {});

  const base = h('input.input', { type: 'url', value: qwen.baseUrl, placeholder: 'https://…/compatible-mode/v1', spellcheck: 'false' });
  const key = h('input.input', { type: 'password', autocomplete: 'off', placeholder: qwen.apiKeySet ? `저장됨 ${qwen.apiKey} · 바꿀 때만 입력` : 'sk-…', spellcheck: 'false' });
  const modelList = h('datalist', { id: 'qwen-models' }, ...cfg.options.qwenModels.map((m) => h('option', { value: m })));
  const model = h('input.input', { type: 'text', value: qwen.model, list: 'qwen-models', spellcheck: 'false' });
  const thinking = toggle(qwen.thinking, '생각 모드(enable_thinking) — 느리지만 깊게 답함');
  const temp = numInput(qwen.temperature, 0, 2, 0.1);
  const maxTok = numInput(qwen.maxTokens, 64, 8192, 64);
  const timeout = numInput(qwen.timeout, 5, 300, 5);
  const budget = numInput(qwen.budgetUsd, 0, 100000, 1);
  const result = h('div.test-result', { hidden: true });

  const saveQ = h('button.btn.btn-primary.sm', { type: 'button' }, '저장');
  saveQ.onclick = () => save('/api/admin/settings/llm', {
    providers: { qwen: {
      baseUrl: base.value, apiKey: key.value, model: model.value.trim(), thinking: thinking.input.checked,
      temperature: Number(temp.value), maxTokens: Number(maxTok.value), timeout: Number(timeout.value), budgetUsd: Number(budget.value),
    } },
  }, saveQ).then(rerender, () => {});
  const clearKey = h('button.pill.md', { type: 'button', disabled: !qwen.apiKeySet }, '키 삭제');
  clearKey.onclick = () => {
    if (!confirm('저장된 Qwen API 키를 지울까요?')) return;
    save('/api/admin/settings/llm', { providers: { qwen: { clearKey: true } } }, clearKey).then(rerender, () => {});
  };
  const test = h('button.pill.md', { type: 'button', disabled: !qwen.apiKeySet }, '연결 확인');
  test.onclick = async () => {
    test.disabled = true;
    result.hidden = false;
    result.className = 'test-result';
    result.textContent = '짧은 요청 1회를 보내는 중…';
    try {
      const r = await api('/api/admin/llm/test', { method: 'POST', body: {} });
      result.classList.add(r.ok ? 'ok' : 'bad');
      result.textContent = r.ok
        ? `연결됨 · ${r.model} · ${r.seconds}초 · 입력 ${num(r.inputTokens)} / 출력 ${num(r.outputTokens)} 토큰 · “${r.text}”`
        : `실패 · ${r.error}`;
    } catch (err) {
      result.classList.add('bad');
      result.textContent = err.message;
    } finally {
      test.disabled = false;
    }
  };

  return h('div.grid',
    h('section.panel',
      h('h2', '채널별 응답 모델'),
      h('p.desc', '‘AI 답변 받기’를 누르면 고른 모델이 공고문 근거로 답합니다. ‘둘 다 비교’는 두 모델의 답을 한 번에 보여 주고, 각 모델 요금이 따로 나갑니다.'),
      cfg.engineRelay && h('p.warn-note', '지금은 카카오톡과 웹 채팅이 운영 상담 엔진에 연결돼 있어요. 두 채널의 ‘AI 답변 받기’는 엔진 설정(Sol)을 따르고, 여기서 고른 값은 엔진이 Qwen 선택을 지원하면 적용됩니다. Qwen 키와 연결 확인은 지금도 쓸 수 있어요.'),
      h('div.rows',
        h('div.row', h('div', h('b', '카카오톡 채널'), h('small', '카카오 스킬 응답')), kakao),
        h('div.row', h('div', h('b', '웹 · 테스트 채팅'), h('small', '사이트 채팅과 관리자 테스트 채팅')), web)),
      h('div.actions', saveCh)),
    h('div.grid.c2.start',
      h('section.panel',
        h('h2', 'Sol', h('span.chip.round', sol.model)),
        h('p.desc', '운영 PC에서 Hermes·Codex(ChatGPT 로그인) 세션으로 호출합니다. 운영 서버를 DZIP_ENABLE_SOL=1 로 켜야 쓸 수 있어요. 키를 따로 넣지 않습니다.'),
        h('div.form', field('추론 강도', effort, '상담 서버 models.py 기본값은 high')),
        h('div.actions', saveSol)),
      h('section.panel',
        h('h2', 'Qwen', h('span.chip.round.accent', '대회 제공'), qwen.apiKeySet ? h('span.chip.round.ok', '키 저장됨') : h('span.chip.round.warn', '키 없음')),
        h('p.desc', 'OpenAI 호환(compatible-mode) 엔드포인트로 호출합니다. 키는 서버의 private/runtime.json 에만 저장되고 화면에는 끝 4자리만 보여요.'),
        h('p.warn-note', `유료 키예요. 사용 한도 US$ ${num(qwen.budgetUsd)}를 다 쓰면 키가 멈춥니다. 웹 AI 답변은 시간당 요청 수를 제한합니다.`),
        h('div.form',
          field('Base URL', base),
          field('API 키', key, '비워 두고 저장하면 기존 키를 그대로 둡니다'),
          field('모델', h('div', model, modelList), '목록에 없으면 직접 입력'),
          thinking,
          h('div.form-row', field('temperature', temp), field('최대 출력 토큰', maxTok), field('제한 시간(초)', timeout), field('한도(US$)', budget))),
        result,
        h('div.actions', clearKey, test, saveQ))));
}

/* ---------- AutoRAG ---------- */

export async function viewAutorag(rerender) {
  const cfg = await api('/api/admin/settings');
  const a = cfg.autorag;
  const o = cfg.options;
  const r = a.retrieval;

  const rrfBox = h('div');
  const ccBox = h('div');
  const hybridBox = h('div.form-row');
  const showHybrid = (mode, method) => {
    hybridBox.hidden = mode !== 'hybrid';
    rrfBox.hidden = method !== 'rrf';
    ccBox.hidden = method !== 'cc';
  };
  let mode = r.mode;
  let method = r.hybridMethod;
  const modeSeg = seg('rt-mode', [['hybrid', '하이브리드'], ['bm25', 'BM25'], ['vector', '벡터']], r.mode, (v) => { mode = v; showHybrid(mode, method); });
  const methodSeg = seg('rt-method', [['rrf', 'RRF'], ['cc', 'Convex(CC)']], r.hybridMethod, (v) => { method = v; showHybrid(mode, method); });
  const topK = numInput(r.topK, 1, 50);
  const rrfK = numInput(r.rrfK, 1, 200);
  const weightOut = h('output', r.weight.toFixed(2));
  const weight = h('input.range', { type: 'range', min: 0, max: 1, step: 0.05, value: r.weight });
  weight.addEventListener('input', () => { weightOut.textContent = Number(weight.value).toFixed(2); });
  const tokenizer = select(o.tokenizers, r.bm25Tokenizer);
  rrfBox.append(field('RRF k', rrfK, '클수록 순위 차이를 덜 반영'));
  ccBox.append(field(h('span', '의미 검색 가중치 ', weightOut), weight, '0 = BM25만, 1 = 벡터만'));
  hybridBox.append(field('결합 방식', methodSeg), rrfBox, ccBox);
  showHybrid(mode, method);

  const rr = a.rerank;
  const rrOn = toggle(rr.enabled, '리랭커 사용');
  const rrModule = select(o.rerankers, rr.module);
  const rrTop = numInput(rr.topK, 1, 20);

  const p = a.prompt;
  const tpl = h('textarea.input.tpl', { rows: 8, spellcheck: 'false' }, p.template);
  const ctxPages = numInput(p.contextPages, 1, 30);
  const ctxChars = numInput(p.contextChars, 1000, 60000, 500);

  const g = a.generator;
  const gTemp = numInput(g.temperature, 0, 2, 0.1);
  const gMax = numInput(g.maxTokens, 64, 8192, 64);

  const checks = (all, picked) => {
    const box = h('div.checks');
    for (const m of all) box.append(h('label', h('input', { type: 'checkbox', value: m, checked: picked.includes(m) }), h('span', m)));
    box.value = () => [...box.querySelectorAll('input:checked')].map((i) => i.value);
    return box;
  };
  const rMetrics = checks(o.retrievalMetrics, a.evaluation.retrievalMetrics);
  const gMetrics = checks(o.generationMetrics, a.evaluation.generationMetrics);

  const yamlBox = h('pre.yaml', '불러오는 중…');
  const loadYaml = () => api('/api/admin/autorag/yaml').then((d) => { yamlBox.textContent = d.yaml; });
  loadYaml();

  const saveBtn = h('button.btn.btn-primary.sm', { type: 'button' }, '전체 저장');
  saveBtn.onclick = () => save('/api/admin/settings/autorag', {
    retrieval: { mode, hybridMethod: method, topK: Number(topK.value), rrfK: Number(rrfK.value), weight: Number(weight.value), bm25Tokenizer: tokenizer.value },
    rerank: { enabled: rrOn.input.checked, module: rrModule.value, topK: Number(rrTop.value) },
    prompt: { template: tpl.value, contextPages: Number(ctxPages.value), contextChars: Number(ctxChars.value) },
    generator: { temperature: Number(gTemp.value), maxTokens: Number(gMax.value) },
    evaluation: { retrievalMetrics: rMetrics.value(), generationMetrics: gMetrics.value() },
  }, saveBtn).then(rerender, () => {});

  const download = h('button.pill.md', { type: 'button' }, 'YAML 받기');
  download.onclick = () => {
    const url = URL.createObjectURL(new Blob([yamlBox.textContent], { type: 'text/yaml' }));
    const link = h('a', { href: url, download: 'dzip-autorag.yaml' });
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  return h('div.grid',
    h('section.panel.lead',
      h('div',
        h('h2', 'AutoRAG 파이프라인'),
        h('p.desc', '검색 → 리랭크 → 프롬프트 → 생성 단계를 조정합니다. 저장하면 웹 AI 답변(Qwen)의 컨텍스트·프롬프트·생성 값에 바로 쓰이고, 아래 평가 config에도 반영돼요. 운영 상담 서버(worker.mjs)의 색인 검색은 색인 지문이 맞아야 하므로 기존 하이브리드 top-14를 그대로 씁니다.')),
      h('div.actions', saveBtn)),
    h('div.grid.c2.start',
      h('section.panel',
        h('h2', h('span.step', '1'), '검색 (Retrieval)'),
        h('div.form',
          field('검색 방식', modeSeg),
          h('div.form-row', field('top-k', topK), field('BM25 토크나이저', tokenizer)),
          hybridBox,
          field('임베딩', h('input.input', { type: 'text', value: `${r.embedding} · ${r.dimension}차원`, readonly: true }), '색인을 만들 때 정해져서 여기서 바꾸지 않아요'))),
      h('section.panel',
        h('h2', h('span.step', '2'), '리랭크 (Passage reranker)'),
        h('div.form', rrOn, h('div.form-row', field('모듈', rrModule), field('남길 개수', rrTop))),
        h('h2.sub', h('span.step', '4'), '생성 (Generator)'),
        h('div.form', h('div.form-row', field('temperature', gTemp), field('최대 출력 토큰', gMax))))),
    h('section.panel',
      h('h2', h('span.step', '3'), '프롬프트 (Prompt maker · fstring)'),
      h('p.desc', '{retrieved_contents} 자리에 공고문 쪽이 [1], [2]… 번호와 함께 들어가고, {query}에 질문이 들어갑니다.'),
      h('div.form', tpl, h('div.form-row', field('넣을 최대 쪽 수', ctxPages), field('최대 글자 수', ctxChars)))),
    h('div.grid.c2.start',
      h('section.panel',
        h('h2', '평가 지표'),
        h('p.desc', '평가 config의 strategy.metrics에 들어갑니다.'),
        h('div.form', field('검색', rMetrics), field('생성', gMetrics))),
      h('section.panel',
        h('h2', '평가 config (YAML)'),
        h('p.desc', '저장한 값으로 만든 AutoRAG 0.3 config예요. 받아서 uv run autorag evaluate --config … 로 실행합니다. 키는 ${QWEN_API_KEY} 환경 변수로만 들어가요.'),
        h('div.tools', h('button.pill.md', { type: 'button', onclick: () => copy(yamlBox.textContent) }, '복사'), download),
        yamlBox)));
}

/* ---------- 자동 갱신 ---------- */

export async function viewUpdates(rerender) {
  const [cfg, st] = await Promise.all([api('/api/admin/settings'), api('/api/admin/updates')]);
  const u = cfg.updates;

  const enabled = toggle(u.enabled, '매일 자동으로 공고·법령 갱신');
  const time = h('input.input.num', { type: 'time', value: u.time, step: 60 });
  const days = numInput(u.lookbackDays, 1, 60);
  const mode = seg('up-mode', [['refresh', '수집·색인 갱신'], ['check', '접속 점검만']], u.mode);
  const root = h('input.input', { type: 'text', value: u.dataRoot, placeholder: '예: D:\\Dzip\\DzipDataDev (비우면 DZIP_DATA_ROOT)', spellcheck: 'false' });
  const handoff = h('input.input', { type: 'text', value: u.handoff, placeholder: '비우면 update.py 기본 위치', spellcheck: 'false' });
  const portal = h('input.input', { type: 'password', autocomplete: 'off', placeholder: u.dataGoKrKeySet ? `저장됨 ${u.dataGoKrKey} · 바꿀 때만 입력` : 'Decoding 키', spellcheck: 'false' });
  const oc = h('input.input', { type: 'password', autocomplete: 'off', placeholder: u.lawOcSet ? `저장됨 ${u.lawOc} · 바꿀 때만 입력` : '법령 OC', spellcheck: 'false' });

  const saveBtn = h('button.btn.btn-primary.sm', { type: 'button' }, '저장');
  saveBtn.onclick = () => save('/api/admin/settings/updates', {
    enabled: enabled.input.checked, time: time.value, lookbackDays: Number(days.value), mode: mode.value(),
    dataRoot: root.value, handoff: handoff.value, dataGoKrKey: portal.value, lawOc: oc.value,
  }, saveBtn).then(rerender, () => {});

  const runBtn = h('button.pill.md', { type: 'button', disabled: !!st.running || !st.updateScript }, '지금 실행');
  runBtn.onclick = async () => {
    if (!confirm('지금 갱신을 실행할까요? 공공 API를 호출하고, 검증을 통과하면 새 세대로 바뀝니다.')) return;
    runBtn.disabled = true;
    try {
      const r = await api('/api/admin/updates/run', { method: 'POST', body: {} });
      toast(r.message);
    } catch (err) {
      toast(err.message);
    }
    rerender();
  };

  const history = (st.history || []).map((x) => h('details.run',
    h('summary',
      h(`span.chip.round.${x.ok ? 'ok' : 'bad'}`, x.ok ? '성공' : '실패'),
      h('b', x.startedAt),
      h('span.muted', `${x.trigger === 'schedule' ? '예약' : '수동'} · ${x.mode === 'check' ? '점검' : '갱신'} · ${x.since} ~ ${x.until} · ${x.seconds}초`)),
    h('pre.yaml', x.output || '(출력 없음)')));

  return h('div.grid.c2.start',
    h('section.panel',
      h('h2', '매일 자동 갱신', u.enabled ? h('span.chip.round.ok', '켜짐') : h('span.chip.round', '꺼짐')),
      h('p.desc', '정한 시각(한국 시간)에 LH·마이홈 공고와 법령 3종을 update.py로 수집합니다. 검증을 모두 통과해야 active.json이 새 세대로 바뀌고, 실패하면 지금 세대를 그대로 씁니다.'),
      h('div.form',
        enabled,
        h('div.form-row', field('실행 시각', time), field('최근 며칠치', days, '오늘 기준 수집 기간')),
        field('방식', mode),
        field('데이터 루트 (--data-root)', root),
        field('인계 ZIP (--handoff)', handoff),
        h('div.form-row', field('공공데이터포털 키', portal), field('국가법령정보 OC', oc)),
        h('small.f-hint', '키는 서버의 private/runtime.json 에만 저장하고, 갱신 프로세스 환경 변수로만 넘깁니다.')),
      h('div.actions', saveBtn)),
    h('section.panel',
      h('h2', '실행 기록'),
      h('p.desc', st.running
        ? `실행 중 · ${st.running.startedAt} 시작 (${st.running.since} ~ ${st.running.until})`
        : (st.next ? `다음 실행 ${st.next}` : '자동 갱신이 꺼져 있어요.')),
      !st.updateScript && h('p.warn-note', '이 서버 폴더에 update.py가 없어 실행할 수 없어요.'),
      h('div.tools', h('button.pill.md', { type: 'button', onclick: rerender }, '새로 고침'), runBtn),
      h('div.runs', history.length ? history : h('p.empty', '아직 실행 기록이 없어요.'))));
}
