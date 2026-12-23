import {
  $, $$, html, raw, setHtml, icon, api, download, toast, fmt, mountChrome, wireDialogs, setConnection,
  ROLE, ACTION, PHASE, WINNER,
  appUrl,
} from './common.js';

mountChrome('game');

const state = {
  screen: 'lobby',      // lobby | room
  view: 'table',        // table | review
  game: null,
  source: 'games',      // games (live) | archives (replay)
  perspective: 'public',
  tab: 'events',
  day: 'all',
  voteFocus: null,
  situationActor: null,
  pending: false,
  replayTimer: null,
  replayFetching: false,
  config: null,
  archives: [],
  archiveFilter: 'all',
  resetFeed: true,
};
const review = {id: null, data: null, loading: false, requested: false, lastPoll: 0};

const ROLE_ICON = {wolf: 'wolf', seer: 'eye', villager: 'user'};
const PHASE_ORDER = ['night', 'discussion', 'vote'];

/* ---------------------------------------------------------------- 静态图标 */
function paintStaticIcons() {
  $('#export-button').innerHTML = html`${icon('download', 16)} 导出`.text;
  $('#new-button').innerHTML = html`${icon('plus', 16)} 新对局`.text;
  $('#seed-random').innerHTML = icon('dice').text;
  $('#replay-back').innerHTML = icon('back').text;
  $('#replay-next').innerHTML = icon('step').text;
  $$('[data-close]').forEach((button) => { if (!button.firstElementChild) button.innerHTML = icon('x').text; });
}

/* ---------------------------------------------------------------- 档案卡片 */
function badge(g, id) {
  const row = g.lineup?.[id - 1];
  return row ? html`<b class="model-badge" data-target="${id}" title="${row.provider} · ${row.model}">${row.label}</b>` : '';
}

function sourceChip(g) {
  if (g.provider === 'demo') return html`<span class="chip warn" data-role="source">离线演示 · 非大模型</span>`;
  const effort = g.generation?.reasoning_effort?.toUpperCase();
  return html`<span class="chip accent" data-role="source">真实模型 · ${fmt.model(g.model)}${effort ? ' · ' + effort : ''}</span>`;
}

function archiveItem(g) {
  const result = g.winner
    ? html`<span class="chip ${g.winner === 'wolf' ? 'wolf' : g.winner === 'good' ? 'good' : ''}">${WINNER[g.winner]}</span>`
    : html`<span class="chip warn">进行中 · 第 ${g.day} 天</span>`;
  const source = g.provider === 'arena' ? '六模型 · HIGH' : g.provider === 'demo' ? '离线演示' : g.generation?.reasoning_effort === 'max' ? '真实模型 · MAX' : '真实模型';
  const human = g.human_seat ? html`<span class="chip accent">真人 ${g.human_seat} 号入座</span>` : '';
  return html`<article class="archive-item">
    <div>
      <h3>${result}<span class="chip">${source}</span>${human}</h3>
      <p>${g.ruleset === 'immersive' ? '沉浸' : '经典'}模式 · 种子 ${g.seed} · ${g.decisions} 次决策 · ${fmt.model(g.model)}</p>
      <p>${fmt.date(g.created_at)} · ${fmt.id(g.id)}</p>
    </div>
    <div class="archive-actions">
      ${g.winner ? '' : html`<button class="btn btn-primary btn-sm" type="button" data-resume="${g.id}">继续</button>`}
      <button class="btn btn-ghost btn-sm" type="button" data-archive="${g.id}">回放</button>
    </div>
  </article>`;
}

async function loadArchives() {
  try { state.archives = await api('api/archives'); } catch { state.archives = []; }
  renderLobbyExtras();
  if ($('#archive-dialog').open) renderArchiveDialog();
}

function renderLobbyExtras() {
  const recent = state.archives.slice(0, 5);
  setHtml($('#recent-list'), recent.length
    ? html`${recent.map(archiveItem)}`
    : html`<div class="empty">${icon('archive', 28)}<h3>还没有对局记录</h3><p>完成第一场对局后，会自动保存在这里。</p></div>`);
  const unfinished = state.archives.find((g) => !g.winner && g.id !== state.game?.id);
  const card = $('#resume-card');
  card.hidden = !unfinished;
  if (unfinished) {
    setHtml(card, html`<div><b>有一场对局尚未结束${unfinished.human_seat ? ` · 真人 ${unfinished.human_seat} 号入座` : ''}</b><span>${fmt.id(unfinished.id)} · 第 ${unfinished.day} 天 · 已完成 ${unfinished.decisions} 次决策</span></div>
      <button class="btn btn-primary btn-sm" type="button" data-resume="${unfinished.id}">继续</button>`);
  }
  $('#return-button').hidden = !state.game;
}

