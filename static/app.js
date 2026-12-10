'use strict';
const $=id=>document.getElementById(id);
function el(tag,text,cls) {const n=document.createElement(tag); if(text!==undefined)n.textContent=text; if(cls)n.className=cls;return n;}
const region='서울 부산 대구 인천 광주 대전 울산 세종 경기 강원 충북 충남 전북 전남 경북 경남 제주'.split(' ');
const fields={age:['나이 (세)'],marriage:['혼인',['미혼','기혼','이혼','사별']],income:['연봉 (만 원)'],home:['주택',['무주택','주택 보유']],residence:['거주지',region],region:['희망 지역',['전국',...region]],family:['가구원 수'],student:['재학',['재학','해당 없음']],job:['취업 상태',['취업','미취업']],applicantKind:['신청 주체',['개인','기관·법인']],registryAgeAtNotice:['공고일 등본상 만 나이'],registryAgeAtContract:['계약일 등본상 만 나이'],registryResidencePeriod:['등본상 거주 요건',['공고일부터 입주일까지 주민등록표상 국내 거주 확인','계약일 주민등록표상 국내 미거주']]};
let all=[],listed=[],listedQuestion='',selected=null,profile={},epoch=0,awaitRegion=false,latest='',timer,ready={};
let assessment={},pending=null;
async function api(url,body) {
  const r=await fetch(url,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  if(!r.ok)throw Error((await r.json()).error||'요청을 마치지 못했습니다.');
  return r.json();
}
function showError(e){bubble(e.message);}
function bubble(text,style=''){const n=el('div',text,'bubble '+style);$('feed').append(n); scrollChat();return n;}
function scrollChat(){$('feed').scrollTop=$('feed').scrollHeight;}
function action(parent,text,fn){const b=el('button',text,'topic');b.type='button';b.onclick=()=>Promise.resolve(fn()).catch(showError);parent.append(b);}
function summary(){return Object.entries(profile).map(([k,v])=>fields[k][0]+' '+v).join(' · ');}
function displayList(rows,lookup=false,original=''){
  listed=rows;listedQuestion=original;$('notices').replaceChildren();$('listname').textContent=lookup?'검색 결과 '+rows.length+'건':'수집 공고';
  rows.forEach((n,i)=>{const b=el('button',undefined,'notice'+(selected?.id===n.id?' selected':''));b.type='button';b.setAttribute('role','listitem');b.append(el('span',n.status+'  ·  '+n.region+'  ·  '+n.kind,'meta'),el('strong',(lookup?(i+1)+'. ':'')+n.title));b.onclick=()=>choose(n,i,original).catch(showError);$('notices').append(b);});
  if(!rows.length)$('notices').append(el('p','조건에 맞는 공고가 없습니다.'));
}
function sourceLinks(block,a){for(const s of (a.sources||[])){const link=el('a','출처 · '+s.label+' ↗');link.href=s.url;link.target='_blank';link.rel='noopener noreferrer';block.append(link);}}
function showAnswer(a,label){
  const n=bubble('');if(label)n.append(el('strong',label));if(a.decision==='가능'||a.decision==='불가')n.append(el('strong',a.decision));
  if(a.claims?.length){
    if(a.decision==='가능'||a.decision==='불가')n.append(el('p','개인 경로의 신청 자격'));
    for(const claim of a.claims){const section=el('p',claim.text);sourceLinks(section,claim);n.append(section);}
    const conversion=(a.text||'').split('\n').find(row=>row.startsWith('입력 연봉의 월 환산'));
    if(conversion)n.append(el('p',conversion));
  }else{n.append(document.createTextNode(a.text||a.status||''));sourceLinks(n,a);}
  if(a.followUp)n.append(el('p',a.followUp));
  if(a.searchMs!==undefined)n.append(el('small','원문 검색 '+(a.searchMs/1000).toFixed(2)+'초'));
  if(a.modelMs!==undefined)n.append(el('small',[a.model,a.effort,(a.modelMs/1000).toFixed(2)+'초',a.usage?'입력 '+a.usage.inputTokens+' · 출력 '+a.usage.outputTokens+' 토큰':'사용량 미확인'].join(' · ')));
  scrollChat();return n;
}
function showLocal(a,label){
  if(a.assessmentRank&&a.assessmentRank!==assessment.rank)assessment={rank:a.assessmentRank};
  pending=a.followUp?{pendingField:a.nextField||null,followUp:a.followUp}:null;
  const b=showAnswer(a,label),actions=el('div',undefined,'actions');b.append(actions);
  const current=epoch;
  for(const choice of a.choices||[])action(actions,choice,()=>{if(current===epoch)return ask(choice);});
  action(actions,'심층 답변 받기',()=>{if(current===epoch)$('aiDialog').showModal();});
  return b;
}
async function search(q,recommend=false,chat=false,original=''){
  const e=++epoch;$('query').value=q;$('listname').textContent='공고를 찾고 있습니다…';
  const data=await api('/api/search',{query:q,profile,recommend});
  if(e!==epoch)return;displayList(data.results,true,original);
  if(chat){
    const n=bubble(data.results.length?'번호를 선택하면 해당 공고의 조건과 일정을 확인할 수 있어요.':'조건에 맞는 공고를 찾지 못했습니다.');
    data.results.slice(0,3).forEach((v,i)=>action(n,(i+1)+'번 공고 · '+v.title,()=>choose(v,i,original)));scrollChat();
  }
}
async function choose(n,i,original=''){
  const e=++epoch;selected=n;assessment={};pending=null;latest=original||'이 공고의 신청 자격을 확인해 주세요.';awaitRegion=false;
  $('feed').replaceChildren();$('chatTitle').textContent=n.title;$('chatSub').textContent=n.region+' · '+n.kind+' · '+n.status;
  displayList(listed,true);
  const b=bubble((i+1)+'번 공고를 선택했습니다.'+(summary()?'\n내 조건 · '+summary():''));
  const actions=el('div',undefined,'actions');b.append(actions);
  for(const q of ['청약 접수 일정과 신청 방법은?','온라인 서류제출은 언제예요?','신청 자격을 확인해 주세요.'])action(actions,q,()=>ask(q));
  const a=await api('/api/answer',{id:n.id,question:'청약 접수 일정과 신청 방법은?',profile});
  if(e!==epoch)return;showAnswer(a,'접수 안내');
  if(original||Object.keys(profile).length){const v=await api('/api/answer',{id:n.id,question:latest,profile});if(e!==epoch)return;showLocal(v,original||undefined);}
  $('chatTitle').scrollIntoView({block:'nearest'});
}
async function ask(q){
  if(!q.trim())return;touch();
  if(q==='처음부터'){reset();return;}
  if(q==='다른 공고 찾기'){selected=null;assessment={};pending=null;await search(profile.region||'임대주택',true,true);return;}
  const choice=q.match(/^([1-9])번\s*공고$/);if(choice&&listed[Number(choice[1])-1])return choose(listed[Number(choice[1])-1],Number(choice[1])-1,listedQuestion);
  const w=$('welcome');if(w)w.remove();bubble(q,'user');$('question').value='';
  const e=++epoch;const p=await api('/api/profile',{question:q,profile:{...profile,...assessment},...pending});if(e!==epoch)return;profile=p.profile;assessment=p.assessment||{};
  if(awaitRegion||q.includes('추천')||(!selected&&Object.keys(profile).length&&!p.asksQuestion)){
    if(!profile.region){awaitRegion=true;const b=bubble('어느 지역의 공고를 원하세요?');action(b,'어디든',()=>ask('어디든'));return;}
    awaitRegion=false;selected=null;assessment={};pending=null;return search(profile.region+' '+(profile.age>=19&&profile.age<=39?'청년 ':'')+'임대주택',true,true);
  }
  if(!selected)return search(q,false,true,p.asksQuestion?q:'');
  if(p.shortReply&&!p.answered&&!p.factsStated){bubble(pending?.followUp||'어떤 조건인지 항목과 함께 알려주세요.');return;}
  // A profile reply continues eligibility; its literal answer is never used as a notice-search query.
  latest=p.answered||p.factsStated?'이 공고의 신청 자격을 확인해 주세요.':q;
  const wait=bubble('공고 원문에서 확인하고 있습니다…');
  try{const a=await api('/api/answer',{id:selected.id,question:latest,profile:{...profile,...assessment}});if(e!==epoch)return;
    showLocal(a,p.answered?'말씀하신 조건을 반영했어요.':undefined);scrollChat();
  }finally{wait.remove();}
}
function reset(){epoch++;clearTimeout(timer);profile={};assessment={};pending=null;selected=null;latest='';awaitRegion=false;$('query').value='';$('question').value='';
  $('chatTitle').textContent='공고 상담';$('chatSub').textContent='공고문과 적용 법령을 함께 확인합니다';$('feed').replaceChildren(welcomeClone());displayList(all);}
const initial=$('welcome').cloneNode(true);
function welcomeClone(){const w=initial.cloneNode(true);w.querySelector('button').onclick=()=>ask('36세 미혼, 서울에 살고 있어요. 지역 관계없이 추천해 주세요.').catch(showError);return w;}
function touch(){clearTimeout(timer);timer=setTimeout(reset,900000);}
document.addEventListener('click',touch);document.addEventListener('input',touch);
$('fresh').onclick=reset;$('showall').onclick=()=>{++epoch;displayList(all);$('query').value='';};
$('find').onsubmit=e=>{e.preventDefault();if($('query').value.trim())search($('query').value.trim()).catch(showError);};
document.querySelectorAll('[data-query]').forEach(b=>b.onclick=()=>search(b.dataset.query).catch(showError));
$('ask').onsubmit=e=>{e.preventDefault();ask($('question').value).catch(showError);};
$('question').onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();$('ask').requestSubmit();}};
$('profileBtn').onclick=()=>{$('fields').replaceChildren();for(const [key,[title,opts]] of Object.entries(fields)){
  const l=el('label',title);const f=el(opts?'select':'input');f.name=key;
  if(opts){for(const o of ['',...opts]){const n=el('option',o||'미입력');n.value=o;f.append(n);}}else{f.type='number';f.min=0;f.max={family:30,income:9999999}[key]??119;}
  f.value=profile[key]??'';l.append(f);$('fields').append(l);
}$('profileDialog').showModal();};
$('xProfile').onclick=()=>$('profileDialog').close();$('edit').onsubmit=e=>{e.preventDefault();profile={};assessment={};pending=null;for(const [k,v] of new FormData($('edit')))if(v)profile[k]=fields[k][1]?v:Number(v);++epoch;$('profileDialog').close();bubble('내 조건 · '+(summary()||'미입력'));};
$('cancelAI').onclick=()=>$('aiDialog').close();
$('consent').onsubmit=async e=>{
 e.preventDefault();$('aiDialog').close();if(!selected)return;
 const v=++epoch;const loading=bubble('공개 근거를 준비하고 있습니다…');const start=performance.now();
 try{const r=await fetch('/api/deep',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:selected.id,question:latest,profile:{...profile,...assessment},consent:true,model:$('model').value})});
 if(!r.ok)throw Error((await r.json()).error);const reader=r.body.pipeThrough(new TextDecoderStream()).getReader();let part='';
 for(;;){const {done,value}=await reader.read();if(done)break;if(v!==epoch){await reader.cancel();break;}part+=value;const lines=part.split('\n');part=lines.pop();
 for(const l of lines.filter(Boolean)){const msg=JSON.parse(l);if(msg.event==='evidence'){showAnswer(msg.answer,'먼저 확인한 원문');loading.textContent='모델이 심층 답변을 작성하고 있습니다…';}
 else if(msg.event==='result'){for(const m of msg.models)showAnswer(m,(m.model||'모델')+' · '+m.status);bubble('전체 응답 '+((performance.now()-start)/1000).toFixed(2)+'초');}
 else if(msg.event==='error')throw Error(msg.message);}}}catch(err){if(v===epoch)showError(err);}finally{loading.remove();}
};
(async()=>{
  const [data,h]=await Promise.all([api('/api/catalog'),api('/health')]);all=data.notices;ready=h;
  const [y,m,d]=data.collected.split('-').map(Number);
  $('collected').textContent=y+'년 '+m+'월 '+d+'일 수집 자료 기준';
  $('count').textContent=all.length+'건';
  for(const opt of $('model').options)if(opt.value!=='sol'&&!h.qwen)opt.disabled=true;
  reset();
})().catch(showError);
