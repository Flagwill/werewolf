'use strict';

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];
const escapeHtml = (value) => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const roleNames = {wolf:'狼人', seer:'预言家', villager:'村民'};
const actionNames = {kill:'夜间提名', inspect:'秘密查验', speak:'公开发言', vote:'秘密投票', night:'夜晚行动', finished:'对局结束'};
const phaseNames = {night:'夜晚行动', discussion:'白天讨论', defense:'平票辩护', vote:'放逐投票', finished:'终局揭晓'};
const winnerNames = {good:'好人阵营获胜', wolf:'狼人阵营获胜', draw:'平局'};
const state = {game:null, perspective:'public', tab:'events', day:'all', source:'games', replayTimer:null, replayFetching:false, pending:false};
const reviewState = {id:null, data:null, loading:false, requested:false, lastPoll:0};
const initialPlayers = [{id:1,name:'林序',style:'逻辑派'}, {id:2,name:'沈雾',style:'博弈派'}, {id:3,name:'陆白',style:'直觉派'}, {id:4,name:'许星',style:'谨慎派'}, {id:5,name:'江野',style:'激进派'}, {id:6,name:'苏青',style:'协调派'}];

async function api(path, data) {
  const response = await fetch(path, data === undefined ? {} : {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)});
  const value = await response.json();
  if (!response.ok) throw new Error(value.error || '请求失败，请稍后重试。');
  return value;
}

let toastTimer;
function toast(message) {
  $('#toast').textContent = message; $('#toast').hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { $('#toast').hidden = true; }, 4500);
}

function showSetup() {
  if (state.game?.busy || state.game?.auto) { toast('请先暂停并等待当前行动完成，再创建新对局。'); return; }
  $('#setup-error').textContent = ''; $('#setup-dialog').showModal();
}

function renderPlayers() {
  const game = state.game;
  $('#players').innerHTML = (game?.players || initialPlayers).map(p => {
    const dead = p.alive === false;
    const active = game && !game.winner && game.next_actor === p.id;
    const label = game ? (p.role ? roleNames[p.role] : '身份未公开') : p.style;
    return `<button class="player ${dead?'eliminated':''} ${active?'active-player':''} ${escapeHtml(p.role || '')}" data-player="${p.id}" data-status="${game?.busy?'行动中':game?.next_action==='speak'?'待发言':'待行动'}" aria-label="${p.id}号 ${escapeHtml(p.name)}，${escapeHtml(label)}，${dead?'已出局':'存活'}" title="切换到此玩家视角"><span class="seat">0${p.id}</span><div class="avatar">${escapeHtml(p.name.slice(-1))}</div><div class="player-name">${escapeHtml(p.name)}</div><div class="player-role">${escapeHtml(label)}${dead?' · 出局':''}</div></button>`;
  }).join('');
}