function renderArchiveDialog() {
  const f = state.archiveFilter;
  const list = state.archives.filter((g) => ({
    all: true, live: !g.winner, done: Boolean(g.winner), model: g.provider !== 'demo', demo: g.provider === 'demo',
  }[f]));
  setHtml($('#archive-list'), list.length ? html`${list.map(archiveItem)}` : html`<div class="empty">${icon('archive', 28)}<h3>没有符合条件的记录</h3></div>`);
  $$('#archive-filters [data-filter]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.filter === f)));
}

/* ---------------------------------------------------------------- 画面切换 */
function showLobby() {
  if (state.game?.busy || state.game?.auto) { toast('请先暂停并等待当前行动完成，再新建对局。'); return; }
  stopReplay();
  state.screen = 'lobby';
  $('#setup-error').textContent = '';
  render();
  loadArchives();
  window.scrollTo({top: 0});
}

function humanLocked(g, source = state.source) {
  if (!g?.human_seat) return false;
  return source === 'games' ? !g.winner : Boolean(g.can_resume);
}

function enterRoom(game, source) {
  stopReplay();
  // A live room started from an archive link must not reload that archive on refresh.
  if (source === 'games' && (location.search || location.hash === '#archives')) {
    history.replaceState(null, '', appUrl(''));
  }
  if (game.human_seat && humanLocked(game, source)) state.perspective = String(game.human_seat);
  Object.assign(state, {game, source, screen: 'room', view: 'table', day: 'all', voteFocus: null, situationActor: null, resetFeed: true});
  render();
  window.scrollTo({top: 0});
}

async function ensureHumanView() {
  const g = state.game;
  if (!g?.human_seat || !humanLocked(g)) return;
  if (String(g.perspective) !== String(g.human_seat)) await refresh();
}

/* ---------------------------------------------------------------- 渲染：总入口 */
function render() {
  const g = state.game;
  const inRoom = state.screen === 'room' && g;
  $('#lobby').hidden = Boolean(inRoom);
  $('#room').hidden = !inRoom;
  document.title = inRoom ? `${fmt.id(g.id)} · 雾隐 · AI 狼人杀` : '雾隐 · AI 狼人杀';
  if (!inRoom) { renderLobbyExtras(); return; }

  const replay = state.source === 'archives';
  const finished = Boolean(g.winner);
  if (!finished && state.view === 'review') state.view = 'table';

  renderHead(g, replay, finished);
  $('#table-view').hidden = state.view !== 'table';
  $('#review-view').hidden = state.view !== 'review';
  $('#error-banner').hidden = !g.error;
  $('#error-banner').textContent = g.error ? `${g.error} 对局状态已保留，可点击「重试当前行动」继续。` : '';

  if (state.view === 'table') {
    renderStage(g, replay, finished);
    renderHuman(g, replay, finished);
    renderDock(g, replay, finished);
    renderSide(g, replay);
    renderSituation(g);
  } else {
    renderReveal();
    prepareAiReview();
  }
  try {
    localStorage.setItem('werewolf-current', JSON.stringify({id: g.id, source: state.source, perspective: state.perspective, cursor: g.decisions}));
  } catch { /* storage is optional */ }
}

function renderHead(g, replay, finished) {
  const awaitingHuman = !replay && !finished && Boolean(g.human?.turn);
  const status = replay ? '档案回放' : finished ? '对局结束' : awaitingHuman ? '轮到你行动' : g.auto ? '自动对局中' : g.busy ? '生成行动中' : '对局进行中';
  const live = !replay && !finished && (g.busy || g.auto || awaitingHuman);
  $('#room-title').textContent = fmt.id(g.id);
  setHtml($('#room-chips'), html`
    <span class="chip ${live ? 'accent' : ''}" id="game-status">${status}</span>
    ${g.human_seat ? html`<span class="chip accent">真人 ${g.human_seat} 号入座</span>` : ''}
    ${sourceChip(g)}
    <span class="chip">${g.ruleset === 'immersive' ? '沉浸模式' : '经典模式'}</span>
    <span class="chip">种子 ${g.seed}</span>
    <span class="chip">存活 ${g.players.filter((p) => p.alive).length} / 6</span>`);
  const switcher = $('#view-switch');
  switcher.hidden = !finished;
  $$('[data-view]', switcher).forEach((b) => b.setAttribute('aria-selected', String(b.dataset.view === state.view)));
  $('#export-button').disabled = false;
  $('#new-button').disabled = Boolean(g.busy);
}

/* ---------------------------------------------------------------- 牌桌 */
const SUBTITLE = {
  night: '狼人悄声密谋，预言家寻找真相。',
  defense: '平票候选人 PK：这一次轮到你说服大家。',
};
function phaseSubtitle(g) {
  if (g.winner) return WINNER[g.winner];
  if (g.phase === 'vote') return g.runoff ? '候选人辩护结束，正在秘密复投。' : '每一张选票都会改变局势。';
  if (g.phase === 'discussion') return g.round === 2 ? '第 2 轮：回应质疑，重新审视立场。' : '第 1 轮：亮出判断，向彼此追问。';
  return SUBTITLE[g.phase] || '';
}

function renderStage(g, replay, finished) {
  const night = g.phase === 'night' && !finished;
  const verdictTitle = {draw: '迷雾未散', good: '黎明已至', wolf: '长夜无声'}[g.winner];
  $('#phase-kicker').textContent = `${g.ruleset === 'immersive' ? '沉浸模式' : '经典模式'} · 第 ${g.day} 天`;
  $('#phase-title').textContent = finished ? verdictTitle : `第 ${g.day} ${g.phase === 'night' ? '夜' : '天'} · ${PHASE[g.phase]}`;
  $('#phase-subtitle').textContent = phaseSubtitle(g);

  const current = g.phase === 'defense' ? 'vote' : g.phase;
  const currentIndex = PHASE_ORDER.indexOf(current);
  $$('#phase-steps li').forEach((li) => {
    const index = PHASE_ORDER.indexOf(li.dataset.phase);
    li.toggleAttribute('data-current', !finished && index === currentIndex);
    li.toggleAttribute('data-done', !finished && index < currentIndex);
  });

  $('#table').dataset.night = String(night);
  renderSeats(g, finished);
  renderCore(g, finished);
  drawLinks(g);
  const hints = {
    public: '公开视角：只显示所有玩家都能看到的信息。点击座位切换为该玩家视角。',
    god: '主持人全知视角：包含身份与私有行动；AI 玩家的输入不受此影响。',
  };
  const seat = g.players.find((p) => String(p.id) === state.perspective);
  $('#view-hint').textContent = humanLocked(g)
    ? `真人入座对局：当前只显示你（${g.human_seat}号）的私有观察与公开记录；终局后再揭晓全部身份。`
    : (hints[state.perspective] || (seat ? `${seat.id}号 ${seat.name} 的视角：仅包含其身份与有权知道的信息。` : ''));
}

function renderSeats(g, finished) {
  setHtml($('#players'), html`${g.players.map((p) => {
    const dead = p.alive === false;
    const humanActive = Boolean(g.human?.turn) && g.human.seat === p.id;
    const active = !finished && !dead && (humanActive || (!g.human?.turn && g.next_actor === p.id));
    const role = p.role;
    let label;
    if (role) label = ROLE[role] + (dead ? '·出局' : '');
    else if (dead) label = '出局';
    else if (active) label = g.busy ? '思考中…' : '轮到 TA';
    else label = '存活';
    return html`<button type="button" class="seat" data-seat="${p.id}" data-dead="${String(dead)}" data-active="${String(active)}" data-busy="${String(Boolean(g.busy))}" data-out="${String(dead)}" aria-pressed="${String(state.perspective === String(p.id))}" aria-label="${p.id}号 ${p.name} ${g.lineup?.[p.id-1]?.label || ''}，${role ? ROLE[role] : '身份未公开'}，${dead ? '已出局' : '存活'}。点击切换到该玩家视角" title="${p.style}">
      <span class="avatar">${g.lineup ? p.id : p.name.slice(-1)}${role ? html`<span class="seat-role-badge ${role}">${icon(ROLE_ICON[role], 11)}</span>` : ''}</span>
      ${badge(g, p.id) || html`<span class="seat-name">${p.name}</span>`}
      <span class="seat-sub">${p.id}号 · ${p.style}</span>
      <span class="seat-state ${role || ''}">${label}</span>
    </button>`;
  })}`);
}

function renderCore(g, finished) {
  const lastSpeech = [...g.events].reverse().find((e) => e.kind === 'speech');
  let line = '';
  if (lastSpeech && !finished) {
    const who = g.players[lastSpeech.actor - 1];
    line = html`<span class="core-line"><b>${who.id}号 ${badge(g, who.id) || who.name}</b>：${lastSpeech.text}</span>`;
  }
  const phase = finished ? WINNER[g.winner] : g.phase === 'night' ? '夜幕降临'
    : g.phase === 'discussion' ? `白天讨论 · 第 ${g.round} 轮` : g.phase === 'defense' ? 'PK 辩护' : g.runoff ? '复投' : '秘密投票';
  setHtml($('#table-core'), html`<span class="core-day">第 ${g.day} ${g.phase === 'night' && !finished ? '夜' : '天'}</span><span class="core-phase">${phase}</span>${line}`);
}

/** 投票箭头：在“投票”页签下，把选定一轮的票型画在牌桌上。 */
function visibleVotes(g) {
  return g.events.filter((e) => e.kind === 'vote_result' && (state.day === 'all' || e.day === Number(state.day)));
}
/** 牌桌几何：与 CSS 中座位的百分比定位保持一致，SVG 视口按真实宽高比设定，箭头不会变形。 */
function tableGeometry() {
  const table = $('#table');
  const box = table.getBoundingClientRect();
  const style = getComputedStyle(table);
  const unit = (box.height || 100) / 100;
  const seat = $('.seat', table)?.getBoundingClientRect();
  return {
    width: box.height ? box.width / box.height * 100 : 150,
    rx: parseFloat(style.getPropertyValue('--rx')) || 38,
    ry: parseFloat(style.getPropertyValue('--ry')) || 36,
    halfW: seat ? seat.width / 2 / unit : 13,
    halfH: seat ? seat.height / 2 / unit : 8.5,
  };
}
function seatPoint(id, geo) {
  const a = (-90 + (id - 1) * 60) * Math.PI / 180;
  return [geo.width * (0.5 + geo.rx / 100 * Math.cos(a)), 50 + geo.ry * Math.sin(a)];
}
function drawLinks(g) {
  const svg = $('#table-links');
  const votes = visibleVotes(g);
  const focus = votes.find((e) => e.id === state.voteFocus) || votes.at(-1);
  if (state.tab !== 'votes' || !focus) { setHtml(svg, ''); return; }
  const geo = tableGeometry();
  const cx0 = geo.width / 2;
  svg.setAttribute('viewBox', `0 0 ${geo.width.toFixed(2)} 100`);
  const top = Math.max(...Object.values(focus.counts));
  const winners = new Set(Object.entries(focus.counts).filter(([, n]) => n === top).map(([id]) => Number(id)));
  const parts = focus.ballots.filter((b) => b.target).map((b) => {
    const [x1, y1] = seatPoint(b.actor, geo);
    const [x2, y2] = seatPoint(b.target, geo);
    const len = Math.hypot(x2 - x1, y2 - y1) || 1;
    const ux = (x2 - x1) / len, uy = (y2 - y1) / len;
    const edge = Math.min(geo.halfW / Math.max(Math.abs(ux), 1e-6), geo.halfH / Math.max(Math.abs(uy), 1e-6)) + 1.2;
    const sx = x1 + ux * edge, sy = y1 + uy * edge, ex = x2 - ux * edge, ey = y2 - uy * edge;
    const mx = (sx + ex) / 2, my = (sy + ey) / 2;
    // 弧线向“右手侧”偏移，A→B 与 B→A 互投时不会重合；再略向桌心收拢。
    const cx = mx + (cx0 - mx) * 0.12 - uy * 5, cy = my + (50 - my) * 0.12 + ux * 5;
    const tl = Math.hypot(ex - cx, ey - cy) || 1;
    const tx = (ex - cx) / tl, ty = (ey - cy) / tl;
    const bx = ex - tx * 3.2, by = ey - ty * 3.2;
    const head = `${ex.toFixed(2)},${ey.toFixed(2)} ${(bx - ty * 1.7).toFixed(2)},${(by + tx * 1.7).toFixed(2)} ${(bx + ty * 1.7).toFixed(2)},${(by - tx * 1.7).toFixed(2)}`;
    const win = winners.has(b.target) ? raw(' data-win="1"') : '';
    return html`<path class="link" data-from="${b.actor}"${win} d="M${sx.toFixed(2)} ${sy.toFixed(2)} Q${cx.toFixed(2)} ${cy.toFixed(2)} ${ex.toFixed(2)} ${ey.toFixed(2)}"/><polygon class="link-head" data-from="${b.actor}" points="${head}"/>`;
  });
  setHtml(svg, html`${parts}`);
}

/* ---------------------------------------------------------------- 控制台 */
function renderDock(g, replay, finished) {
  const dock = $('#dock');
  dock.dataset.busy = String(Boolean(g.busy));
  dock.dataset.error = String(Boolean(g.error));
  const glyph = replay ? 'archive' : finished ? 'check' : g.busy ? 'refresh' : g.human?.turn ? 'user' : g.phase === 'night' ? 'moon' : 'sun';
  $('#control-icon').innerHTML = icon(glyph, 20).text;
  const humanTurn = !replay && !finished && Boolean(g.human?.turn);
  let title;
  if (replay) title = `回放 · 第 ${g.day} 天 · ${PHASE[g.phase]}`;
  else if (finished) title = WINNER[g.winner];
  else if (g.busy) title = g.next_actor ? `${g.next_actor}号正在${ACTION[g.next_action]}…` : '玩家正在进行秘密行动…';
  else if (humanTurn) title = `轮到你行动：${ACTION[g.human.action]}`;
  else title = g.next_actor ? `等待 ${g.next_actor}号${ACTION[g.next_action]}` : '夜幕已降临，等待玩家行动';
  $('#control-title').textContent = title;

  const stats = g.stats || {requests: 0, tokens: 0};
  const effort = g.generation?.reasoning_effort?.toUpperCase();
  let subtitle;
  if (replay) subtitle = '拖动进度条重现每一次决策；回放不消耗模型额度。';
  else if (finished) subtitle = '终局身份已公开，可在「复盘」查看真相与 AI 复盘。';
  else if (humanTurn) subtitle = '在下方「你的行动」面板提交决定；你的操作不会调用模型。';
  else if (g.provider === 'demo') subtitle = '启发式程序驱动 · 无 API 调用 · 不代表大模型表现';
  else subtitle = [
    effort && `推理 ${effort}`,
    g.busy && `已等待 ${g.waiting_seconds || 0} 秒`,
    g.busy && !g.auto && '完成当前行动后暂停',
    `${stats.requests} 次请求`,
    `${fmt.int(stats.tokens)} tokens`,
  ].filter(Boolean).join(' · ');
  $('#control-subtitle').textContent = subtitle;
  $('#decision-count').textContent = `${g.decisions} 次决策`;

  const step = $('#step-button'), run = $('#run-button');
  const idle = replay || finished;
  step.hidden = run.hidden = idle;
  $('#review-button').hidden = !finished || replay;
  step.disabled = g.busy || state.pending || humanTurn;
  run.disabled = (g.busy && !g.auto) || state.pending || humanTurn;
  step.innerHTML = html`${icon('step', 16)} ${g.error ? '重试当前行动' : '下一步'}`.text;
  run.innerHTML = html`${icon(g.auto ? 'pause' : 'play', 16)} ${g.auto ? '暂停自动' : '自动对局'}`.text;

  const bar = $('#replay-bar');
  bar.hidden = !replay;
  if (replay) {
    $('#replay-slider').max = g.total_decisions;
    $('#replay-slider').value = g.decisions;
    $('#replay-progress').textContent = `${g.decisions} / ${g.total_decisions}`;
    $('#replay-back').disabled = g.decisions === 0;
    $('#replay-next').disabled = g.decisions >= g.total_decisions;
    $('#continue-button').hidden = !g.can_resume;
    $('#replay-play').innerHTML = html`${icon(state.replayTimer ? 'pause' : 'play', 14)} ${state.replayTimer ? '暂停' : '播放'}`.text;
  }
}

/* ---------------------------------------------------------------- 真人玩家面板 */
function renderHuman(g, replay, finished) {
  const panel = $('#human-panel');
  const active = !replay && !finished && g.human_seat && g.human?.turn
    && String(g.human.seat) === String(state.perspective) && g.human.observation;
  if (!active) { panel.hidden = true; setHtml(panel, ''); return; }
  panel.hidden = false;
  const human = g.human;
  const obs = human.observation;
  const me = obs.self;
  const role = me.role;
  const checks = obs.private.checks || [];
  const mates = obs.private.teammates || [];
  const proposals = obs.private.wolf_proposals || [];
  const questions = obs.interaction?.questions_for_you || [];
  const aliveOthers = obs.alive.filter((id) => id !== me.id);
  const immersive = obs.ruleset === 'immersive';
  const details = [];
  if (role === 'wolf') details.push(html`<span class="chip wolf">狼队友 ${mates.length ? mates.map((id) => `${id}号`).join('、') : '无'}</span>`);
  if (role === 'seer' && checks.length) {
    details.push(html`<span class="human-checks"><b>查验记录</b>${checks.map((c) => html`<span class="chip ${c.role === 'wolf' ? 'wolf' : 'good'}">第 ${c.day} 天 ${c.target}号 → ${c.role === 'wolf' ? '狼人' : '好人'}</span>`)}</span>`);
  }
  if (proposals.length) details.push(html`<span class="human-checks"><b>当夜队友提名</b>${proposals.map((p) => html`<span class="chip">${p.actor}号 → ${p.target}号</span>`)}</span>`);
  if (obs.private.memory) details.push(html`<div class="human-memory"><b>你的私有记忆</b><p>${obs.private.memory}</p></div>`);
  const questionBlock = questions.length ? html`<div class="human-questions"><b>对你的公开追问</b>${questions.map((q) => html`<p><span class="chip">${q.actor}号</span> ${q.question}</p>`)}</div>` : '';
  const playerOptions = aliveOthers.map((id) => html`<option value="${id}">${id}号 ${g.players[id - 1].name}</option>`);
  const targetField = (label) => human.legal_targets.length
    ? html`<label class="field">${label}<select name="target" required>${human.legal_targets.map((id) => html`<option value="${id}">${id}号 ${g.players[id - 1].name}</option>`)}</select></label>`
    : html`<label class="field">${label}<select name="target"><option value="">没有合法目标（提交空目标）</option></select></label>`;
  const reasonField = html`<label class="field">简短理由（可选）<input type="text" name="reason" maxlength="300" placeholder="只进入本人及主持人记录，不公开给其他玩家"></label>`;
  const memoryField = immersive
    ? html`<label class="field">留给自己的短记忆（可选，不公开）<input type="text" name="memory" maxlength="500" placeholder="记录承诺、怀疑变化或下一步计划"></label>` : '';

  let body;
  if (human.action === 'speak') {
    body = html`<form id="human-form" class="human-form">
      <label class="field human-speech">公开发言
        <textarea name="speech" required maxlength="800" rows="4" placeholder="结合公开信息与角色目标发言（80–200 字更自然）"></textarea>
      </label>
      ${immersive ? html`<div class="human-grid">
        <label class="field">公开身份声明<select name="claim"><option value="undisclosed">不声明</option><option value="villager">自称村民</option><option value="seer">自称预言家</option></select></label>
        <label class="field">本轮倾向投<select name="stance"><option value="">不给出倾向</option>${playerOptions}</select></label>
        <label class="field">点名追问<select name="question_to"><option value="">不追问</option>${playerOptions}</select></label>
      </div>
      <label class="field">追问内容（选择追问对象时必填）<input type="text" name="question" maxlength="240" placeholder="向被点名的玩家提一个具体问题"></label>` : ''}
      <div class="human-grid">${reasonField}${memoryField}</div>
      <div class="human-actions"><button class="btn btn-primary" type="submit">${icon('arrow', 16)} 提交发言</button><span class="muted">${g.phase === 'defense' ? '这是平票 PK 辩护。' : '提交后由主持程序裁决并记录。'}</span></div>
    </form>`;
  } else {
    const labels = {kill: '夜间提名袭击目标', inspect: '查验目标（仅你可见）', vote: '秘密投票对象（不可自投）'};
    body = html`<form id="human-form" class="human-form">
      ${targetField(labels[human.action] || '行动目标')}
      <div class="human-grid">${reasonField}${memoryField}</div>
      <div class="human-actions"><button class="btn btn-primary" type="submit">${icon('arrow', 16)} 提交行动</button><span class="muted">合法目标由主持程序校验；提交后不会调用模型。</span></div>
    </form>`;
  }
  setHtml(panel, html`<div class="human-head">
    <div><p class="eyebrow">Your seat · ${human.seat}号</p><h2 id="human-title">${me.name}<span class="chip ${role}">${icon(ROLE_ICON[role], 13)} ${ROLE[role]}</span></h2></div>
    <div class="human-meta">${immersive ? '沉浸模式' : '经典模式'} · 第 ${obs.day} 天 · ${PHASE[g.phase]}</div>
  </div>
  <div class="human-info">${details}</div>
  ${questionBlock}
  ${body}`);
}

function buildHumanDecision(form, action, immersive) {
  const fd = new FormData(form);
  const decision = {};
  if (action === 'speak') {
    const speech = String(fd.get('speech') || '').trim();
    if (!speech) throw new Error('请填写公开发言。');
    decision.speech = speech;
    if (immersive) {
      decision.claim = String(fd.get('claim') || 'undisclosed');
      const stance = String(fd.get('stance') || '');
      decision.stance = stance ? Number(stance) : null;
      const qto = String(fd.get('question_to') || '');
      decision.question_to = qto ? Number(qto) : null;
      const question = String(fd.get('question') || '').trim();
      if (qto && !question) throw new Error('选择追问对象后请填写追问内容。');
      if (!qto && question) throw new Error('填写追问内容前请选择追问对象。');
      decision.question = qto ? question : '';
    }
  } else {
    const target = String(fd.get('target') || '');
    decision.target = target ? Number(target) : null;
  }
  const reason = String(fd.get('reason') || '').trim();
  decision.reason = reason || '由人类玩家在网页提交。';
  if (immersive) decision.memory = String(fd.get('memory') || '').trim();
  return decision;
}

/* ---------------------------------------------------------------- 侧栏 */
function renderSide(g, replay) {
  const locked = humanLocked(g);
  $('#perspective-bar').hidden = locked;
  $$('#perspective-bar [data-persp]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.persp === state.perspective)));
  const select = $('#perspective');
  setHtml(select, html`<option value="">玩家视角</option>${g.players.map((p) => html`<option value="${p.id}">${p.id}号 · ${g.lineup?.[p.id-1]?.label || p.name}</option>`)}`);
  select.value = /^[1-6]$/.test(state.perspective) ? state.perspective : '';
  select.dataset.active = String(select.value !== '');

  const seat = g.players.find((p) => String(p.id) === state.perspective);
  $('#persp-hint').textContent = locked
    ? `真人入座：${g.human_seat}号（你）的视角，仅包含你的身份、私有信息与公开记录。`
    : state.perspective === 'public'
      ? '公开视角：所有玩家都能看到的发言与结果。'
      : state.perspective === 'god'
        ? '全知视角：包含身份、夜间行动和每个玩家的决策依据。'
        : `${seat.id}号 ${seat.name}${seat.role ? '（' + ROLE[seat.role] + '）' : ''}视角：自己的身份、私有信息与决策依据。`;

  $$('.tabs [data-tab]').forEach((b) => b.setAttribute('aria-selected', String(b.dataset.tab === state.tab)));
  if (state.day !== 'all' && Number(state.day) > g.day) state.day = 'all';
  setHtml($('#day-chips'), html`<button type="button" class="chip-btn" data-day="all" aria-pressed="${String(state.day === 'all')}">全部</button>${
    Array.from({length: g.day}, (_, i) => html`<button type="button" class="chip-btn" data-day="${i + 1}" aria-pressed="${String(state.day === String(i + 1))}">第 ${i + 1} 天</button>`)}`);
  $('#feed-footer-text').textContent = g.provider === 'demo'
    ? '离线演示：发言由启发式程序生成，不是模型输出。'
    : '发言由模型自主决策，规则由主持程序裁决。';
  renderFeed(g);
}

/* ---------------------------------------------------------------- 局势面板 */
const SITUATION_GLYPH = {
  claim: 'eye', question: 'message', shift: 'refresh', vote: 'vote',
  split: 'alert', death: 'alert', tie: 'alert', finish: 'check',
};
const SITUATION_PRIORITY = {claim: 7, vote: 6, death: 5, finish: 5, split: 4, tie: 3, shift: 2, question: 1};

function situationActors(g) {
  if (state.perspective === 'public') return [];
  if (/^[1-6]$/.test(state.perspective)) return [Number(state.perspective)];
  return g.players.map((p) => p.id);
}

/** Mirror the host's audit→event order, using only events visible in this view. */
function situationAuditEvents(g) {
  const kindFor = {speak: 'speech', vote: 'ballot', kill: 'wolf_plan', inspect: 'check'};
  const used = new Set();
  const map = new Map();
  for (const audit of [...g.audits].sort((a, b) => a.index - b.index)) {
    const kind = kindFor[audit.action];
    if (!kind) continue;
    const found = g.events.find((e) => !used.has(e.id) && e.kind === kind && e.day === audit.day
      && e.actor === audit.actor
      && (!['ballot', 'wolf_plan', 'check'].includes(kind) || e.target === audit.target));
    if (!found) continue;
    used.add(found.id);
    map.set(audit.index, found.id);
  }
  return map;
}

function situationSeries(g, actor) {
  const eventById = new Map(g.events.map((e, index) => [e.id, index]));
  const auditEvents = situationAuditEvents(g);
  const points = [];
  const seatIds = new Set(g.players.map((p) => p.id));
  for (const audit of g.audits) {
    if (audit.actor !== actor) continue;
    const eventId = auditEvents.get(audit.index);
    const x = eventById.get(eventId);
    if (x == null) continue;
    for (const [key, rawScore] of Object.entries(audit.suspicions || {})) {
      const target = Number(key);
      if (!seatIds.has(target) || target === actor) continue;
      const score = Number(rawScore);
      if (!Number.isFinite(score)) continue;
      points.push({x, y: Math.max(0, Math.min(100, score)), target, eventId, auditIndex: audit.index});
    }
  }
  return points;
}

function situationKeyEvents(g) {
  const indexById = new Map(g.events.map((e, index) => [e.id, index]));
  const items = new Map();
  const add = (event, kind, label) => {
    let item = items.get(event.id);
    if (!item) {
      item = {id: event.id, day: event.day, index: indexById.get(event.id), labels: [], kinds: [], primary: kind};
      items.set(event.id, item);
    }
    if (!item.labels.includes(label)) item.labels.push(label);
    if (!item.kinds.includes(kind)) item.kinds.push(kind);
    if ((SITUATION_PRIORITY[kind] || 0) > (SITUATION_PRIORITY[item.primary] || 0)) item.primary = kind;
  };
  let day = null;
  const lastStance = new Map();
  for (const event of g.events) {
    if (event.day !== day) { day = event.day; lastStance.clear(); }
    if (event.kind === 'speech') {
      if (event.claim === 'seer') add(event, 'claim', `${event.actor}号自称预言家`);
      if (event.question_to) add(event, 'question', `${event.actor}号追问${event.question_to}号`);
      if (event.stance) {
        const previous = lastStance.get(event.actor);
        if (previous && previous !== event.stance) add(event, 'shift', `${event.actor}号改站${event.stance}号`);
        lastStance.set(event.actor, event.stance);
      }
    } else if (event.kind === 'vote_result') {
      const counts = event.counts || {};
      const top = Math.max(0, ...Object.values(counts));
      const leaders = Object.entries(counts).filter(([, n]) => n === top && top > 0).map(([id]) => id);
      if (leaders.length) add(event, 'vote', `放逐投票：${leaders.join('、')}号 ${top} 票`);
      const splits = [];
      for (const ballot of event.ballots || []) {
        const stance = lastStance.get(ballot.actor);
        if (stance && ballot.target && ballot.target !== stance) {
          splits.push(`${ballot.actor}号投${ballot.target}号（此前倾向${stance}号）`);
        }
      }
      if (splits.length) add(event, 'split', `票型与发言倾向不一致：${splits.slice(0, 3).join('；')}${splits.length > 3 ? '…' : ''}`);
    } else if (event.kind === 'death') {
      const cause = event.cause === 'vote' ? '（放逐）' : event.cause === 'night' ? '（夜间）' : '';
      add(event, 'death', `${event.target}号出局${cause}`);
    } else if (event.kind === 'tie') {
      add(event, 'tie', '平票，进入 PK 或复投');
    } else if (event.kind === 'finish') {
      add(event, 'finish', `对局结束：${WINNER[g.winner] || '结果已揭晓'}`);
    }
  }
  return [...items.values()].sort((a, b) => a.index - b.index);
}

function situationStats(g, keyEvents, points) {
  const speeches = g.events.filter((e) => e.kind === 'speech');
  const claims = speeches.filter((e) => e.claim === 'seer');
  const questions = speeches.filter((e) => e.question_to);
  const deaths = g.events.filter((e) => e.kind === 'death');
  const splits = keyEvents.filter((item) => item.kinds.includes('split'));
  const chips = [
    html`<span class="chip">第 ${g.day} 天</span>`,
    html`<span class="chip">${speeches.length} 次发言</span>`,
    html`<span class="chip">${questions.length} 次追问</span>`,
    html`<span class="chip">${claims.length} 次预言家声称</span>`,
    html`<span class="chip">${deaths.length} 人出局</span>`,
  ];
  if (splits.length) chips.push(html`<span class="chip warn">${splits.length} 次票型/发言不一致</span>`);
  if (state.perspective === 'god') chips.push(html`<span class="chip accent">${g.audits.length} 条私有决策</span>`);
  else if (/^[1-6]$/.test(state.perspective)) chips.push(html`<span class="chip accent">本人 ${points.length} 个怀疑度点</span>`);
  return chips;
}

function situationChart(g, actor, keyEvents, points) {
  const width = 640, height = 220, padLeft = 34, padRight = 14, padTop = 18, plotHeight = 156;
  const plotWidth = width - padLeft - padRight;
  const count = g.events.length;
  const xFor = (index) => (count <= 1 ? padLeft + plotWidth / 2 : padLeft + (index / (count - 1)) * plotWidth);
  const yFor = (score) => padTop + (1 - score / 100) * plotHeight;
  const grid = [0, 25, 50, 75, 100].map((value) => html`
    <line class="trend-grid" x1="${padLeft}" x2="${width - padRight}" y1="${yFor(value).toFixed(1)}" y2="${yFor(value).toFixed(1)}"/>
    <text class="trend-y" x="${padLeft - 6}" y="${(yFor(value) + 3).toFixed(1)}">${value}</text>`);
  const dayStarts = [];
  let lastDay = null;
  g.events.forEach((event, index) => {
    if (event.day !== lastDay) { dayStarts.push({day: event.day, index}); lastDay = event.day; }
  });
  const days = dayStarts.map(({day, index}) => {
    const x = xFor(index);
    const nearRight = x > width - 70;
    const anchor = nearRight ? 'end' : 'start';
    const labelX = nearRight ? x - 3 : x + 3;
    return html`<line class="trend-day-line" x1="${x.toFixed(1)}" x2="${x.toFixed(1)}" y1="${padTop}" y2="${(padTop + plotHeight).toFixed(1)}"/>
      <text class="trend-day" x="${labelX.toFixed(1)}" y="12" text-anchor="${anchor}">第 ${day} 天</text>`;
  });
  const targetIds = [...new Set(points.map((p) => p.target))].sort((a, b) => a - b);
  const lines = targetIds.map((target) => {
    const series = points.filter((p) => p.target === target).sort((a, b) => a.x - b.x);
    const coords = series.map((p) => `${xFor(p.x).toFixed(1)},${yFor(p.y).toFixed(1)}`).join(' ');
    return html`${series.length > 1 ? html`<polyline class="trend-line" data-target="${target}" points="${coords}"/>` : ''}
      ${series.map((p) => html`<circle class="trend-dot" data-target="${target}" cx="${xFor(p.x).toFixed(1)}" cy="${yFor(p.y).toFixed(1)}" r="3.2"><title>${target}号 ${Math.round(p.y)}%（审计 ${p.auditIndex}）</title></circle>`)}`;
  });
  const markers = keyEvents.map((item, index) => {
    const x = xFor(item.index).toFixed(1);
    const y = (padTop + plotHeight + 12 + (index % 3) * 9).toFixed(1);
    const label = `${item.labels.join('；')}（事件 #${item.id}）`;
    return html`<g class="trend-marker" data-kind="${item.primary}" data-situation-event="${item.id}" role="button" tabindex="0" aria-label="${label}">
      <circle cx="${x}" cy="${y}" r="4.4"></circle><title>${label}</title>
    </g>`;
  });
  const legend = targetIds.map((target) => html`<span class="situation-key" data-target="${target}"><i></i>${target}号 ${badge(g, target)}</span>`);
  return html`<div class="situation-chart" data-actor="${actor}">
    <div class="situation-chart-head">
      <span class="label">${badge(g, actor)} ${actor}号玩家自报怀疑度（0–100，非客观概率）</span>
      <span class="situation-legend">${legend}</span>
    </div>
    <svg class="trend" viewBox="0 0 ${width} ${height}" role="img" aria-label="${actor}号玩家的怀疑度随时间变化，关键事件位于图表底部">
      ${grid}${days}${lines}${markers}
    </svg>
  </div>`;
}

function renderSituation(g) {
  const panel = $('#situation-panel');
  if (!panel) return;
  const actors = situationActors(g);
  if (!actors.includes(state.situationActor)) state.situationActor = null;
  const seriesByActor = new Map(actors.map((actor) => [actor, situationSeries(g, actor)]));
  let actor = state.situationActor;
  if (actor == null && actors.length) {
    actor = [...seriesByActor.entries()].sort((a, b) => b[1].length - a[1].length || a[0] - b[0])[0][0];
    state.situationActor = actor;
  }
  const points = actor == null ? [] : (seriesByActor.get(actor) || []);
  const keyEvents = situationKeyEvents(g);
  $('#situation-persp').textContent = state.perspective === 'public' ? '公开视角 · 怀疑度隐藏'
    : state.perspective === 'god' ? '全知视角 · 全部决策' : `${state.perspective}号玩家视角`;
  const seat = actor == null ? null : g.players.find((p) => p.id === actor);
  const picker = actors.length > 1
    ? html`<label class="situation-pick">观察玩家<select id="situation-actor">${actors.map((id) => {
      const p = g.players.find((item) => item.id === id);
      return html`<option value="${id}"${id === actor ? raw(' selected') : ''}>${id}号 · ${g.lineup?.[id-1]?.label || p?.name || ''}</option>`;
    })}</select></label>`
    : actors.length === 1 ? html`<span class="chip">${actor}号 ${seat?.name || ''} · 仅本人</span>`
      : html`<span class="chip">公开信息</span>`;
  let chart;
  if (!actor) {
    chart = html`<div class="situation-lock">${icon('lock', 18)}<div><b>公开视角不显示怀疑度</b>
      <p>玩家自报的怀疑度属于私有决策信息；切换到全知或某位玩家视角后，这里会绘制该玩家的怀疑度折线。</p></div></div>`;
  } else if (!points.length) {
    chart = html`<div class="situation-lock">${icon('lock', 18)}<div><b>当前进度还没有可绘制的怀疑度</b>
      <p>${state.perspective === 'god' ? '所选玩家' : '你'}尚未在已回放到的行动中上报怀疑度；继续推进或拖动回放进度后再看。</p></div></div>`;
  } else {
    chart = situationChart(g, actor, keyEvents, points);
  }
  const buttons = keyEvents.length
    ? keyEvents.map((item) => html`<button type="button" class="situation-event" data-situation-event="${item.id}" data-kind="${item.primary}">${icon(SITUATION_GLYPH[item.primary] || 'message', 13)}<span><b>#${item.id}</b> ${badge(g, g.events[item.index].actor || g.events[item.index].target)} ${item.labels.join('；')}</span></button>`)
    : html`<p class="muted">当前视角还没有可定位的关键事件。</p>`;
  setHtml($('#situation-body'), html`
    <div class="situation-meta">
      <div class="situation-chips">${situationStats(g, keyEvents, points)}</div>
      ${picker}
    </div>
    ${chart}
    <div class="situation-events">
      <div class="situation-events-head"><b>关键事件</b><span class="muted">点击定位到「发言与事件」并高亮</span></div>
      <div class="situation-event-list">${buttons}</div>
    </div>`);
}

const SYS_ICON = {start: 'spark', check: 'eye', wolf_plan: 'wolf', death: 'alert', vote_result: 'vote', tie: 'alert', finish: 'check', ballot: 'lock'};

function empty(glyph, title, text) {
  return html`<div class="empty">${icon(glyph, 30)}<h3>${title}</h3><p>${text}</p></div>`;
}

function renderFeed(g) {
  const feed = $('#feed');
  const events = g.events.filter((e) => state.day === 'all' || e.day === Number(state.day));
  let content;
  if (state.tab === 'events') {
    content = events.length ? html`${events.map((e) => {
      if (e.kind === 'phase') return html`<div class="divider" data-event-id="${e.id}"><b>第 ${e.day} 天</b>${e.text}</div>`;
      if (e.kind === 'speech') {
        const p = g.players[e.actor - 1];
        const claim = e.claim && e.claim !== 'undisclosed' ? e.claim : null;
        return html`<article class="msg" data-event-id="${e.id}" data-actor="${p.id}" data-phase="${e.phase}">
          <span class="avatar">${p.name.slice(-1)}</span>
          <div>
            <div class="msg-meta">${p.id}号 ${p.name} ${badge(g, p.id)}<span>${p.style} · 第 ${e.day} 天</span></div>
            ${(e.phase === 'defense' || claim || e.stance) ? html`<div class="msg-tags">
              ${e.phase === 'defense' ? html`<span class="chip warn">PK 辩护</span>` : ''}
              ${claim ? html`<span class="chip ${claim}">自称${ROLE[claim] || claim}</span>` : ''}
              ${e.stance ? html`<span class="chip">倾向投 ${e.stance}号</span>` : ''}
            </div>` : ''}
            <div class="bubble">${e.text}</div>
            ${e.question_to ? html`<span class="ask"><b>↳ 追问 ${e.question_to}号</b>　${e.question}</span>` : ''}
          </div>
        </article>`;
      }
      return html`<div class="sys" data-event-id="${e.id}" data-kind="${e.kind}" ${e.private ? raw('data-private="1"') : ''}>${icon(e.private ? 'lock' : SYS_ICON[e.kind] || 'message', 15)}<span>${e.private ? '私有 · ' : ''}${e.text}</span></div>`;
    })}` : empty('message', '此刻仍在安静等待', '推进对局后，公开信息会出现在这里。');
  } else if (state.tab === 'votes') {
    const votes = visibleVotes(g);
    const focus = votes.find((e) => e.id === state.voteFocus) || votes.at(-1);
    content = votes.length ? html`${votes.map((e) => {
      const top = Math.max(...Object.values(e.counts));
      return html`<button type="button" class="vote-card" data-vote="${e.id}" aria-pressed="${String(focus?.id === e.id)}">
        <h3>第 ${e.day} 天 · ${e.runoff ? '复投结果' : '放逐投票'}${focus?.id === e.id ? html`<span class="chip accent">牌桌显示票型</span>` : ''}</h3>
        <div class="bars">${Object.entries(e.counts).sort((a, b) => b[1] - a[1]).map(([target, n]) => html`<div class="bar"><span>${target}号</span><progress max="${top}" value="${n}" class="${n === top ? 'risk' : ''}"></progress><b>${n} 票</b></div>`)}</div>
        <div class="ballots">${e.ballots.map((b) => html`<span>${b.actor} ${badge(g, b.actor)} → ${b.target ?? '弃票'} ${badge(g, b.target)}</span>`)}</div>
      </button>`;
    })}` : empty('vote', '选票尚未公开', '所有玩家完成投票后，结果会同时揭晓。');
  } else {
    const audits = g.audits.filter((a) => state.day === 'all' || a.day === Number(state.day));
    content = audits.length ? html`${audits.map((a) => {
      const p = g.players[a.actor - 1];
      const suspicion = Object.entries(a.suspicions || {}).sort((x, y) => y[1] - x[1]);
      const call = a.generation?.parameters;
      return html`<article class="audit-card">
        <h3>${a.actor}号 ${p.name} ${badge(g, a.actor)}<span class="chip">${ACTION[a.action]}</span>${a.target ? html`<span class="chip accent">→ ${a.target}号</span>` : ''}<span class="chip">第 ${a.day} 天</span></h3>
        <div><div class="label">简短决策依据</div><p>${a.reason || '未提供摘要。'}</p></div>
        ${suspicion.length ? html`<div class="bars"><div class="label">自报怀疑度（非客观概率）</div>${suspicion.map(([id, score]) => html`<div class="bar"><span>${id}号</span><progress max="100" value="${score}" class="${score >= 60 ? 'risk' : ''}"></progress><b>${score}%</b></div>`)}</div>` : ''}
        ${a.memory ? html`<details><summary>本人短期记忆</summary><p>${a.memory}</p></details>` : ''}
        ${call ? html`<div class="call-info">推理 ${call.reasoning_effort?.toUpperCase() || '默认'} · ${a.generation.seconds} 秒 · ${fmt.int(a.generation.usage?.total_tokens || 0)} tokens</div>` : ''}
      </article>`;
    })}` : empty('lock', '决策依据属于私有信息', '切换到玩家视角或全知视角，查看已完成行动的简短摘要。');
  }

  const atBottom = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 80;
  const changed = setHtml(feed, content);
  const pill = $('#feed-new');
  if (state.resetFeed) {
    feed.scrollTo({top: feed.scrollHeight, behavior: 'instant'});
    pill.hidden = true;
    state.resetFeed = false;
  } else if (changed) {
    if (atBottom) feed.scrollTo({top: feed.scrollHeight, behavior: 'instant'});
    else pill.hidden = false;
  }
  drawLinks(g);
}

/* ---------------------------------------------------------------- 复盘 */
function renderReveal() {
  const g = state.game;
  const speeches = g.events.filter((e) => e.kind === 'speech');
  const bluffers = [...new Set(speeches.filter((e) => e.claim === 'seer' && g.players[e.actor - 1].role === 'wolf').map((e) => e.actor))];
  const questions = speeches.filter((e) => e.question_to).length;
  const defenses = speeches.filter((e) => e.phase === 'defense').length;
  const highlights = speeches.filter((e) => e.claim === 'seer' || e.phase === 'defense').slice(-3);
  setHtml($('#review-content'), html`
    <div class="identities">${g.players.map((p) => html`<div class="identity" data-seat="${p.id}" data-role="${p.role}">
      <span class="avatar">${p.name.slice(-1)}</span><b>${p.id}号 ${p.name}</b>${badge(g, p.id)}
      <span class="chip ${p.role}">${icon(ROLE_ICON[p.role], 13)} ${ROLE[p.role]}</span><small>${p.alive ? '存活至终局' : '已出局'}</small></div>`)}</div>
    <div class="stat-row">
      <span class="chip">${g.decisions} 次玩家决策</span><span class="chip">${questions} 次点名追问</span><span class="chip">${defenses} 次 PK 辩护</span>
      <span class="chip ${bluffers.length ? 'wolf' : ''}">${bluffers.length ? bluffers.join('、') + '号狼人曾自称预言家' : '胜负由当场讨论与投票产生'}</span>
    </div>
    ${highlights.length ? html`<div class="highlights">${highlights.map((e) => html`<blockquote class="quote"><b>第 ${e.day} 天 · ${e.actor}号${e.phase === 'defense' ? ' · PK 辩护' : ''}</b><p>${e.text}</p></blockquote>`)}</div>` : ''}`);
}

function prepareAiReview() {
  const g = state.game;
  if (review.id !== g.id) {
    Object.assign(review, {id: g.id, data: null, loading: false, requested: false, lastPoll: 0});
    $('#review-provider').value = g.provider === 'arena' ? 'demo' : g.provider;
    $('#ai-review-error').hidden = true;
  }
  renderAiReview();
  if (!review.requested && !review.loading) loadAiReview();
}

async function loadAiReview() {
  if (!state.game?.winner || review.loading) return;
  const id = state.game.id;
  review.loading = true;
  try {
    const data = await api(`api/archives/${id}/review`);
    if (review.id !== id) return;
    review.data = data; review.requested = true;
    renderAiReview();
  } catch (error) {
    if (review.id === id) { review.requested = true; $('#ai-review-error').hidden = false; $('#ai-review-error').textContent = error.message; }
  } finally {
    if (review.id === id) { review.loading = false; review.lastPoll = Date.now(); }
  }
}

function evidence(ids) {
  return html`<div class="evidence">${ids.map((id) => html`<button type="button" data-review-event="${id}">事件 #${id}</button>`)}</div>`;
}

function renderAiReview() {
  const d = review.data;
  const busy = Boolean(d?.busy);
  const done = d?.status === 'completed';
  const select = $('#review-provider');
  select.disabled = busy || Boolean(d?.provider);
  if (d?.provider) select.value = d.provider;
  const start = $('#ai-review-start');
  start.disabled = busy || done;
  start.innerHTML = html`${done ? icon('check', 16) : ''}${done ? '复盘已保存' : busy ? '正在复盘…' : d?.status === 'error' || d?.status === 'paused' ? '继续未完成的复盘' : '开始 AI 复盘'}`.text;
  const exportButton = $('#ai-review-export');
  exportButton.hidden = !d || !d.completed_steps;
  exportButton.innerHTML = html`${icon('download', 16)} 导出复盘`.text;
  $('#ai-review-source').textContent = d?.provider === 'demo' ? '离线规则演示 · 非模型'
    : d?.model ? `${d.generation?.reasoning_effort?.toUpperCase() || '模型'} · ${fmt.model(d.model)}` : '赛后专属';
  const steps = d?.completed_steps || 0;
  let line = '等待开始 · 六名玩家自省 + 一名教练点评，共 7 个阶段';
  if (d && d.status !== 'idle') {
    line = `${steps} / 7 阶段`
      + (busy ? ` · ${steps < 6 ? `正在听取 ${steps + 1} 号玩家回顾` : '教练正在综合分析'} · 已运行 ${d.waiting_seconds} 秒` : '')
      + (done ? ' · 结果已保存' : '')
      + ` · ${d.stats.requests} 次请求 · ${fmt.int(d.stats.tokens)} tokens`;
  }
  setHtml($('#ai-review-progress'), html`<span>${line}</span><progress max="7" value="${steps}"></progress>`);
  $('#ai-review-error').hidden = !d?.error;
  $('#ai-review-error').textContent = d?.error || '';

  const players = d?.players || [];
  let coach = '';
  if (d?.coach) {
    const c = d.coach.content;
    coach = html`<article class="coach">
      <div><p class="eyebrow">Independent coach</p><h3>教练综合点评</h3></div>
      <p>${c.summary}</p>
      <div class="turning">${c.turning_points.map((point) => html`<section>
        <h4>${point.title}</h4><p>${point.analysis}</p>${evidence(point.event_ids)}
        <div><div class="label">可考虑的替代策略</div><p>${point.alternative}</p></div></section>`)}</div>
      <div class="two-col"><div><h4>欺骗与识破</h4><p>${c.deception_analysis}</p></div><div><h4>合作与阵营判断</h4><p>${c.teamwork_analysis}</p></div></div>
      <div><h4>下次的行动建议</h4><ol>${c.recommendations.map((s) => html`<li>${s}</li>`)}</ol></div>
      <p class="limit">AI 复盘观点，需结合事件核对。${c.limitations}</p>
    </article>`;
  }
  const reflections = players.length ? html`<div><h3 class="section-title">六位玩家的自我回顾</h3></div><div class="reflections">${players.map((p) => html`<article class="reflection" data-seat="${p.actor}">
    <header><span class="avatar">${p.name.slice(-1)}</span><b>${p.actor}号 ${p.name}</b><span class="chip ${p.role}">${ROLE[p.role]}</span></header>
    <p>${p.content.summary}</p>
    <div><div class="label">关键判断</div><p>${p.content.key_moment.analysis}</p></div>${evidence(p.content.key_moment.event_ids)}
    <div class="lesson"><div><div class="label">局限与失误</div><p>${p.content.lesson}</p></div><div><div class="label">下次怎么做</div><p>${p.content.next_time}</p></div></div>
  </article>`)}</div>` : '';
  setHtml($('#ai-review-content'), html`${coach}${reflections}`);
}

function showEvidence(id) {
  const target = state.game.events.find((e) => e.id === id);
  if (!target) { toast('该引用属于私有事件，请切换至主持人全知视角后查看。'); return; }
  Object.assign(state, {view: 'table', tab: 'events', day: 'all', resetFeed: false});
  render();
  const element = $(`#feed [data-event-id="${id}"]`);
  if (element) {
    element.scrollIntoView({behavior: 'smooth', block: 'center'});
    element.classList.add('hl');
    setTimeout(() => element.classList.remove('hl'), 2600);
  }
}

/* ---------------------------------------------------------------- 数据流 */
async function refresh(cursor) {
  if (!state.game) return;
  const {id} = state.game;
  const source = state.source;
  let path = `api/${source}/${id}?perspective=${state.perspective}`;
  if (source === 'archives') path += `&cursor=${cursor ?? state.game.decisions}`;
  const value = await api(path);
  if (state.game?.id !== id || state.source !== source || value.perspective !== state.perspective) return;
  state.game = value;
  render();
}

async function command(action) {
  if (!state.game || state.pending) return;
  state.pending = true; render();
  try { await api(`api/games/${state.game.id}/action`, {action}); await refresh(); }
  catch (error) { toast(error.message, 'error'); }
  finally { state.pending = false; render(); }
}

async function setPerspective(value) {
  if (!state.game || state.perspective === value) return;
  if (humanLocked(state.game) && value !== String(state.game.human_seat)) {
    toast('人类对局进行中仅可查看本人视角，终局后再复盘。');
    return;
  }
  state.perspective = value;
  state.situationActor = null;
  state.resetFeed = true;
  try { await refresh(); } catch (error) { toast(error.message, 'error'); }
}

function stopReplay() {
  clearInterval(state.replayTimer);
  state.replayTimer = null;
  if (state.game && state.source === 'archives' && state.screen === 'room') $('#replay-play').innerHTML = html`${icon('play', 14)} 播放`.text;
}
async function seek(cursor) {
  if (state.replayFetching) return;
  state.replayFetching = true;
  try { await refresh(cursor); } catch (error) { toast(error.message, 'error'); stopReplay(); }
  finally { state.replayFetching = false; }
}

async function openArchive(id) {
  if (state.game?.busy || state.game?.auto) { toast('请先暂停并等待当前行动完成，再打开回放。'); return; }
  let game;
  try {
    game = await api(`api/archives/${id}?perspective=${encodeURIComponent(state.perspective)}&cursor=0`);
  } catch {
    game = await api(`api/archives/${id}?perspective=public&cursor=0`);
  }
  $('#archive-dialog').close();
  enterRoom(game, 'archives');
  try { await ensureHumanView(); } catch (error) { toast(error.message, 'error'); }
}
async function resumeGame(id) {
  if (state.game?.busy || state.game?.auto) { toast('请先暂停并等待当前行动完成。'); return; }
  const game = await api(`api/archives/${id}/resume`, {});
  state.perspective = 'public';
  $('#archive-dialog').close();
  enterRoom(game, 'games');
  try { await ensureHumanView(); } catch (error) { toast(error.message, 'error'); }
  toast('已恢复最后完成的行动。点击「下一步」或「自动对局」继续。');
}

/* ---------------------------------------------------------------- 事件绑定 */
$('#new-button').addEventListener('click', showLobby);
$('#return-button').addEventListener('click', () => { state.screen = 'room'; render(); });
$('#all-archives').addEventListener('click', openArchiveDialog);
$('#archive-nav').addEventListener('click', openArchiveDialog);
async function openArchiveDialog() {
  $('#archive-dialog').showModal();
  state.archiveFilter = 'all';
  setHtml($('#archive-list'), html`<div class="empty"><p>正在读取档案…</p></div>`);
  await loadArchives();
  renderArchiveDialog();
}
$('#archive-filters').addEventListener('click', (event) => {
  const b = event.target.closest('[data-filter]');
  if (!b) return;
  state.archiveFilter = b.dataset.filter;
  renderArchiveDialog();
});
document.addEventListener('click', async (event) => {
  const button = event.target.closest('[data-archive], [data-resume]');
  if (!button) return;
  button.disabled = true;
  try {
    if (button.dataset.resume) await resumeGame(button.dataset.resume);
    else await openArchive(button.dataset.archive);
  } catch (error) { toast(error.message, 'error'); }
  finally { button.disabled = false; }
});

window.addEventListener('resize', () => { if (state.game && state.screen === 'room' && state.view === 'table') drawLinks(state.game); });
$('#seed-random').addEventListener('click', () => { $('#seed-input').value = Math.floor(Math.random() * 1e6); });
const PROVIDER_NOTES = {
  arena: '六个座位分别调用本机 Magpie 模型，每步最多 8192 输出 tokens，产生实际费用。仅观众可见模型标识。',
  myai: '真实模型使用 MAX 推理强度，每个行动可能等待较久并产生模型费用。密钥只在本机后端读取，不会传到浏览器。',
  demo: '离线演示由启发式程序驱动，用于体验流程和验证规则，不代表大模型表现。',
  openai: '启动服务前通过 WEREWOLF_BASE_URL / WEREWOLF_MODEL / WEREWOLF_API_KEY 环境变量配置；可能产生调用费用。',
};
$('#setup-form').addEventListener('change', (event) => {
  const form = new FormData($('#setup-form'));
  if (event.target.name === 'provider') {
    const arena = event.target.value === 'arena';
    if (arena) {
      $('[name=strategy]').value = 'dramatic';
      $('[name=rounds]').value = '2';
      $('[name=ruleset][value=immersive]').checked = true;
      $('[name=human_seat]').value = '';
    }
    $('[name=human_seat]').disabled = arena;
  }
  $('#provider-note').textContent = PROVIDER_NOTES[form.get('provider')];
});
$('#setup-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const button = $('#create-button');
  button.disabled = true;
  $('#setup-error').textContent = '';
  const form = new FormData(event.target);
  const humanSeat = form.get('human_seat');
  try {
    const game = await api('api/games', {
      provider: form.get('provider'), seed: Number(form.get('seed')), discussion_rounds: Number(form.get('rounds')),
      strategy: form.get('strategy'), ruleset: form.get('ruleset'),
      human_seat: humanSeat ? Number(humanSeat) : null,
    });
    state.perspective = game.human_seat ? String(game.human_seat) : 'public'; state.tab = 'events';
    enterRoom(game, 'games');
    if (game.human_seat) await ensureHumanView();
    toast(game.human_seat
      ? `已入座 ${game.human_seat} 号。轮到你时在「你的行动」面板提交决定。`
      : '身份已分配。点击「下一步」逐步观察，或「自动对局」。');
  } catch (error) { $('#setup-error').textContent = error.message; }
  finally { button.disabled = false; }
});

$('#step-button').addEventListener('click', () => command('step'));
$('#run-button').addEventListener('click', () => command(state.game?.auto ? 'pause' : 'run'));
$('#review-button').addEventListener('click', () => { state.view = 'review'; render(); });

$('#human-panel').addEventListener('submit', async (event) => {
  const form = event.target.closest('#human-form');
  if (!form) return;
  event.preventDefault();
  if (!state.game || state.pending) return;
  const game = state.game;
  if (!game.human?.turn) { toast('当前不是你的回合。', 'error'); return; }
  let decision;
  try { decision = buildHumanDecision(form, game.human.action, game.ruleset === 'immersive'); }
  catch (error) { toast(error.message, 'error'); return; }
  const button = form.querySelector('button[type="submit"]');
  state.pending = true;
  if (button) button.disabled = true;
  try {
    await api(`api/games/${game.id}/human`, decision);
    await refresh();
    toast('你的行动已提交。');
  } catch (error) {
    toast(error.message, 'error');
  } finally {
    state.pending = false;
    if (button?.isConnected) button.disabled = false;
    if (state.screen === 'room' && state.view === 'table' && state.game) {
      renderDock(state.game, state.source === 'archives', Boolean(state.game.winner));
    }
  }
});
$('#view-switch').addEventListener('click', (event) => {
  const b = event.target.closest('[data-view]');
  if (!b) return;
  state.view = b.dataset.view; render();
  window.scrollTo({top: 0});
});

$('#perspective-bar').addEventListener('click', (event) => {
  const b = event.target.closest('[data-persp]');
  if (b) setPerspective(b.dataset.persp);
});
$('#perspective').addEventListener('change', (event) => { if (event.target.value) setPerspective(event.target.value); });
$('#players').addEventListener('click', (event) => {
  const seat = event.target.closest('[data-seat]');
  if (!seat) return;
  if (state.game && humanLocked(state.game)) {
    toast('人类对局进行中仅可查看本人视角，终局后再复盘。');
    return;
  }
  setPerspective(state.perspective === seat.dataset.seat ? 'public' : seat.dataset.seat);
});
const situationPanel = $('#situation-panel');
if (situationPanel) {
  situationPanel.addEventListener('click', (event) => {
    const button = event.target.closest('[data-situation-event]');
    if (button) showEvidence(Number(button.dataset.situationEvent));
  });
  situationPanel.addEventListener('change', (event) => {
    const select = event.target.closest('#situation-actor');
    if (!select || !state.game) return;
    state.situationActor = Number(select.value);
    renderSituation(state.game);
  });
  situationPanel.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    const marker = event.target.closest('.trend-marker[data-situation-event]');
    if (!marker) return;
    event.preventDefault();
    if (state.game) showEvidence(Number(marker.dataset.situationEvent));
  });
}
$('.tabs').addEventListener('click', (event) => {
  const b = event.target.closest('[data-tab]');
  if (!b) return;
  state.tab = b.dataset.tab; state.resetFeed = true; render();
});
$('#day-chips').addEventListener('click', (event) => {
  const b = event.target.closest('[data-day]');
  if (!b) return;
  state.day = b.dataset.day; state.resetFeed = true; render();
});
$('#feed').addEventListener('click', (event) => {
  const card = event.target.closest('[data-vote]');
  if (!card) return;
  state.voteFocus = Number(card.dataset.vote); render();
});
$('#feed').addEventListener('scroll', () => {
  const feed = $('#feed');
  if (feed.scrollHeight - feed.scrollTop - feed.clientHeight < 80) $('#feed-new').hidden = true;
}, {passive: true});
$('#feed-new').addEventListener('click', () => { const feed = $('#feed'); feed.scrollTo({top: feed.scrollHeight, behavior: 'smooth'}); $('#feed-new').hidden = true; });

