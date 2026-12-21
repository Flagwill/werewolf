import {
  $, $$, html, raw, setHtml, icon, api, downloadJson, toast, fmt, mountChrome, setConnection, ROLE,
  appUrl,
} from './common.js';

mountChrome('lab');

const METHOD = {episodic: '经历检索', reflection: '反思规则', hybrid: '经历＋反思'};
const STAGE = {before: '训练前评测', train: '训练对局', after: '训练后评测'};
const STATUS = {ready: '等待运行', running: '运行中', paused: '已暂停', error: '失败 · 可续跑', completed: '已完成', pending: '等待'};
const STATUS_CHIP = {running: 'accent', completed: 'good', error: 'wolf', paused: 'warn'};

let current = new URLSearchParams(location.search).get('experiment') || '';
let result = null;
let experiments = [];
let loading = false;
let memorySignature = '';

function showError(message) {
  const el = $('#lab-error');
  el.hidden = !message;
  el.textContent = message || '';
}

/** 前后对比：按指标方向着色，并给出差值。 */
function change(before, after, {higherBetter = true, percent = true} = {}) {
  const f = percent ? fmt.pct : fmt.num;
  if (before == null || after == null) return html`<div class="delta flat"><span>${f(before)}</span><span class="arrow">→</span><b>${f(after)}</b></div>`;
  const d = after - before;
  const cls = Math.abs(d) < 1e-9 ? 'flat' : (d > 0) === higherBetter ? 'up' : 'down';
  const diff = percent ? `${d >= 0 ? '+' : ''}${(d * 100).toFixed(1)}pp` : `${d >= 0 ? '+' : ''}${d.toFixed(3)}`;
  return html`<div class="delta ${cls}"><span>${f(before)}</span><span class="arrow">→</span><b>${f(after)}</b><em>${diff}</em></div>`;
}

/* ---------------------------------------------------------------- 列表 */
function renderList() {
  setHtml($('#experiment-list'), experiments.length ? html`${experiments.map((e) => html`
    <button type="button" class="exp-item" data-exp="${e.id}" aria-pressed="${String(e.id === current)}">
      <span class="exp-item-top"><b class="mono">${e.id}</b><span class="chip ${STATUS_CHIP[e.status] || ''}">${STATUS[e.status] || e.status}</span></span>
      <span class="muted">${e.provider === 'demo' ? '离线验证' : fmt.model(e.model) || e.provider} · ${e.completed.before + e.completed.train + e.completed.after} / ${e.train_games + 2 * e.eval_games} 局 · ${fmt.date(e.created_at)}</span>
    </button>`)}`
    : html`<div class="empty"><p>暂无实验。</p></div>`);
}

async function list() {
  experiments = await api('api/experiments');
  if (!experiments.some((e) => e.id === current)) current = experiments[0]?.id || '';
  renderList();
  $('#lab-empty').hidden = Boolean(current);
  $('#experiment-detail').hidden = !current;
  if (current) await refresh();
}