function render() {
  const game = state.game;
  renderPlayers();
  if (!game) return;
  const finished = Boolean(game.winner);
  const replay = state.source === 'archives';
  $('#game-status').textContent = replay ? '档案回放' : finished ? '对局结束' : game.auto ? '自动对局中' : game.busy ? '生成行动中' : '对局进行中';
  $('#game-id').textContent = `NO. ${game.id.slice(0,6).toUpperCase()}`;
  $('#alive-count').textContent = `${game.players.filter(p=>p.alive).length} / 6`;
  $('#seed-label').textContent = game.seed;
  const effort=game.generation?.reasoning_effort?.toUpperCase();
  $('#source-badge').textContent = game.provider === 'demo' ? '离线演示 · 非大模型' : `真实模型 · ${game.model.split('/').pop()}${effort?' · '+effort:''}`;
  $('#phase-title').textContent = finished ? (game.winner==='draw'?'迷雾未散':game.winner==='good'?'黎明已至':'长夜无声') : `第${game.day}${game.phase==='night'?'夜':'天'} · ${phaseNames[game.phase].slice(0,2)}`;
  $('#phase-subtitle').textContent = finished ? winnerNames[game.winner] : game.phase === 'night' ? '狼人悄声密谋，预言家寻找真相。' : game.phase==='defense'?'平票候选人PK · 这次轮到你说服大家。':game.phase === 'vote' ? (game.runoff?'候选人辩护结束，正在秘密复投。':'每一张选票，都将改变局势。') : `第 ${game.round} 轮 · ${game.round===2?'回应质疑，重新审视立场。':'亮出判断，向彼此追问。'}`;
  $$('.phase-track span').forEach(el=>el.classList.toggle('current',el.dataset.phase===(game.phase==='defense'?'vote':game.phase)));
  const hints = {public:'公开视角仅展示所有玩家可见的信息',god:'主持人视角包含私有信息，不会传给其他 AI'};
  $('#view-hint').textContent = hints[state.perspective] || `${state.perspective}号视角 · 仅可见自己的身份与私有信息`;
  $('#event-count').textContent = `${game.events.length} 条记录`;
  $('#decision-count').textContent = `${game.decisions} 次决策`;
  $('#export-button').disabled = false;
  $('#step-button').disabled = replay || finished || game.busy || state.pending;
  $('#run-button').disabled = replay || finished || (game.busy && !game.auto) || state.pending;
  $('#run-button').textContent = game.auto ? 'Ⅱ 暂停对局' : '▶ 自动对局';
  $('#step-button').textContent = game.error ? '重试当前行动 →' : '下一步 →';
  $('#new-button').disabled = game.busy;
  $('#control-icon').textContent = finished ? '◈' : game.busy ? '◌' : game.phase === 'night' ? '☾' : '☀';
  $('.control-bar').classList.toggle('spinning', game.busy);
  $('#control-title').textContent = replay ? `重返第 ${game.day} 天 · ${phaseNames[game.phase]}` : finished ? winnerNames[game.winner] : game.busy ? (game.next_actor?`${game.next_actor}号正在${actionNames[game.next_action]}…`:'玩家正在进行秘密行动…') : (game.next_actor?`等待${game.next_actor}号${actionNames[game.next_action]}`:'夜幕已降临，等待玩家行动');
  const stats = game.stats;
  $('#control-subtitle').textContent = replay ? '拖动进度条，重现每一次决策；回放不消耗模型额度。' : game.provider === 'demo' ? '启发式程序驱动 · 无 API 调用 · 不代表大模型实验结果' : `${effort?'推理 '+effort+' · ':''}${game.busy?'已等待 '+(game.waiting_seconds||0)+' 秒 · ':''}${!game.auto&&game.busy?'完成当前行动后暂停 · ':''}${stats.requests} 次请求 · ${stats.tokens.toLocaleString()} tokens`;
  $('#error-banner').hidden = !game.error;
  $('#error-banner').textContent = game.error ? `${game.error} 当前游戏状态已保留，点击“重试当前行动”继续。` : '';
  $('#feed-footer-text').textContent = game.provider === 'demo' ? '离线演示：发言由启发式程序生成，不是模型输出' : '真实模型自主决策 · 主持程序独立裁决';
  $('#replay-bar').hidden = !replay;
  if (replay) {
    $('#replay-slider').max = game.total_decisions;
    $('#replay-slider').value = game.decisions;
    $('#replay-progress').textContent = `${game.decisions} / ${game.total_decisions}`;
    $('#replay-back').disabled = game.decisions===0;
    $('#replay-next').disabled = game.decisions>=game.total_decisions;
    $('#continue-button').hidden=!game.can_resume;
  }
  const filter = $('#day-filter');
  filter.innerHTML = '<option value="all">全部天数</option>'+Array.from({length:game.day},(_,i)=>`<option value="${i+1}">第 ${i+1} 天</option>`).join('');
  if (state.day!=='all' && Number(state.day)>game.day) state.day='all';
  filter.value=state.day;
  renderFeed();
  renderReview();
  prepareAiReview();
  try{localStorage.setItem('werewolf-current',JSON.stringify({id:game.id,source:state.source,perspective:state.perspective,cursor:game.decisions}));}catch{}
}