$('#export-button').addEventListener('click', () => {
  if (!state.game) return;
  const cursor = state.source === 'archives' ? `&cursor=${state.game.decisions}` : '';
  download(`api/${state.source}/${state.game.id}/export?perspective=${state.perspective}${cursor}`);
  toast(state.perspective === 'god' ? '正在导出主持人完整记录（含隐藏身份与私有行动）。' : '正在导出当前视角可见的记录。');
});

$('#replay-slider').addEventListener('change', (event) => { stopReplay(); seek(Number(event.target.value)); });
$('#replay-back').addEventListener('click', () => { stopReplay(); seek(state.game.decisions - 1); });
$('#replay-next').addEventListener('click', () => { stopReplay(); seek(state.game.decisions + 1); });
$('#replay-play').addEventListener('click', async () => {
  if (state.replayTimer) { stopReplay(); return; }
  if (state.game.decisions >= state.game.total_decisions) await seek(0);
  state.replayTimer = setInterval(() => {
    if (state.game.decisions >= state.game.total_decisions) { stopReplay(); return; }
    seek(state.game.decisions + 1);
  }, 800);
  $('#replay-play').innerHTML = html`${icon('pause', 14)} 暂停`.text;
});
$('#continue-button').addEventListener('click', () => resumeGame(state.game.id).catch((error) => toast(error.message, 'error')));

