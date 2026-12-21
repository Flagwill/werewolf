// Shared helpers for the game room and the learning lab.
// Everything user- or model-generated goes through `html` (auto-escaped) so
// generated speech can never become markup.

export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

// Deployment base derived from the module URL, so the same code works at /
// locally and under a reverse-proxy subpath such as /werewolf/.
export const APP_BASE = new URL('.', import.meta.url).pathname;
export function appUrl(path = '') {
  return APP_BASE + String(path ?? '').replace(/^\/+/, '');
}

const ESCAPES = {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'};
export const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (c) => ESCAPES[c]);

class Safe { constructor(text) { this.text = text; } toString() { return this.text; } }
const text = (value) => {
  if (value instanceof Safe) return value.text;
  if (Array.isArray(value)) return value.map(text).join('');
  if (value == null || value === false) return '';
  return esc(value);
};
export const raw = (value) => new Safe(String(value));
/** Tagged template: interpolations are escaped unless they are `html` results. */
export function html(strings, ...values) {
  let out = strings[0];
  values.forEach((value, i) => { out += text(value) + strings[i + 1]; });
  return new Safe(out);
}
/** Replace element content only when it changed (keeps scroll, selection and focus). */
const rendered = new WeakMap();
export function setHtml(element, safe) {
  const next = safe instanceof Safe ? safe.text : String(safe);
  if (rendered.get(element) === next) return false;
  element.innerHTML = next;
  rendered.set(element, next);
  return true;
}

export const ROLE = {wolf: '狼人', seer: '预言家', villager: '村民'};
export const ACTION = {kill: '夜间提名', inspect: '秘密查验', speak: '公开发言', vote: '秘密投票', night: '夜晚行动', finished: '对局结束'};
export const PHASE = {night: '夜晚行动', discussion: '白天讨论', defense: '平票辩护', vote: '放逐投票', finished: '对局结束'};
export const WINNER = {good: '好人阵营获胜', wolf: '狼人阵营获胜', draw: '平局'};
export const STYLE_COLORS = 6;

// 24x24 stroke icons (Lucide-style geometry, drawn locally: no network assets).
const ICONS = {
  moon: '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M6.3 17.7l-1.4 1.4M19.1 4.9l-1.4 1.4"/>',
  play: '<polygon points="6 3 20 12 6 21 6 3"/>',
  pause: '<rect x="14" y="4" width="4" height="16" rx="1"/><rect x="6" y="4" width="4" height="16" rx="1"/>',
  step: '<polygon points="5 4 15 12 5 20 5 4"/><path d="M19 5v14"/>',
  back: '<polygon points="19 20 9 12 19 4 19 20"/><path d="M5 19V5"/>',
  download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m7 10 5 5 5-5M12 15V3"/>',
  plus: '<path d="M5 12h14M12 5v14"/>',
  x: '<path d="M18 6 6 18M6 6l12 12"/>',
  eye: '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>',
  lock: '<rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
  archive: '<rect x="2" y="3" width="20" height="5" rx="1"/><path d="M4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8M10 12h4"/>',
  flask: '<path d="M10 2v7.5L4.5 19a2 2 0 0 0 1.7 3h11.6a2 2 0 0 0 1.7-3L14 9.5V2M8.5 2h7"/>',
  book: '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20V3H6.5A2.5 2.5 0 0 0 4 5.5v14ZM20 17v4H6.5A2.5 2.5 0 0 1 4 18.5"/>',
  dice: '<rect x="3" y="3" width="18" height="18" rx="3"/><circle cx="8" cy="8" r="1"/><circle cx="16" cy="16" r="1"/><circle cx="12" cy="12" r="1"/>',
  wolf: '<path d="M4 3l4 3h8l4-3v9c0 5-3.5 8-8 9-4.5-1-8-4-8-9V3Z"/><path d="M9 12.5h.01M15 12.5h.01M10.5 16.5h3"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
  message: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2Z"/>',
  vote: '<path d="m9 11 3 3 6-6"/><path d="M5 3h14v18l-4-3-3 3-3-3-4 3V3Z"/>',
  list: '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
  refresh: '<path d="M3 12a9 9 0 0 1 15-6.7L21 8M21 3v5h-5M21 12a9 9 0 0 1-15 6.7L3 16M3 21v-5h5"/>',
  check: '<path d="M20 6 9 17l-5-5"/>',
  alert: '<path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0ZM12 9v4M12 17h.01"/>',
  arrow: '<path d="M5 12h14M13 6l6 6-6 6"/>',
  chevron: '<path d="m9 6 6 6-6 6"/>',
  spark: '<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3Z"/>',
  home: '<path d="m3 11 9-8 9 8M5 10v10h14V10"/>',
};
export function icon(name, size = 18) {
  return raw(`<svg class="icon" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ''}</svg>`);
}

export async function api(path, data) {
  const response = await fetch(appUrl(path), data === undefined ? {} : {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)});
  let value = null;
  try { value = await response.json(); } catch { /* non-JSON error page */ }
  if (!response.ok) throw new Error(value?.error || '请求失败，请稍后重试。');
  return value;
}

export function download(path) {
  const link = document.createElement('a');
  link.href = appUrl(path); link.download = ''; link.click();
}
export function downloadJson(value, name) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], {type: 'application/json'}));
  const link = document.createElement('a');
  link.href = url; link.download = name; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

let toastTimer;
export function toast(message, kind = 'info') {
  const el = $('#toast');
  if (!el) return;
  el.textContent = message;
  el.dataset.kind = kind;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 4800);
}