function renderReview(){
  const game=state.game;
  $('#review-panel').hidden=!game?.winner;
  if(!game?.winner)return;
  const speeches=game.events.filter(e=>e.kind==='speech');
  const impostors=[...new Set(speeches.filter(e=>e.claim==='seer'&&game.players[e.actor-1].role==='wolf').map(e=>e.actor))];
  const questions=speeches.filter(e=>e.question_to).length;
  const defenses=speeches.filter(e=>e.phase==='defense').length;
  const highlights=speeches.filter(e=>e.claim==='seer'||e.phase==='defense').slice(-3);
  $('#review-content').innerHTML=`<div class="review-identities">${game.players.map(p=>`<div class="review-identity ${escapeHtml(p.role)}"><span>${p.id}号 ${escapeHtml(p.name)}</span><b>${escapeHtml(roleNames[p.role])}</b><small>${p.alive?'存活至终局':'已出局'}</small></div>`).join('')}</div><div class="review-stats"><span>${game.decisions} 次玩家决策</span><span>${questions} 次点名追问</span><span>${defenses} 次PK辩护</span><span>${impostors.length?impostors.join('、')+'号狼人曾自称预言家':'胜负由当场讨论与投票产生'}</span></div>${highlights.map(e=>`<blockquote><b>第${e.day}天 · ${e.actor}号${e.phase==='defense'?' · PK辩护':''}</b><p>${escapeHtml(e.text)}</p></blockquote>`).join('')}`;
}

function prepareAiReview(){
  const game=state.game;
  $('#ai-review-panel').hidden=!game?.winner;
  if(!game?.winner)return;
  if(reviewState.id!==game.id){
    Object.assign(reviewState,{id:game.id,data:null,loading:false,requested:false,lastPoll:0});
    $('#review-provider').value=game.provider;
  }
  renderAiReview();
  if(!reviewState.requested&&!reviewState.loading)loadAiReview();
}

async function loadAiReview(){
  if(!state.game?.winner||reviewState.loading)return;
  const id=state.game.id;reviewState.loading=true;
  try{
    const data=await api(`/api/archives/${id}/review`);
    if(reviewState.id!==id)return;
    reviewState.data=data;reviewState.requested=true;renderAiReview();
  }catch(error){if(reviewState.id===id){reviewState.requested=true;$('#ai-review-error').hidden=false;$('#ai-review-error').textContent=error.message;}}
  finally{if(reviewState.id===id){reviewState.loading=false;reviewState.lastPoll=Date.now();}}
}

function evidenceButtons(ids){
  return `<div class="review-evidence">${ids.map(id=>`<button class="text-button" data-review-event="${id}">事件 #${id} ↗</button>`).join('')}</div>`;
}

function renderAiReview(){
  const data=reviewState.data;
  const busy=Boolean(data?.busy);
  const done=data?.status==='completed';
  $('#review-provider').disabled=busy||Boolean(data?.provider);
  if(data?.provider)$('#review-provider').value=data.provider;
  $('#ai-review-start').disabled=busy||done;
  $('#ai-review-start').textContent=done?'✓ 复盘已保存':busy?'正在复盘…':data?.status==='error'||data?.status==='paused'?'继续未完成的复盘 →':'开始 AI 复盘 →';
  $('#ai-review-export').hidden=!data||!data.completed_steps;
  $('#ai-review-source').textContent=data?.provider==='demo'?'离线规则演示 · 非模型':data?.model?(data.generation?.reasoning_effort?.toUpperCase()||'模型')+' · '+data.model.split('/').pop():'赛后专属';
  $('#ai-review-progress').textContent=!data||data.status==='idle'?'等待开始 · 六名玩家自省 + 一名教练点评':`${data.completed_steps} / 7 阶段${busy?' · '+(data.completed_steps<6?`正在听取${data.completed_steps+1}号玩家回顾`:'教练正在综合分析')+' · 已运行 '+data.waiting_seconds+' 秒':''}${done?' · 结果已保存':''} · ${data.stats.requests} 次请求 · ${data.stats.tokens.toLocaleString()} tokens`;
  $('#ai-review-error').hidden=!data?.error;
  $('#ai-review-error').textContent=data?.error||'';
  const players=(data?.players||[]).map(p=>`<article class="player-reflection"><div class="reflection-heading"><b>${p.actor}号 ${escapeHtml(p.name)}</b><span class="small-tag">${escapeHtml(roleNames[p.role])}</span></div><p>${escapeHtml(p.content.summary)}</p><div class="audit-label">关键判断</div><p>${escapeHtml(p.content.key_moment.analysis)}</p>${evidenceButtons(p.content.key_moment.event_ids)}<div class="reflection-lesson"><b>局限与失误</b><p>${escapeHtml(p.content.lesson)}</p><b>下次怎么做</b><p>${escapeHtml(p.content.next_time)}</p></div></article>`).join('');
  let coach='';
  if(data?.coach){
    const c=data.coach.content;
    coach=`<article class="coach-review"><div class="eyebrow">THE INDEPENDENT COACH</div><h3>教练综合点评</h3><p>${escapeHtml(c.summary)}</p><div class="coach-points">${c.turning_points.map((point,i)=>`<section><h4>0${i+1} / ${escapeHtml(point.title)}</h4><p>${escapeHtml(point.analysis)}</p>${evidenceButtons(point.event_ids)}<div class="audit-label">可考虑的替代策略</div><p>${escapeHtml(point.alternative)}</p></section>`).join('')}</div><div class="coach-observations"><div><h4>欺骗与识破</h4><p>${escapeHtml(c.deception_analysis)}</p></div><div><h4>合作与阵营判断</h4><p>${escapeHtml(c.teamwork_analysis)}</p></div></div><h4>下次的行动建议</h4><ol>${c.recommendations.map(s=>`<li>${escapeHtml(s)}</li>`).join('')}</ol><p class="review-limit">AI 复盘观点，需结合事件核对。${escapeHtml(c.limitations)}</p></article>`;
  }
  $('#ai-review-content').innerHTML=coach+(players?`<h3 class="reflections-title">六位玩家的自我回顾</h3><div class="player-reflections">${players}</div>`:'');
}