$('#ai-review-start').addEventListener('click', async () => {
  if (!state.game?.winner) return;
  const {id} = state.game;
  $('#ai-review-start').disabled = true;
  try {
    const data = await api(`api/archives/${id}/review`, {provider: $('#review-provider').value});
    if (review.id === id) { review.data = data; review.requested = true; renderAiReview(); }
  } catch (error) { toast(error.message, 'error'); $('#ai-review-start').disabled = false; }
});
$('#ai-review-export').addEventListener('click', () => { if (review.id) download(`api/archives/${review.id}/review/export`); });
$('#ai-review-content').addEventListener('click', (event) => {
  const b = event.target.closest('[data-review-event]');
  if (b) showEvidence(Number(b.dataset.reviewEvent));
});

document.addEventListener('keydown', (event) => {
  if (event.metaKey || event.ctrlKey || event.altKey) return;
  if (/^(INPUT|SELECT|TEXTAREA)$/.test(event.target.tagName) || document.querySelector('dialog[open]')) return;
  if (state.screen !== 'room' || state.view !== 'table' || !state.game) return;
  const g = state.game;
  const key = event.key.toLowerCase();
  if (key === 'n' && !$('#step-button').hidden && !$('#step-button').disabled) command('step');
  else if (key === 'p' && !$('#run-button').hidden && !$('#run-button').disabled) command(g.auto ? 'pause' : 'run');
  else if (key === 'arrowleft' && state.source === 'archives') { stopReplay(); seek(g.decisions - 1); }
  else if (key === 'arrowright' && state.source === 'archives') { stopReplay(); seek(g.decisions + 1); }
  else if (key === '0') setPerspective('public');
  else if (key === 'g') setPerspective('god');
  else if (/^[1-6]$/.test(key)) setPerspective(key);
});