export const fmt = {
  int: (n) => (n ?? 0).toLocaleString('zh-CN'),
  pct: (v) => (v == null ? '—' : `${(v * 100).toFixed(1)}%`),
  num: (v, digits = 3) => (v == null ? '—' : v.toFixed(digits)),
  date: (iso) => new Date(iso).toLocaleString('zh-CN', {month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit'}),
  model: (name) => String(name || '').split('/').pop(),
  id: (id) => `NO.${String(id || '').slice(0, 6).toUpperCase()}`,
};

const RULES = [
  ['隐藏身份', '六人局：2 狼人、1 预言家、3 村民。狼人知道队友；预言家知道自己的查验；村民只知道自己的身份。'],
  ['夜晚行动', '两名狼人依次提名非狼人，后者可见队友提案，多数票决定目标；同票取座位较小者。预言家查验其他存活玩家。夜晚同时结算，当夜出局的预言家仍可查验。'],
  ['讨论与投票', '沉浸模式逐日轮换首位，第二轮反向发言并回应点名追问；经典模式按座位发言。随后秘密投票，全部提交后同时公开；不能自投。最高票并列时，沉浸模式先让候选人各自 PK 辩护，再复投一次；仍并列则本日无人出局。出局者不公开身份。'],
  ['胜负判定', '狼人全灭，好人获胜；存活狼人不少于好人，狼人获胜。最多 8 天，达到上限则平局。终局揭晓身份。'],
  ['观察与证据', '切换视角仅改变观察者界面，不改变 AI 玩家获得的信息。主持人视角可查看私有行动和简短决策依据；这不是模型完整思考过程。实时对局自动保存在本机，可回放和导出。'],
  ['两种驱动', '真实模型模式中，所有发言和目标由 API 根据当时信息生成。离线演示使用启发式程序验证规则和界面，明确标注，不作为大模型实验结果。'],
];

/** Mounts the shared top bar, toast and rules dialog. `active` is game | lab. */
export function mountChrome(active) {
  const nav = (key, href, label, glyph) => html`<a class="nav-link" href="${href}" ${active === key ? raw('aria-current="page"') : ''}>${icon(glyph, 16)}<span>${label}</span></a>`;
  document.body.insertAdjacentHTML('afterbegin', html`
    <a class="skip" href="#main">跳到主要内容</a>
    <header class="appbar">
      <a class="brand" href="${appUrl('')}" aria-label="雾隐 · AI 狼人杀 首页">
        <svg class="brand-mark" viewBox="0 0 32 32" aria-hidden="true"><circle cx="16" cy="16" r="11" fill="none" stroke="currentColor" stroke-width="2"/><path d="M16 5a11 11 0 0 0 0 22z" fill="currentColor"/></svg>
        <span class="brand-text"><strong>雾隐</strong><small>AI WEREWOLF</small></span>
      </a>
      <nav class="nav" aria-label="主导航">
        ${nav('game', appUrl(''), '对局室', 'home')}
        ${nav('lab', appUrl('lab'), '学习实验室', 'flask')}
        <button class="nav-link" type="button" id="archive-nav">${icon('archive', 16)}<span>对局档案</span></button>
        <button class="nav-link" type="button" id="rules-nav">${icon('book', 16)}<span>规则</span></button>
      </nav>
      <div class="appbar-end">
        <span class="conn" id="conn" title="本地服务状态"><i></i><span>本地服务</span></span>
        <button class="icon-btn" type="button" id="theme-toggle" aria-label="切换明暗主题" title="切换明暗主题"></button>
      </div>
    </header>
    <dialog id="rules-dialog" class="dialog" aria-labelledby="rules-title">
      <div class="dialog-head"><div><p class="eyebrow">How it works</p><h2 id="rules-title">游戏规则</h2></div><button class="icon-btn" type="button" data-close aria-label="关闭">${icon('x')}</button></div>
      <ol class="rules">${RULES.map(([title, body]) => html`<li><b>${title}</b><p>${body}</p></li>`)}</ol>
      <p class="rules-note">快捷键：<kbd>N</kbd> 下一步 · <kbd>P</kbd> 自动/暂停 · <kbd>←</kbd><kbd>→</kbd> 回放前后一步 · <kbd>1</kbd>–<kbd>6</kbd> 玩家视角 · <kbd>0</kbd> 公开视角</p>
    </dialog>
    <div id="toast" class="toast" role="status" hidden></div>`.text);

  const themeButton = $('#theme-toggle');
  const paintTheme = () => {
    const dark = document.documentElement.dataset.theme !== 'light';
    themeButton.innerHTML = icon(dark ? 'sun' : 'moon').text;
    themeButton.setAttribute('aria-label', dark ? '切换到浅色主题' : '切换到深色主题');
  };
  paintTheme();
  themeButton.addEventListener('click', () => {
    const next = document.documentElement.dataset.theme === 'light' ? 'dark' : 'light';
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem('werewolf-theme', next); } catch { /* optional */ }
    paintTheme();
  });
  $('#rules-nav').addEventListener('click', () => $('#rules-dialog').showModal());
  wireDialogs();
}

/** Close buttons and backdrop clicks for every <dialog>. Safe to call again for new dialogs. */
export function wireDialogs(root = document) {
  $$('dialog', root).forEach((dialog) => {
    if (dialog.dataset.wired) return;
    dialog.dataset.wired = '1';
    dialog.addEventListener('click', (event) => {
      if (event.target.closest('[data-close]')) { dialog.close(); return; }
      if (event.target === dialog) {
        const r = dialog.getBoundingClientRect();
        if (event.clientX < r.left || event.clientX > r.right || event.clientY < r.top || event.clientY > r.bottom) dialog.close();
      }
    });
  });
}

export function setConnection(ok) {
  const el = $('#conn');
  if (!el) return;
  el.dataset.state = ok ? 'ok' : 'down';
  el.lastElementChild.textContent = ok ? '本地服务' : '服务未连接';
}