/* ---------------------------------------------------------------- 详情 */
function render(data) {
  result = data;
  $('#lab-empty').hidden = true;
  $('#experiment-detail').hidden = false;
  const status = $('#lab-status');
  status.textContent = STATUS[data.status] || data.status;
  status.className = `chip ${STATUS_CHIP[data.status] || ''}`;
  $('#lab-id').textContent = data.id;
  $('#lab-source').textContent = data.provider === 'demo' ? '离线验证 · 非模型' : `${fmt.model(data.model) || '等待模型'}${data.generation?.reasoning_effort === 'max' ? ' · MAX' : ''}`;
  $('#lab-usage').textContent = `${fmt.int(data.stats.requests)} requests · ${fmt.int(data.stats.tokens)} tokens`;
  const mine = experiments.find((e) => e.id === data.id);
  if (mine) { Object.assign(mine, data); renderList(); }

  setHtml($('#lab-progress'), html`${Object.entries(STAGE).map(([stage, label]) => {
    const total = stage === 'train' ? data.train_games : data.eval_games;
    const done = data.completed[stage];
    const active = data.active?.stage === stage;
    return html`<div class="stage-card" ${active ? raw('data-active="1"') : ''} ${done === total ? raw('data-done="1"') : ''}>
      <span>${label}</span><strong>${done} <small>/ ${total}</small></strong><progress value="${done}" max="${total}" aria-label="${label}"></progress></div>`;
  })}`);
  $('#lab-active').textContent = data.active
    ? `${STAGE[data.active.stage]} · 第 ${data.active.index} 局。每个行动完成后保存；暂停会在当前请求结束后生效。`
    : '所有结果均来自已保存的对局；实验未完成时，前后差值只是部分结果。';
  $('#resume-experiment').disabled = data.status === 'completed' || data.status === 'running';
  $('#pause-experiment').disabled = data.status !== 'running';
  const dl = $('#download-summary');
  dl.disabled = false;
  dl.innerHTML = html`${icon('download', 15)} 下载结果`.text;
  showError(data.error);

  setHtml($('#player-results'), html`${data.players.map((p) => html`<tr>
    <td><b>${p.actor}号 · ${p.name}</b><div><span class="chip">${METHOD[p.method]}</span> <small class="muted">已学习 ${p.learned_games} 局</small></div></td>
    <td><span class="mono">${p.episodes}</span> 经历 / <span class="mono">${p.rules}</span> 规则</td>
    <td>${change(p.before.win_rate, p.after.win_rate)}<small class="muted">${p.before.wins}/${p.before.appearances} → ${p.after.wins}/${p.after.appearances} 胜 · 狼/预/民样本 ${['wolf', 'seer', 'villager'].map((r) => p.after.roles[r].n).join('/')}</small></td>
    <td>${change(p.before.good_vote_accuracy, p.after.good_vote_accuracy)}<small class="muted">${p.before.good_vote_n} → ${p.after.good_vote_n} 票</small></td>
    <td>${change(p.before.good_brier, p.after.good_brier, {higherBetter: false, percent: false})}<small class="muted">${p.before.brier_n} → ${p.after.brier_n} 个预测</small></td>
  </tr>`)}`);

  setHtml($('#method-results'), html`${Object.entries(data.methods).map(([method, s]) => html`<article class="method-card">
    <header><h3>${METHOD[method]}</h3><span class="muted">评测席次 ${s.before.appearances} → ${s.after.appearances}</span></header>
    <dl>
      <div><dt>阵营胜率</dt><dd>${change(s.before.win_rate, s.after.win_rate)}</dd></div>
      <div><dt>好人投狼率</dt><dd>${change(s.before.good_vote_accuracy, s.after.good_vote_accuracy)}</dd></div>
      <div><dt>Brier ↓</dt><dd>${change(s.before.good_brier, s.after.good_brier, {higherBetter: false, percent: false})}</dd></div>
    </dl>
    <div class="role-wins">${Object.entries(ROLE).map(([role, label]) => html`<span class="chip ${role}">${label} ${s.before.roles[role].wins}/${s.before.roles[role].n} → ${s.after.roles[role].wins}/${s.after.roles[role].n}</span>`)}</div>
  </article>`)}`);

  const groups = Object.entries(STAGE).map(([stage, label]) => {
    const games = data.games.filter((g) => g.stage === stage);
    return html`<div class="game-group"><h3>${label} <span class="muted">${games.filter((g) => g.status === 'completed').length}/${games.length}</span></h3>
      <div class="game-list">${games.map((g) => html`<div class="game-card" data-status="${g.status}">
        <div><b>第 ${g.index} 局</b><span class="chip ${STATUS_CHIP[g.status] || ''}">${STATUS[g.status] || g.status}</span></div>
        <small class="muted">seed ${g.seed}${g.decisions != null ? ` · 第 ${g.day} 天 · 已保存 ${g.decisions} 次行动` : ''}</small>
        ${g.game_id ? html`<a href="${appUrl(`?archive=${encodeURIComponent(g.game_id)}`)}">回放此局 →</a>` : ''}
      </div>`)}</div></div>`;
  });
  setHtml($('#experiment-games'), html`${groups}`);
  setHtml($('#limitations'), html`${data.limitations.map((s) => html`<li>${s}</li>`)}`);
}