$('#ai-review-start').addEventListener('click',async()=>{
  if(!state.game?.winner)return;
  const id=state.game.id;
  $('#ai-review-start').disabled=true;
  try{
    const data=await api(`/api/archives/${id}/review`,{provider:$('#review-provider').value});
    if(reviewState.id===id){reviewState.data=data;reviewState.requested=true;renderAiReview();}
  }catch(error){toast(error.message);$('#ai-review-start').disabled=false;}
});
$('#ai-review-export').addEventListener('click',()=>{
  if(!reviewState.id)return;
  const link=document.createElement('a');link.href=`/api/archives/${reviewState.id}/review/export`;link.download='';link.click();
});
$('#ai-review-content').addEventListener('click',event=>{
  const button=event.target.closest('[data-review-event]');if(!button)return;
  const id=Number(button.dataset.reviewEvent);
  let target=state.game.events.find(e=>e.id===id);
  if(!target){toast('该引用属于私有事件，请切换至主持人视角后查看。');return;}
  state.day='all';$('#day-filter').value='all';
  document.querySelector('[data-tab="events"]').click();
  const element=document.querySelector(`[data-event-id="${id}"]`);
  if(element){element.scrollIntoView({behavior:'smooth',block:'center'});element.classList.add('evidence-highlight');setTimeout(()=>element.classList.remove('evidence-highlight'),2600);}
});

setInterval(()=>{
  if(state.game?.winner&&state.game.id===reviewState.id&&reviewState.data?.busy&&Date.now()-reviewState.lastPoll>1000)loadAiReview();
},1200);

function emptyFeed(title, text) {
  return `<div class="empty"><div class="empty-symbol">◇</div><h3>${escapeHtml(title)}</h3><p>${escapeHtml(text)}</p></div>`;
}

function bar(label, value, max, suffix) {
  return `<div class="vote-bar"><span>${escapeHtml(label)}</span><div class="bar-track"><div class="bar-fill" data-width="${Math.max(0,Math.min(100,value/max*100))}"></div></div><b>${escapeHtml(value)}${suffix}</b></div>`;
}