/* ---------------------------------------------------------------- 轮询 */
let polling = false;
setInterval(async () => {
  if (!state.game || state.source !== 'games' || polling) return;
  const waitingHuman = !state.game.winner && Boolean(state.game.human?.turn);
  if (!state.game.busy && !waitingHuman) return;
  polling = true;
  try { await refresh(); } catch (error) { setConnection(false); } finally { polling = false; }
}, 900);
setInterval(() => {
  if (state.game?.winner && state.game.id === review.id && review.data?.busy && Date.now() - review.lastPoll > 1000) loadAiReview();
}, 1200);

/* ---------------------------------------------------------------- 启动 */
async function init() {
  paintStaticIcons();
  wireDialogs();
  try {
    state.config = await api('api/config');
    setConnection(true);
  } catch {
    setConnection(false);
    toast('本地服务连接失败，请确认服务仍在运行。', 'error');
  }
  const myai = $('#provider-myai');
  if (state.config && !state.config.myai_available) {
    myai.disabled = true;
    $('#myai-desc').textContent = '未检测到本机 Myai 配置';
  } else if (state.config?.model) {
    $('#myai-desc').textContent = `${fmt.model(state.config.model)} · 推理强度 MAX`;
  }
  loadArchives();
  if (location.hash === '#archives') { history.replaceState(null, '', appUrl('') + location.search); openArchiveDialog(); }

  const requested = new URLSearchParams(location.search).get('archive');
  if (requested) {
    try {
      state.perspective = 'public';
      enterRoom(await api(`api/archives/${encodeURIComponent(requested)}?perspective=public&cursor=0`), 'archives');
      await ensureHumanView();
    } catch (error) { toast(error.message, 'error'); render(); }
    return;
  }
  try {
    const saved = JSON.parse(localStorage.getItem('werewolf-current') || 'null');
    if (saved?.id) {
      state.perspective = saved.perspective || 'public';
      let game, source = saved.source;
      try { game = await api(`api/${source}/${saved.id}?perspective=${state.perspective}${source === 'archives' ? '&cursor=' + saved.cursor : ''}`); }
      catch {
        state.perspective = 'public';
        try { game = await api(`api/${source}/${saved.id}?perspective=public${source === 'archives' ? '&cursor=' + saved.cursor : ''}`); }
        catch { source = 'archives'; game = await api(`api/archives/${saved.id}?perspective=public`); }
      }
      enterRoom(game, source);
      try { await ensureHumanView(); } catch (error) { toast(error.message, 'error'); }
      return;
    }
  } catch {
    try { localStorage.removeItem('werewolf-current'); } catch { /* optional */ }
    state.perspective = 'public';
  }
  render();
}
init();