async function memories() {
  const profiles = await api(`api/experiments/${encodeURIComponent(current)}/memories`);
  setHtml($('#memories'), html`${profiles.map((p) => html`<article class="memory-card">
    <header><h3>${p.actor}号 · ${p.name}</h3><span class="chip">${METHOD[p.method]}</span></header>
    <p class="muted">${p.personality}</p>
    <p class="memory-count"><b>${p.learned_games.length}</b> 局经历 · <b>${p.rules.length}</b> 条规则</p>
    <details>
      <summary>查看本人的记忆与规则</summary>
      <div class="memory-body">
      ${p.rules.map((r) => html`<section><span class="chip ${r.role}">${ROLE[r.role]}</span> <span class="muted mono">${r.game_id} · 事件 ${r.event_ids.join(', ')}</span>
        <p><b>教训：</b>${r.lesson}</p><p><b>下一次：</b>${r.strategy}</p></section>`)}
      ${p.episodes.map((e) => html`<section><span class="chip ${e.role}">${ROLE[e.role]}</span> <span class="chip ${e.won ? 'good' : ''}">${e.won ? '阵营获胜' : '未获胜'}</span> <span class="muted mono">${e.game_id}</span>
        ${e.actions.map((a) => html`<p>第 ${a.day} 天 / ${a.action}${a.target ? ' → ' + a.target + '号' : ''}：${a.reason}</p>`)}</section>`)}
      ${p.rules.length || p.episodes.length ? '' : html`<p class="muted">尚未学习。</p>`}
      </div>
    </details>
  </article>`)}`);
}

async function refresh() {
  if (!current || loading) return;
  loading = true;
  try {
    render(await api(`api/experiments/${encodeURIComponent(current)}`));
    history.replaceState(null, '', appUrl(`lab?experiment=${encodeURIComponent(current)}`));
    const signature = `${current}:${result.players.map((p) => `${p.learned_games}/${p.rules}`).join(',')}`;
    if (signature !== memorySignature) { await memories(); memorySignature = signature; }
  } catch (error) { showError(error.message); } finally { loading = false; }
}

/* ---------------------------------------------------------------- 事件 */
$('#refresh').innerHTML = icon('refresh', 18).text;
$('#archive-nav').addEventListener('click', () => { location.href = appUrl('#archives'); });

function updateCost() {
  const provider = $('#lab-provider').value;
  const total = Number($('#train-count').value || 0) + 2 * Number($('#eval-count').value || 0);
  $('#lab-cost').textContent = provider === 'demo'
    ? '离线模式只验证训练 / 评测流程，不使用记忆改变启发式策略，不能当作学习效果。'
    : `将运行约 ${total} 局对局，全程 MAX 推理，包含多次收费调用，运行时间较长。训练局顺序执行，评测最多两局并发。`;
}
['lab-provider', 'train-count', 'eval-count'].forEach((id) => $(`#${id}`).addEventListener('input', updateCost));
updateCost();

$('#experiment-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const button = $('#create-experiment');
  button.disabled = true;
  showError('');
  try {
    const data = await api('api/experiments', {
      provider: $('#lab-provider').value, train: Number($('#train-count').value),
      evaluate: Number($('#eval-count').value), seed: Number($('#lab-seed').value),
    });
    current = data.id;
    memorySignature = '';
    await list();
    toast('实验已创建并开始运行。');
  } catch (error) { showError(error.message); } finally { button.disabled = false; }
});
$('#experiment-list').addEventListener('click', (event) => {
  const b = event.target.closest('[data-exp]');
  if (!b || b.dataset.exp === current) return;
  current = b.dataset.exp; memorySignature = '';
  renderList(); refresh();
});
$('#refresh').addEventListener('click', () => list().catch((error) => showError(error.message)));
for (const action of ['resume', 'pause']) {
  $(`#${action}-experiment`).addEventListener('click', async () => {
    try { await api(`api/experiments/${encodeURIComponent(current)}/${action}`, {}); await refresh(); }
    catch (error) { showError(error.message); }
  });
}
$('#download-summary').addEventListener('click', () => downloadJson(result, `werewolf-learning-${current}.json`));
setInterval(() => { if (result?.status === 'running') refresh(); }, 3000);

api('api/config').then(() => setConnection(true)).catch(() => setConnection(false));
list().catch((error) => showError(error.message));