function renderFeed() {
  if (!state.game) return;
  const feed=$('#feed');
  const atBottom=feed.scrollHeight-feed.scrollTop-feed.clientHeight<70;
  const game=state.game;
  const events=game.events.filter(e=>state.day==='all'||e.day===Number(state.day));
  let html='';
  if (state.tab==='events') {
    html=events.map(e=> {
      if(e.kind==='phase')return `<div class="event-divider" data-event-id="${e.id}">第 ${e.day} 天 · ${escapeHtml(e.text)}</div>`;
      if(e.kind==='speech') {
        const p=game.players.find(p=>p.id===e.actor);
        const chips=[e.phase==='defense'?'PK辩护':'',e.claim&&e.claim!=='undisclosed'?'自称'+roleNames[e.claim]:'',e.stance?'暂投 '+e.stance+'号':''].filter(Boolean);
        return `<article class="event-row" data-event-id="${e.id}"><div class="avatar event-avatar color-${p.id}">${escapeHtml(p.name.slice(-1))}</div><div class="event-body"><div class="event-meta">${p.id}号 ${escapeHtml(p.name)}<span>${escapeHtml(p.style)} · D${e.day}</span></div>${chips.length?'<div class="speech-tags">'+chips.map(c=>`<span>${escapeHtml(c)}</span>`).join('')+'</div>':''}<div class="speech-bubble">${escapeHtml(e.text)}</div>${e.question_to?`<div class="direct-question">↳ 追问 ${e.question_to}号：${escapeHtml(e.question)}</div>`:''}</div></article>`;
      }
      return `<div data-event-id="${e.id}" class="system-event ${e.private?'private-event':''} ${e.kind==='finish'?'result-event':''}">${e.private?'◇ 私有 · ':e.kind==='finish'?'◈ ':'主持人 · '}${escapeHtml(e.text)}</div>`;
    }).join('') || emptyFeed('此刻仍在安静等待','推进对局，更多公开信息将出现在这里。');
    $('#feed-caption').textContent='跟随对话，寻找破绽';
  } else if(state.tab==='votes') {
    const votes=events.filter(e=>e.kind==='vote_result');
    html=votes.map(e=>`<article class="vote-card"><h3>第 ${e.day} 天 · ${e.runoff?'复投结果':'放逐投票'}</h3>${Object.entries(e.counts).sort((a,b)=>b[1]-a[1]).map(([target,count])=>bar(`${target}号`,count,Math.max(...Object.values(e.counts)),'票')).join('')}<div class="ballot-lines">${e.ballots.map(b=>`<span>${b.actor}号 → ${b.target?b.target+'号':'弃票'}</span>`).join('')}</div></article>`).join('') || emptyFeed('选票尚未公开','所有玩家完成投票后，结果将在这里同时揭晓。');
    $('#feed-caption').textContent='每一票都有迹可循';
  } else {
    const audits=game.audits.filter(a=>state.day==='all'||a.day===Number(state.day));
    html=audits.map(a=>`<article class="audit-card"><h3>${a.actor}号 ${escapeHtml(game.players[a.actor-1].name)} · ${escapeHtml(actionNames[a.action])} <span class="small-tag">D${a.day}</span></h3><div class="audit-label">简短决策依据${a.target?' · 目标 '+a.target+'号':''}</div><p>${escapeHtml(a.reason||'未提供摘要。')}</p>${a.memory?'<div class="audit-label">仅供自己的短期记忆</div><p>'+escapeHtml(a.memory)+'</p>':''}${a.generation?.parameters?'<div class="call-info">推理 '+escapeHtml(a.generation.parameters.reasoning_effort?.toUpperCase()||'默认')+' · '+escapeHtml(a.generation.seconds)+' 秒 · '+escapeHtml(a.generation.usage?.total_tokens||0)+' tokens</div>':''}${Object.keys(a.suspicions).length?'<div class="audit-label">玩家自报怀疑度 · 非客观概率</div>'+Object.entries(a.suspicions).map(([id,score])=>bar(`${id}号`,score,100,'%')).join(''):''}</article>`).join('') || emptyFeed('决策依据属于私有信息','切换到玩家视角或主持人视角，查看已完成行动的简短摘要。');
    $('#feed-caption').textContent='决策摘要与玩家自报怀疑度，不是完整思考过程';
  }
  if(feed.innerHTML!==html) {
    feed.innerHTML=html;
    $$('.bar-fill').forEach(el=>{el.style.width=el.dataset.width+'%';});
    if(atBottom)feed.scrollTop=feed.scrollHeight;
  }
}

async function refresh(cursor) {
  if(!state.game)return;
  const id=state.game.id;
  const source=state.source;
  let path=`/api/${source}/${id}?perspective=${state.perspective}`;
  if(source==='archives')path+=`&cursor=${cursor??state.game.decisions}`;
  const value=await api(path);
  if(state.game?.id!==id||state.source!==source||value.perspective!==state.perspective)return;
  state.game=value;render();
}

async function command(action) {
  if(!state.game||state.pending)return;
  state.pending=true;render();
  try {await api(`/api/games/${state.game.id}/action`,{action});await refresh();}
  catch(error){toast(error.message);}
  finally{state.pending=false;render();}
}

function stopReplay() {clearInterval(state.replayTimer);state.replayTimer=null;$('#replay-play').textContent='▶ 播放';}
async function seek(cursor) {
  if(state.replayFetching)return;
  state.replayFetching=true;
  try {await refresh(cursor);}catch(error){toast(error.message);stopReplay();}
  finally {state.replayFetching=false;}
}

$('#new-button').addEventListener('click',showSetup);
$('#empty-start').addEventListener('click',showSetup);
$('#room-nav').addEventListener('click',()=>{window.scrollTo({top:0,behavior:'smooth'});});
$('#rules-nav').addEventListener('click',()=>$('#rules-dialog').showModal());
$$('.close-dialog').forEach(button=>button.addEventListener('click',()=>button.closest('dialog').close()));
$$('dialog').forEach(dialog=>dialog.addEventListener('click',event=>{if(event.target===dialog){const r=dialog.getBoundingClientRect();if(event.clientX<r.left||event.clientX>r.right||event.clientY<r.top||event.clientY>r.bottom)dialog.close();}}));
$('#provider-select').addEventListener('change',()=>{
  $('#provider-help').textContent={myai:'本机读取 Magpie Myai 配置，密钥不会传到浏览器。',demo:'无需网络或密钥；启发式程序用于体验流程和验证规则。',openai:'启动前设置 WEREWOLF_BASE_URL / WEREWOLF_MODEL / WEREWOLF_API_KEY 环境变量。'}[$('#provider-select').value];
});
$('#setup-form').addEventListener('submit',async event=>{
  event.preventDefault();const button=$('#create-button');button.disabled=true;$('#setup-error').textContent='';
  const form=new FormData(event.target);
  try {
    stopReplay();
    state.game=await api('/api/games',{provider:form.get('provider'),seed:Number(form.get('seed')),discussion_rounds:Number(form.get('rounds')),strategy:form.get('strategy'),ruleset:form.get('ruleset')});
    state.source='games';state.day='all';state.perspective='public';$('#perspective').value='public';
    $('#setup-dialog').close();render();toast('身份已分配。点击“下一步”或“自动对局”开始。');
  }catch(error){$('#setup-error').textContent=error.message;}
  finally{button.disabled=false;}
});
$('#step-button').addEventListener('click',()=>command('step'));
$('#run-button').addEventListener('click',()=>command(state.game?.auto?'pause':'run'));
$('#perspective').addEventListener('change',async event=>{state.perspective=event.target.value;try{await refresh();}catch(error){toast(error.message);}});
$('#players').addEventListener('click',async event=>{const player=event.target.closest('[data-player]');if(!player||!state.game)return;state.perspective=player.dataset.player;$('#perspective').value=state.perspective;try{await refresh();}catch(error){toast(error.message);}});
$$('[data-tab]').forEach(button=>button.addEventListener('click',()=>{state.tab=button.dataset.tab;$$('[data-tab]').forEach(b=>{b.classList.toggle('active',b===button);b.setAttribute('aria-selected',String(b===button));});renderFeed();}));
$('#day-filter').addEventListener('change',event=>{state.day=event.target.value;renderFeed();});
$('#export-button').addEventListener('click',()=>{
  if(!state.game)return;
  const cursor=state.source==='archives'?`&cursor=${state.game.decisions}`:'';
  const a=document.createElement('a');a.href=`/api/${state.source}/${state.game.id}/export?perspective=${state.perspective}${cursor}`;a.download='';a.click();
  toast(state.perspective==='god'?'正在导出主持人完整记录（含隐藏身份与私有行动）。':'正在导出当前视角可见记录。');
});
$('#archive-nav').addEventListener('click',async()=>{
  $('#archive-dialog').showModal();$('#archive-list').textContent='正在读取档案…';
  try{
    const games=await api('/api/archives');
    $('#archive-list').innerHTML=games.map(g=>`<article class="archive-item"><div><h3>${escapeHtml(winnerNames[g.winner]||'尚未结束')} <span class="source-badge">${g.provider==='demo'?'离线演示':g.generation?.reasoning_effort==='max'?'真实模型 · MAX':'真实模型 · 旧版'}</span></h3><p>${escapeHtml(g.model.split('/').pop())} · ${g.ruleset==='immersive'?'沉浸模式':'经典模式'} · 种子 ${g.seed} · ${g.decisions} 次决策</p><p>${escapeHtml(new Date(g.created_at).toLocaleString('zh-CN'))} · ${g.id}</p></div><div class="archive-actions">${!g.winner?`<button class="button primary compact" data-resume="${escapeHtml(g.id)}">继续 →</button>`:''}<button class="button ghost compact" data-archive="${escapeHtml(g.id)}">回放 ↗</button></div></article>`).join('')||'<p class="dialog-copy">暂无对局记录。完成一次对局后将自动保存在这里。</p>';
  }catch(error){$('#archive-list').textContent=error.message;}
});
$('#archive-list').addEventListener('click',async event=>{
  const button=event.target.closest('[data-archive], [data-resume]');if(!button)return;
  if(state.game?.busy||state.game?.auto){toast('请先暂停并等待当前对局完成行动，再打开回放。');return;}
  button.disabled=true;
  try{
    if(button.dataset.resume){await resumeGame(button.dataset.resume);return;}
    const game=await api(`/api/archives/${button.dataset.archive}?perspective=${state.perspective}&cursor=0`);stopReplay();state.game=game;state.source='archives';state.day='all';$('#archive-dialog').close();render();
  }
  catch(error){toast(error.message);}finally{button.disabled=false;}
});
async function resumeGame(id){
  const game=await api(`/api/archives/${id}/resume`,{});
  stopReplay();state.game=game;state.source='games';state.perspective='public';$('#perspective').value='public';state.day='all';$('#archive-dialog').close();render();toast('已恢复最后完成的行动，点击下一步或自动对局继续。');
}
$('#continue-button').addEventListener('click',()=>resumeGame(state.game.id).catch(error=>toast(error.message)));
$('#replay-slider').addEventListener('change',event=>{stopReplay();seek(Number(event.target.value));});
$('#replay-back').addEventListener('click',()=>{stopReplay();seek(state.game.decisions-1);});
$('#replay-next').addEventListener('click',()=>{stopReplay();seek(state.game.decisions+1);});
$('#replay-play').addEventListener('click',async()=>{
  if(state.replayTimer){stopReplay();return;}
  if(state.game.decisions>=state.game.total_decisions)await seek(0);
  $('#replay-play').textContent='Ⅱ 暂停';
  state.replayTimer=setInterval(()=>{if(state.game.decisions>=state.game.total_decisions){stopReplay();return;}seek(state.game.decisions+1);},800);
});

let polling=false;
setInterval(async()=>{
  if(!state.game||state.source!=='games'||!state.game.busy||polling)return;
  polling=true;try{await refresh();}catch(error){toast(error.message);}finally{polling=false;}
},900);

async function init(){
  renderPlayers();
  try{const config=await api('/api/config');if(!config.myai_available){$('#provider-select').value='demo';$('#provider-select').dispatchEvent(new Event('change'));}}
  catch(error){toast('本地服务连接失败，请确认服务仍在运行。');}
  const requestedArchive=new URLSearchParams(location.search).get('archive');
  if(requestedArchive){
    try{state.source='archives';state.game=await api(`/api/archives/${encodeURIComponent(requestedArchive)}?perspective=public&cursor=0`);render();}
    catch(error){toast(error.message);}
    return;
  }
  try{
    const saved=JSON.parse(localStorage.getItem('werewolf-current')||'null');
    if(saved?.id){
      state.perspective=saved.perspective||'public';$('#perspective').value=state.perspective;
      state.source=saved.source;
      try{state.game=await api(`/api/${saved.source}/${saved.id}?perspective=${state.perspective}${saved.source==='archives'?'&cursor='+saved.cursor:''}`);}
      catch{state.source='archives';state.game=await api(`/api/archives/${saved.id}?perspective=${state.perspective}`);}
      render();
    }
  }catch{try{localStorage.removeItem('werewolf-current');}catch{}}
}
$('#lab-nav').addEventListener('click',()=>{location.href='/lab';});
init();
