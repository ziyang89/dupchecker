/* ============================================================================
   重复文件检查器 · 前端逻辑
   ----------------------------------------------------------------------------
   状态全部集中在 state 里，DOM 只负责显示：
   · 扫描 / 删除由 Rust 核心在后台线程执行，进度通过 Tauri 事件推回来；
   · 勾选、筛选、搜索、详情、删除确认都在这里完成；
   · 所有文案与交互流程与旧版 tkinter 界面保持一致。
   ========================================================================== */

'use strict';

const { invoke } = window.__TAURI__.core;
const { listen } = window.__TAURI__.event;
const appWindow = window.__TAURI__.window.getCurrentWindow();

// ------------------------------------------------------------------ 常量

const MIN_SIZES = [
  [0, '不限'],
  [1024, '1 KB'],
  [100 * 1024, '100 KB'],
  [1024 * 1024, '1 MB'],
  [10 * 1024 * 1024, '10 MB'],
];
const KEEP_POLICIES = [
  ['oldest', '最早修改的'],
  ['newest', '最新修改的'],
  ['short_name', '文件名最短的'],
  ['short_path', '路径最短的'],
];
const THEME_CHOICES = [
  ['system', '跟随系统'],
  ['light', '浅色'],
  ['dark', '深色'],
];
const REASON_TITLE = { hash: '内容相同', name: '名称相似' };

// 文件类型图标（按扩展名归类，颜色取 Arke 的标签色板，见 styles.css 里的 --k-* 变量）
const FILE_KINDS = [
  { cls: 'k-img', sym: 'i-img', exts: ['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp', 'svg', 'ico', 'heic', 'heif', 'tif', 'tiff', 'raw', 'cr2', 'cr3', 'nef', 'arw', 'dng', 'psd', 'ai'] },
  { cls: 'k-pdf', sym: 'i-file', exts: ['pdf'] },
  { cls: 'k-doc', sym: 'i-file', exts: ['doc', 'docx', 'rtf', 'odt', 'txt', 'md', 'log', 'wps'] },
  { cls: 'k-sheet', sym: 'i-sheet', exts: ['xls', 'xlsx', 'csv', 'ods', 'et'] },
  { cls: 'k-slide', sym: 'i-slide', exts: ['ppt', 'pptx', 'odp', 'dps'] },
  { cls: 'k-audio', sym: 'i-audio', exts: ['mp3', 'wav', 'flac', 'aac', 'm4a', 'ogg', 'wma', 'ape', 'mid'] },
  { cls: 'k-video', sym: 'i-video', exts: ['mp4', 'mkv', 'avi', 'mov', 'wmv', 'flv', 'webm', 'm4v', 'ts', 'mpg', 'mpeg', 'rmvb'] },
  { cls: 'k-archive', sym: 'i-archive', exts: ['zip', 'rar', '7z', 'tar', 'gz', 'bz2', 'xz', 'iso', 'cab'] },
  { cls: 'k-code', sym: 'i-code', exts: ['js', 'mjs', 'ts', 'tsx', 'jsx', 'json', 'html', 'htm', 'css', 'scss', 'py', 'rs', 'c', 'h', 'cpp', 'hpp', 'go', 'java', 'kt', 'cs', 'php', 'rb', 'sh', 'bat', 'cmd', 'ps1', 'xml', 'yml', 'yaml', 'toml', 'ini', 'cfg', 'sql'] },
  { cls: 'k-app', sym: 'i-app', exts: ['exe', 'msi', 'dll', 'com', 'scr', 'lnk'] },
];
const KIND_BY_EXT = new Map();
for (const k of FILE_KINDS) for (const e of k.exts) KIND_BY_EXT.set(e, k);
const DEFAULT_KIND = { cls: 'k-file', sym: 'i-file' };

function fileKind(name) {
  const i = name.lastIndexOf('.');
  if (i <= 0) return DEFAULT_KIND;
  return KIND_BY_EXT.get(name.slice(i + 1).toLowerCase()) || DEFAULT_KIND;
}

function kindIconHtml(name) {
  const k = fileKind(name);
  return `<svg class="ico file-kind ${k.cls}"><use href="#${k.sym}"/></svg>`;
}
const DETAIL_MIN_WINDOW = 1000;
const THUMB_MAX = 200;

// ------------------------------------------------------------------ 小工具

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const dictOf = (pairs) => Object.fromEntries(pairs);
const MIN_SIZE_NAME = dictOf(MIN_SIZES);
const KEEP_NAME = dictOf(KEEP_POLICIES);
const THEME_NAME = dictOf(THEME_CHOICES);

function esc(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function humanSize(n) {
  if (n == null || n < 0) return '-';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  let f = Number(n);
  while (f >= 1024 && i < units.length - 1) {
    f /= 1024;
    i += 1;
  }
  if (i === 0) return `${n} B`;
  return `${f.toFixed(1)} ${units[i]}`;
}

function fmtElapsed(seconds) {
  if (seconds < 60) return `${seconds.toFixed(1)} 秒`;
  return `${Math.floor(seconds / 60)} 分 ${Math.floor(seconds % 60)} 秒`;
}

const pad2 = (n) => String(n).padStart(2, '0');

function fmtMtime(ts) {
  const d = new Date(ts * 1000);
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}

function fmtMtimeFull(ts) {
  const d = new Date(ts * 1000);
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`;
}

function basename(path) {
  const i = Math.max(path.lastIndexOf('\\'), path.lastIndexOf('/'));
  return i >= 0 ? path.slice(i + 1) : path;
}

function dirname(path) {
  const i = Math.max(path.lastIndexOf('\\'), path.lastIndexOf('/'));
  if (i < 0) return '';
  if (i === 0) return path.slice(0, 1);
  return path.slice(0, i);
}

/** 文件夹相对扫描根目录的路径；根目录本身留空。 */
function relativeFolder(folder, root) {
  if (!root) return folder;
  const f = folder.replace(/[\\/]+$/, '');
  const r = root.replace(/[\\/]+$/, '');
  if (f.toLowerCase() === r.toLowerCase()) return '';
  if (f.toLowerCase().startsWith(r.toLowerCase() + '\\')) return f.slice(r.length + 1);
  if (f.toLowerCase().startsWith(r.toLowerCase() + '/')) return f.slice(r.length + 1);
  return folder;
}

/** 太长的名字掐掉中间，留着头尾。 */
function short(text, limit) {
  if (text.length <= limit) return text;
  const head = Math.floor((limit * 2) / 3);
  return text.slice(0, head) + '…' + text.slice(-(limit - head - 1));
}

// ------------------------------------------------------------------ 状态

const state = {
  settings: null,
  busy: null, // null | 'scan' | 'delete'
  pane: 'idle', // idle | scan | notice | results
  groups: [],
  groupSeq: 0,
  openState: new Map(), // gid -> bool
  checked: new Set(),
  sizeOf: new Map(),
  filterKind: 'all',
  search: '',
  stats: {},
  selectedKey: null, // 文件路径 或 "g:<gid>"
  notice: null,
  detailShown: false,
  statusText: '',
  statusJob: null,
  scanFolder: '',
  hashStage: null,
  hashFiles: 0,
  hashCur: null,
  speedSamples: [],
  deleteVerb: '',
  lastKeepPolicy: 'oldest',
  thumbs: new Map(),
  thumbSeq: 0,
  thumbPath: null,
  fileTypes: new Map(),
  saveJob: null,
  searchJob: null,
  resizeJob: null,
};

const darkQuery = window.matchMedia('(prefers-color-scheme: dark)');

// ------------------------------------------------------------------ 分组 / 勾选逻辑

function groupByGid(gid) {
  return state.groups.find((g) => g.gid === gid) || null;
}

function findFile(path) {
  for (const g of state.groups) {
    for (const f of g.files) if (f.path === path) return { g, f };
  }
  return null;
}

/** 按「保留」策略挑出建议保留的那一个文件。 */
function keeperOf(group, policy) {
  policy = policy || state.settings.keep;
  if (group._keeperPolicy === policy && group._keeper) return group._keeper;
  const files = group.files;
  let best = files[0];
  if (policy === 'newest') {
    best = [...files].sort((a, b) => b.mtime - a.mtime || a.path.length - b.path.length || (a.path < b.path ? -1 : a.path > b.path ? 1 : 0))[0];
  } else if (policy === 'short_name') {
    best = [...files].sort((a, b) => a.name.length - b.name.length || a.mtime - b.mtime || a.path.length - b.path.length || (a.path < b.path ? -1 : a.path > b.path ? 1 : 0))[0];
  } else if (policy === 'short_path') {
    best = [...files].sort((a, b) => a.path.length - b.path.length || a.mtime - b.mtime || (a.path < b.path ? -1 : a.path > b.path ? 1 : 0))[0];
  } else {
    best = files[0]; // 核心已经把最早修改的排在最前面
  }
  group._keeper = best;
  group._keeperPolicy = policy;
  return best;
}

/** 建议删除的文件：除了建议保留的那一个，其余都算。 */
function suggestPaths(group, policy) {
  const keeper = keeperOf(group, policy);
  return group.files.filter((f) => f !== keeper).map((f) => f.path);
}

/** 显示顺序：建议保留的放第一行，其余按原来的顺序。 */
function orderedFiles(group) {
  const keeper = keeperOf(group);
  return [keeper, ...group.files.filter((f) => f !== keeper)];
}

function isOpen(group) {
  const v = state.openState.get(group.gid);
  return v === undefined ? true : v;
}

function groupWaste(group) {
  const files = group.files;
  if (group.reason === 'hash') return files[0].size * (files.length - 1);
  return files.slice(1).reduce((s, f) => s + f.size, 0);
}

function visibleGroups() {
  return state.groups.filter((g) => state.filterKind === 'all' || g.reason === state.filterKind);
}

// ------------------------------------------------------------------ 主题与设置

function resolvedTheme() {
  const t = state.settings.theme;
  return t === 'system' ? (darkQuery.matches ? 'dark' : 'light') : t;
}

function applyTheme() {
  const resolved = resolvedTheme();
  document.documentElement.dataset.theme = resolved;
  $('#theme-quick-ico').setAttribute('href', resolved === 'dark' ? '#i-sun' : '#i-moon');
  $('#btn-theme-quick').title = resolved === 'dark' ? '切换到浅色' : '切换到深色';
  // 让系统亚克力底色也跟着换明暗（深色用深色亚克力）
  invoke('set_window_theme', { dark: resolved === 'dark' }).catch(() => {});
}

function persistSettings() {
  if (!state.settings) return;
  invoke('save_settings', { settings: state.settings }).catch(() => {});
}

function scheduleSave() {
  if (state.saveJob) clearTimeout(state.saveJob);
  state.saveJob = setTimeout(() => {
    state.saveJob = null;
    persistSettings();
  }, 180);
}

function readControlsIntoSettings() {
  const s = state.settings;
  s.folder = $('#path-input').value;
  s.recursive = $('#opt-recursive').checked;
  s.hash = $('#opt-hash').checked;
  s.name = $('#opt-name').checked;
  s.skip_system = $('#opt-skip-system').checked;
  s.threshold = Number($('#opt-threshold').value);
}

function applySettingsToControls() {
  const s = state.settings;
  $('#path-input').value = s.folder || '';
  $('#opt-recursive').checked = !!s.recursive;
  $('#opt-hash').checked = !!s.hash;
  $('#opt-name').checked = !!s.name;
  $('#opt-skip-system').checked = !!s.skip_system;
  $('#opt-threshold').value = s.threshold;
  updateThresholdUI();
  updateMenuLabels();
  $('#advanced-row').hidden = !s.advanced;
  $('#btn-advanced').classList.toggle('open', !!s.advanced);
  $('#advanced-label').textContent = s.advanced ? '收起选项' : '高级选项';
  updatePathClear();
}

function updateThresholdUI() {
  const v = Number($('#opt-threshold').value);
  $('#threshold-value').textContent = `${v}%`;
  $('#threshold-fill').style.width = `${((v - 50) / 45) * 100}%`;
}

function updateMenuLabels() {
  const s = state.settings;
  $('#min-size-value').textContent = MIN_SIZE_NAME[s.min_size] ?? '不限';
  $('#keep-value').textContent = KEEP_NAME[s.keep] ?? '最早修改的';
  $('#theme-value').textContent = THEME_NAME[s.theme] ?? '跟随系统';
}

function updatePathClear() {
  $('#path-clear').hidden = !$('#path-input').value;
}

function markInvalidPath(on) {
  const field = $('#path-field');
  field.classList.remove('invalid');
  if (on) {
    // 重新触发抖动动画
    void field.offsetWidth;
    field.classList.add('invalid');
  }
}

// ------------------------------------------------------------------ 状态栏

function setStatus(text, transient = false) {
  const line = $('#status-line');
  if (state.statusJob) {
    clearTimeout(state.statusJob);
    state.statusJob = null;
  }
  if (!transient) {
    state.statusText = text;
  } else if (text !== state.statusText) {
    state.statusJob = setTimeout(() => {
      state.statusJob = null;
      line.textContent = state.statusText;
      line.classList.remove('transient');
    }, 4000);
  }
  line.textContent = text;
  line.classList.toggle('transient', transient && text !== state.statusText);
}

let toastJob = null;
function showToast(text) {
  const el = $('#toast');
  el.textContent = text;
  el.hidden = false;
  if (toastJob) clearTimeout(toastJob);
  toastJob = setTimeout(() => {
    toastJob = null;
    el.hidden = true;
  }, 1800);
}

// ------------------------------------------------------------------ 弹窗

let activeModal = null;

function openDialog({ title, icon = 'i-info', iconTone = 'info', body, buttons, defaultIndex = 0, cancelValue = null, allowOverlayClose = true }) {
  return new Promise((resolve) => {
    if (activeModal) closeModal(activeModal.cancelValue);
    const overlay = document.createElement('div');
    overlay.className = 'modal-overlay';
    overlay.innerHTML = `
      <div class="modal" role="dialog" aria-modal="true">
        <div class="modal-head">
          <div class="modal-icon ${iconTone}"><svg class="ico"><use href="#${icon}"/></svg></div>
          <div class="modal-title"></div>
        </div>
        <div class="modal-body"></div>
        <div class="modal-foot"></div>
      </div>`;
    $('.modal-title', overlay).textContent = title;
    const bodyEl = $('.modal-body', overlay);
    if (typeof body === 'function') body(bodyEl);
    else if (typeof body === 'string') bodyEl.innerHTML = body;
    const foot = $('.modal-foot', overlay);
    let defaultBtn = null;
    buttons.forEach((b, i) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = `btn ${b.variant || 'ghost'}`;
      btn.textContent = b.label;
      btn.addEventListener('click', () => closeModal(b.value));
      foot.appendChild(btn);
      if (i === defaultIndex) defaultBtn = btn;
    });
    activeModal = { resolve, overlay, cancelValue, allowOverlayClose };
    $('#modal-root').appendChild(overlay);
    if (defaultBtn) defaultBtn.focus();
    overlay.addEventListener('mousedown', (e) => {
      if (e.target === overlay && activeModal && activeModal.overlay === overlay && allowOverlayClose) {
        closeModal(cancelValue);
      }
    });
  });
}

function closeModal(value) {
  if (!activeModal) return;
  const m = activeModal;
  activeModal = null;
  m.overlay.remove();
  m.resolve(value);
}

function cancelActiveModal() {
  if (activeModal) closeModal(activeModal.cancelValue);
}

function showAlert({ title, message, tone = 'info' }) {
  const icons = {
    error: ['i-warn', 'danger'],
    warning: ['i-warn', 'warn'],
    info: ['i-info', 'info'],
    ok: ['i-ok', 'ok'],
  };
  const [icon, iconTone] = icons[tone] || icons.info;
  return openDialog({
    title,
    icon,
    iconTone,
    body: (body) => {
      const p = document.createElement('p');
      p.style.whiteSpace = 'pre-line';
      p.textContent = message;
      body.appendChild(p);
    },
    buttons: [{ label: '好的', value: true, variant: 'accent' }],
    defaultIndex: 0,
  });
}

// ------------------------------------------------------------------ 下拉菜单 / 右键菜单

let activePopover = null;
const ctxMenu = $('#context-menu');

function closePopover() {
  if (activePopover) {
    activePopover.remove();
    activePopover = null;
  }
}

function openPopover(anchor, options, current, onPick) {
  closePopover();
  closeContextMenu();
  const el = document.createElement('div');
  el.className = 'popover';
  for (const [value, text] of options) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = value === current ? 'selected' : '';
    b.innerHTML = `<span>${esc(text)}</span><svg class="ico tick"><use href="#i-check"/></svg>`;
    b.addEventListener('click', (e) => {
      e.stopPropagation();
      closePopover();
      onPick(value);
    });
    el.appendChild(b);
  }
  document.body.appendChild(el);
  const r = anchor.getBoundingClientRect();
  const pr = el.getBoundingClientRect();
  const left = Math.min(r.left, window.innerWidth - pr.width - 8);
  let top = r.bottom + 6;
  if (top + pr.height > window.innerHeight - 8) top = r.top - pr.height - 6;
  el.style.left = `${Math.max(8, left)}px`;
  el.style.top = `${Math.max(8, top)}px`;
  activePopover = el;
}

function closeContextMenu() {
  ctxMenu.hidden = true;
  ctxMenu.innerHTML = '';
}

function showContextMenu(x, y, items) {
  closePopover();
  ctxMenu.innerHTML = '';
  for (const it of items) {
    if (it.sep) {
      const s = document.createElement('div');
      s.className = 'sep';
      ctxMenu.appendChild(s);
      continue;
    }
    const b = document.createElement('button');
    b.type = 'button';
    if (it.danger) b.classList.add('danger');
    b.innerHTML = `${it.icon ? `<svg class="ico"><use href="#${it.icon}"/></svg>` : ''}<span>${esc(it.label)}</span>`;
    b.addEventListener('click', (e) => {
      e.stopPropagation();
      closeContextMenu();
      it.action();
    });
    ctxMenu.appendChild(b);
  }
  ctxMenu.hidden = false;
  const r = ctxMenu.getBoundingClientRect();
  const left = Math.max(8, Math.min(x, window.innerWidth - r.width - 8));
  const top = Math.max(8, Math.min(y, window.innerHeight - r.height - 8));
  ctxMenu.style.left = `${left}px`;
  ctxMenu.style.top = `${top}px`;
}

// ------------------------------------------------------------------ 面板切换

function setPane(kind) {
  state.pane = kind;
  for (const k of ['idle', 'scan', 'notice', 'results']) {
    $(`#pane-${k}`).hidden = k !== kind;
  }
  if (kind === 'results') updateDetailLayout();
}

function showNotice(role, title, lines) {
  state.notice = { role, title, lines };
  $('#notice-halo').className = `notice-halo ${role === 'ok' ? '' : role}`;
  $('#notice-ico').setAttribute('href', { ok: '#i-ok', muted: '#i-info', danger: '#i-warn' }[role] || '#i-info');
  $('#notice-title').textContent = title;
  const box = $('#notice-lines');
  box.innerHTML = '';
  lines.forEach((line, i) => {
    const d = document.createElement('div');
    if (i > 0) d.className = 'line-faint';
    d.textContent = line;
    box.appendChild(d);
  });
  setPane('notice');
}

// ------------------------------------------------------------------ 忙碌状态与按钮

function setBusy(task) {
  state.busy = task;
  const busy = !!task;
  for (const id of ['#btn-browse', '#opt-recursive', '#opt-hash', '#opt-name', '#opt-skip-system']) {
    $(id).disabled = busy;
  }
  $('#path-input').disabled = busy;
  const scanning = task === 'scan';
  $('#btn-scan').classList.toggle('is-stop', scanning);
  $('#scan-label').textContent = scanning ? '停止扫描' : '开始扫描';
  $('#scan-ico').setAttribute('href', scanning ? '#i-stop' : '#i-play');
  syncOptions();
  syncActions();
}

function syncOptions() {
  const on = $('#opt-name').checked && !state.busy;
  $('#opt-threshold').disabled = !on;
  $('#threshold-group').classList.toggle('disabled', !on);
}

function syncActions() {
  const count = state.checked.size;
  const summary = $('#summary');
  if (count) {
    let size = 0;
    for (const p of state.checked) size += state.sizeOf.get(p) || 0;
    summary.innerHTML = `已勾选 ${count} 个文件，可释放约 <b class="hl">${esc(humanSize(size))}</b>`;
    summary.classList.add('has');
  } else {
    summary.textContent = '还没有勾选任何文件';
    summary.classList.remove('has');
  }
  const permanent = $('#opt-permanent').checked;
  const verb = permanent ? '永久删除' : '移入回收站';
  $('#delete-label').textContent = count ? `${verb} (${count < 1000 ? count : '999+'})` : verb;
  const btn = $('#btn-delete');
  btn.classList.toggle('danger', permanent);
  const canEdit = state.groups.length > 0 && !state.busy;
  for (const id of ['#btn-suggest', '#btn-invert', '#btn-clear']) $(id).disabled = !canEdit;
  btn.disabled = !(canEdit && count > 0);
}

// ------------------------------------------------------------------ 扫描

async function onBrowse() {
  if (state.busy) return;
  const start = $('#path-input').value.trim();
  let folder = null;
  try {
    folder = await invoke('pick_folder', { initial: start });
  } catch (err) {
    folder = null;
  }
  if (folder) {
    $('#path-input').value = folder;
    state.settings.folder = folder;
    $('#path-field').classList.remove('invalid');
    updatePathClear();
    setStatus('已选择文件夹，按「开始扫描」或 F5 开始。', true);
  }
}

async function onScan() {
  if (state.busy === 'scan') {
    cancelScan();
    return;
  }
  if (state.busy) return;
  const input = $('#path-input');
  const folder = input.value.trim().replace(/^"+|"+$/g, '');
  if (!folder) {
    setStatus('请先选择要检查的文件夹。', true);
    markInvalidPath(true);
    input.focus();
    return;
  }
  readControlsIntoSettings();
  const s = state.settings;
  const options = {
    folder,
    recursive: s.recursive,
    hash: s.hash,
    name: s.name,
    threshold: s.threshold / 100,
    min_size: s.min_size,
    skip_system: s.skip_system,
  };
  let absFolder;
  try {
    // 先只做校验：校验不过时结果区保持原样，不丢当前扫描结果
    absFolder = await invoke('validate_scan', { options });
  } catch (err) {
    const msg = String(err);
    if (msg.includes('至少要打开一个')) showAlert({ title: '提示', message: msg, tone: 'info' });
    else showAlert({ title: '重复文件检查器', message: msg, tone: 'error' });
    return;
  }
  $('#path-field').classList.remove('invalid');
  $('#path-input').value = absFolder;
  state.settings.folder = absFolder;
  persistSettings();

  state.groups = [];
  state.checked = new Set();
  state.openState = new Map();
  state.sizeOf = new Map();
  state.groupSeq = 0;
  state.filterKind = 'all';
  state.search = '';
  state.selectedKey = null;
  state.notice = null;
  state.lastKeepPolicy = s.keep;
  state.speedSamples = [];
  state.hashStage = null;
  state.hashFiles = 0;
  state.hashCur = null;
  state.scanFolder = absFolder;
  $('#search-input').value = '';

  // 扫描页初始化
  $('#scan-title').textContent = '准备中';
  $('#scan-percent').textContent = '0%';
  $('#scan-percent').classList.remove('unknown');
  $('#scan-progress').classList.remove('indeterminate');
  $('#scan-fill').style.width = '0%';
  $('#scan-line1').textContent = '';
  $('#scan-line2').textContent = '';
  $('#btn-cancel-scan').disabled = false;
  $('#scan-spinner').classList.remove('quiet');
  setPane('scan');
  setBusy('scan');
  syncActions();
  // 界面已经切到扫描页之后再让核心开始，这样「瞬间扫完」的完成事件也不会抢跑
  try {
    await invoke('start_scan', { options });
  } catch (err) {
    msgError(String(err));
  }
}

function cancelScan() {
  if (state.busy !== 'scan') return;
  if ($('#btn-cancel-scan').disabled) return;
  invoke('cancel_scan').catch(() => {});
  if (state.pane === 'scan') {
    $('#scan-title').textContent = '正在停止…';
    $('#btn-cancel-scan').disabled = true;
  }
}

function msgProgress(p) {
  if (state.pane !== 'scan') return;
  const bar = $('#scan-progress');
  const fill = $('#scan-fill');
  const percent = $('#scan-percent');
  if (p.stage === 'collect') {
    bar.classList.add('indeterminate');
    percent.textContent = '—';
    percent.classList.add('unknown');
    $('#scan-title').textContent = '正在收集文件';
    $('#scan-line1').textContent = `已发现 ${p.done} 个文件`;
    $('#scan-line2').textContent = p.current ? short(basename(p.current), 46) : '';
  } else if (p.stage === 'hash' || p.stage === 'verify') {
    bar.classList.remove('indeterminate');
    percent.classList.remove('unknown');
    const frac = p.total ? p.done / p.total : 1;
    fill.style.width = `${(frac * 100).toFixed(1)}%`;
    percent.textContent = `${Math.floor(frac * 100)}%`;
    if (p.stage !== state.hashStage) {
      state.hashStage = p.stage;
      state.hashCur = null;
      state.hashFiles = 0;
      state.speedSamples = [];
    }
    $('#scan-title').textContent = p.stage === 'hash' ? '正在比对文件内容' : '正在逐字节确认';
    if (p.current !== state.hashCur) {
      state.hashCur = p.current;
      state.hashFiles += 1;
    }
    const now = performance.now() / 1000;
    state.speedSamples.push([now, p.done]);
    while (state.speedSamples.length > 2 && now - state.speedSamples[0][0] > 2.0) state.speedSamples.shift();
    const [t0, d0] = state.speedSamples[0];
    const speed = now - t0 >= 0.5 ? (p.done - d0) / (now - t0) : 0;
    $('#scan-line1').textContent = `${p.total ? Math.floor((p.done * 100) / p.total) : 0}% · 已读取 ${humanSize(p.done)} / 共 ${humanSize(p.total)} · 第 ${state.hashFiles} 个文件`;
    const parts = [];
    if (p.current) parts.push(short(basename(p.current), 46));
    if (speed) parts.push(`${humanSize(speed)}/秒`);
    if (speed > 100000) parts.push(`预计剩余 ${fmtElapsed((p.total - p.done) / speed)}`);
    $('#scan-line2').textContent = parts.join(' · ');
  } else if (p.stage === 'name') {
    bar.classList.add('indeterminate');
    percent.textContent = '—';
    percent.classList.add('unknown');
    $('#scan-title').textContent = '正在比对文件名';
    $('#scan-line1').textContent = '找出名字相同或相近的文件';
    $('#scan-line2').textContent = '';
  } else if (p.stage === 'done') {
    bar.classList.remove('indeterminate');
    fill.style.width = '100%';
    percent.classList.remove('unknown');
    percent.textContent = '100%';
  }
}

function msgDone(payload) {
  const { result, elapsed, folder } = payload;
  setBusy(null);
  state.groups = result.groups || [];
  state.groupSeq = 0;
  for (const g of state.groups) {
    g.gid = ++state.groupSeq;
    g._keeper = null;
    g._keeperPolicy = null;
    state.openState.set(g.gid, true);
  }
  state.stats = {
    folder: folder || state.scanFolder || '',
    elapsed,
    totalFiles: result.total_files,
    unreadable: result.unreadable,
    cloudOnly: result.cloud_only,
  };
  state.sizeOf = new Map();
  for (const g of state.groups) for (const f of g.files) state.sizeOf.set(f.path, f.size);
  // 内容完全相同的组按建议预先勾好；只是名字相似的组默认不动，等用户自己确认
  for (const g of state.groups) {
    if (g.reason === 'hash') for (const path of suggestPaths(g)) state.checked.add(path);
  }
  const unreadable = state.stats.unreadable;
  if (!state.groups.length) {
    const notes = [`共检查 ${state.stats.totalFiles} 个文件 · 用时 ${fmtElapsed(elapsed)}`];
    if (unreadable) notes[0] += ` · ${unreadable} 个文件无法读取，已跳过`;
    if (state.stats.cloudOnly) notes.push(`另有 ${state.stats.cloudOnly} 个文件只存在于云端，没有比对内容，以免触发下载。`);
    showNotice('ok', '没有发现重复文件', notes);
    setStatus('没有发现重复文件。');
  } else {
    state.notice = null;
    state.selectedKey = null;
    setPane('results');
    renderHeader();
    renderTree();
    setStatus(`共检查 ${state.stats.totalFiles} 个文件，用时 ${fmtElapsed(elapsed)}${unreadable ? ` · ${unreadable} 个文件无法读取` : ''}`);
  }
  syncActions();
}

function msgCancelled() {
  setBusy(null);
  showNotice('muted', '已停止扫描', ['文件没有任何改动。']);
  setStatus('已停止扫描。');
}

function msgError(text) {
  setBusy(null);
  showNotice('danger', '扫描出错', [String(text)]);
  setStatus('扫描出错。');
}

// ------------------------------------------------------------------ 结果区渲染

function renderHeader() {
  const groups = visibleGroups();
  const releasable = groups.every((g) => g.reason === 'hash');
  $('#stat-groups').textContent = String(groups.length);
  $('#stat-waste-label').textContent = releasable ? '可释放' : '最多可释放';
  $('#stat-waste').textContent = humanSize(groups.reduce((s, g) => s + g.waste, 0));
  const counts = { all: state.groups.length, hash: 0, name: 0 };
  for (const g of state.groups) counts[g.reason] = (counts[g.reason] || 0) + 1;
  for (const btn of $$('#filter-pills .pill')) {
    const kind = btn.dataset.filter;
    btn.classList.toggle('active', kind === state.filterKind);
    const badge = $(`[data-count="${kind}"]`, btn);
    if (badge) badge.textContent = String(counts[kind] || 0);
  }
  syncFoldButton(groups);
}

function syncFoldButton(groups) {
  groups = groups || visibleGroups();
  const opened = groups.some((g) => isOpen(g));
  $('#fold-label').textContent = opened ? '全部折叠' : '全部展开';
}

function setFilter(kind) {
  if (state.busy) return;
  state.filterKind = kind;
  renderHeader();
  renderTree();
}

function renderTree() {
  if (state.pane !== 'results') return;
  const tree = $('#tree');
  const scroll = $('#table-scroll');
  const first = scroll.scrollTop;
  tree.innerHTML = '';
  const frag = document.createDocumentFragment();
  const needle = state.search;
  let rows = 0;
  for (const g of state.groups) {
    if (state.filterKind !== 'all' && g.reason !== state.filterKind) continue;
    const files = orderedFiles(g).filter((f) => !needle || f.path.toLowerCase().includes(needle));
    if (!files.length) continue;
    frag.appendChild(renderGroupRow(g));
    rows += 1;
    if (isOpen(g)) {
      for (const f of files) {
        frag.appendChild(renderFileRow(g, f));
        rows += 1;
      }
    }
  }
  tree.appendChild(frag);
  scroll.scrollTop = first;
  $('#no-match').hidden = rows > 0;
  syncFoldButton();
  // 选中项可能已不在列表里：还在就重新标上，不在就清掉
  if (state.selectedKey && keyExists(state.selectedKey)) {
    const el = $$('#tree .row').find((r) => rowKey(r) === state.selectedKey);
    if (el) el.classList.add('selected');
    else state.selectedKey = null;
  } else {
    state.selectedKey = null;
  }
  refreshDetail();
}

function keyExists(key) {
  if (!key) return false;
  if (key.startsWith('g:')) return !!groupByGid(Number(key.slice(2)));
  return !!findFile(key);
}

function rowKey(el) {
  return el.dataset.kind === 'group' ? `g:${el.dataset.gid}` : el.dataset.path;
}

function groupCheckState(g) {
  const suggested = suggestPaths(g);
  const hit = suggested.filter((p) => state.checked.has(p)).length;
  return hit === 0 ? 'off' : hit === suggested.length ? 'on' : 'mixed';
}

function checkboxHtml(stateName) {
  return `<button class="checkbox" tabindex="-1" role="checkbox" aria-checked="${stateName === 'on'}" data-state="${stateName}">
      <svg class="ico ck-check"><use href="#i-check"/></svg>
      <svg class="ico ck-dash"><use href="#i-dash"/></svg>
    </button>`;
}

function renderGroupRow(g) {
  const el = document.createElement('div');
  const selected = state.selectedKey === `g:${g.gid}`;
  el.className = `row group-row group-${g.reason}${isOpen(g) ? '' : ' collapsed'}${selected ? ' selected' : ''}`;
  el.dataset.kind = 'group';
  el.dataset.gid = String(g.gid);
  el.setAttribute('role', 'treeitem');
  el.setAttribute('aria-expanded', String(isOpen(g)));
  el.innerHTML = `
    <button class="chev-btn" tabindex="-1" aria-label="折叠或展开"><svg class="ico"><use href="#i-chevron"/></svg></button>
    ${checkboxHtml(groupCheckState(g))}
    <svg class="ico group-ico"><use href="#${g.reason === 'hash' ? 'i-docs' : 'i-approx'}"/></svg>
    <span class="group-title">${esc(REASON_TITLE[g.reason])}</span>
    <span class="group-count">· ${g.files.length} 个文件</span>
    <span class="group-spacer"></span>
    <span class="group-waste">${g.reason === 'hash' ? '可释放' : '最多可释放'} ${humanSize(g.waste)}</span>`;
  return el;
}

function renderFileRow(g, f) {
  const checked = state.checked.has(f.path);
  const keeper = f === keeperOf(g);
  const selected = state.selectedKey === f.path;
  const el = document.createElement('div');
  el.className = `row file-row${checked ? ' checked' : ''}${keeper ? ' keeper' : ''}${selected ? ' selected' : ''}`;
  el.dataset.kind = 'file';
  el.dataset.gid = String(g.gid);
  el.dataset.path = f.path;
  el.setAttribute('role', 'treeitem');
  const folder = relativeFolder(dirname(f.path), state.stats.folder);
  el.innerHTML = `
    <span class="cell-name">
      ${checkboxHtml(checked ? 'on' : 'off')}
      ${kindIconHtml(f.name)}
      <span class="fname" title="${esc(f.path)}">${esc(f.name)}</span>
      ${keeper ? '<svg class="ico keep-ico" aria-label="建议保留"><use href="#i-check"/></svg>' : ''}
    </span>
    <span class="cell-size">${humanSize(f.size)}</span>
    <span class="cell-mtime">${fmtMtime(f.mtime)}</span>
    <span class="cell-folder" title="${esc(dirname(f.path))}">${esc(folder || '（根目录）')}</span>`;
  return el;
}

function paintGroup(gid) {
  const g = groupByGid(gid);
  if (!g) return;
  const gEl = $(`#tree .group-row[data-gid="${gid}"]`);
  if (gEl) {
    const cbState = groupCheckState(g);
    const cb = $('.checkbox', gEl);
    cb.dataset.state = cbState;
    cb.setAttribute('aria-checked', String(cbState === 'on'));
  }
  const keeper = keeperOf(g);
  for (const el of $$(`#tree .file-row[data-gid="${gid}"]`)) {
    const path = el.dataset.path;
    const f = g.files.find((x) => x.path === path);
    const checked = state.checked.has(path);
    el.classList.toggle('checked', checked);
    el.classList.toggle('keeper', !!f && f === keeper);
    const cb = $('.checkbox', el);
    if (cb) {
      cb.dataset.state = checked ? 'on' : 'off';
      cb.setAttribute('aria-checked', String(checked));
    }
  }
}

// ------------------------------------------------------------------ 选择与详情

function selectKey(key, opts = {}) {
  state.selectedKey = key || null;
  for (const el of $$('#tree .row.selected')) el.classList.remove('selected');
  if (key) {
    const el = $$('#tree .row').find((r) => rowKey(r) === key);
    if (el) {
      el.classList.add('selected');
      if (opts.scroll) el.scrollIntoView({ block: 'nearest' });
    } else {
      state.selectedKey = null;
    }
  }
  refreshDetail();
}

function updateDetailLayout() {
  if (state.pane !== 'results') return;
  const tooNarrow = window.innerWidth < DETAIL_MIN_WINDOW;
  const show = state.settings.detail && !tooNarrow;
  const panel = $('#detail-panel');
  const was = !panel.hidden;
  panel.hidden = !show;
  state.detailShown = show;
  const btn = $('#btn-detail-toggle');
  $('#detail-toggle-label').textContent = show ? '隐藏详情' : '显示详情';
  btn.disabled = tooNarrow;
  btn.classList.toggle('active', show);
  if (show && !was) refreshDetail();
}

function toggleDetail() {
  if (window.innerWidth < DETAIL_MIN_WINDOW) return;
  state.settings.detail = !state.settings.detail;
  persistSettings();
  updateDetailLayout();
}

function previewHeight(panelHeight) {
  const spare = panelHeight - 252;
  if (spare >= THUMB_MAX) return THUMB_MAX;
  return spare >= 96 ? spare : 0;
}

function refreshDetail() {
  const panel = $('#detail-panel');
  if (state.pane !== 'results' || !state.detailShown) return;
  const panelHeight = panel.clientHeight;
  panel.innerHTML = '';
  const key = state.selectedKey;
  if (!key) {
    const hint = document.createElement('div');
    hint.className = 'detail-hint';
    hint.textContent = '选中一个文件，这里会显示预览和详细信息。';
    panel.appendChild(hint);
    return;
  }
  if (key.startsWith('g:')) {
    const g = groupByGid(Number(key.slice(2)));
    if (g) renderGroupDetail(panel, g);
    else panel.appendChild(detailHint());
    return;
  }
  const found = findFile(key);
  if (!found) {
    panel.appendChild(detailHint());
    return;
  }
  renderFileDetail(panel, found.g, found.f, panelHeight);
}

function detailHint() {
  const hint = document.createElement('div');
  hint.className = 'detail-hint';
  hint.textContent = '选中一个文件，这里会显示预览和详细信息。';
  return hint;
}

function renderFileDetail(panel, g, f, panelHeight) {
  const reason = document.createElement('span');
  reason.className = `detail-reason ${g.reason}`;
  reason.textContent = REASON_TITLE[g.reason];
  panel.appendChild(reason);

  const side = previewHeight(panelHeight);
  let previewBox = null;
  if (side > 0) {
    previewBox = document.createElement('div');
    previewBox.className = 'preview-box';
    previewBox.style.height = `${side}px`;
    previewBox.innerHTML = `<div class="placeholder"><svg class="ico"><use href="#i-doc"/></svg></div>`;
    panel.appendChild(previewBox);
  }

  const name = document.createElement('div');
  name.className = 'detail-name';
  name.innerHTML = `${kindIconHtml(f.name)}<span class="detail-name-text"></span>`;
  name.querySelector('.detail-name-text').textContent = f.name;
  panel.appendChild(name);

  const meta = document.createElement('div');
  meta.className = 'detail-meta';
  const cachedType = state.fileTypes.get(f.path);
  meta.textContent = `${cachedType || '文件'} · ${humanSize(f.size)}`;
  panel.appendChild(meta);
  if (!cachedType) {
    invoke('file_type', { path: f.path })
      .then((t) => {
        state.fileTypes.set(f.path, t);
        if (state.selectedKey === f.path && meta.isConnected) meta.textContent = `${t} · ${humanSize(f.size)}`;
      })
      .catch(() => {});
  }

  const keeper = f === keeperOf(g);
  const checked = state.checked.has(f.path);
  const pill = document.createElement('span');
  if (keeper) {
    pill.className = 'state-pill ok';
    pill.textContent = '建议保留这个文件';
  } else if (checked) {
    pill.className = 'state-pill danger';
    pill.textContent = '已勾选，将被删除';
  } else {
    pill.className = 'state-pill muted';
    pill.textContent = '保留，不删除';
  }
  panel.appendChild(pill);

  const rows = [
    ['修改时间', fmtMtimeFull(f.mtime)],
    ['位置', relativeFolder(dirname(f.path), state.stats.folder) || '（根目录）'],
  ];
  if (f.hash) rows.push(['SHA-256', `${f.hash.slice(0, 16)}…`]);
  const grid = document.createElement('div');
  grid.className = 'info-grid';
  for (const [k, v] of rows) {
    const kEl = document.createElement('span');
    kEl.className = 'info-key';
    kEl.textContent = k;
    const vEl = document.createElement('span');
    vEl.className = 'info-val';
    vEl.textContent = v;
    grid.appendChild(kEl);
    grid.appendChild(vEl);
  }
  panel.appendChild(grid);

  const actions = document.createElement('div');
  actions.className = 'detail-actions';
  actions.appendChild(actionButton('打开', 'i-open', () => openFile(f.path)));
  actions.appendChild(actionButton('所在位置', 'i-reveal', () => revealFile(f.path)));
  actions.appendChild(actionButton('复制路径', 'i-copy', () => copyPath(f.path)));
  panel.appendChild(actions);

  if (previewBox) loadThumb(previewBox, f.path, side);
}

function actionButton(label, icon, onClick) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'btn ghost small';
  b.innerHTML = `<svg class="ico"><use href="#${icon}"/></svg><span>${esc(label)}</span>`;
  b.addEventListener('click', onClick);
  return b;
}

function renderGroupDetail(panel, g) {
  const identical = g.reason === 'hash';
  const title = document.createElement('div');
  title.className = `detail-group-title ${g.reason}`;
  title.textContent = REASON_TITLE[g.reason];
  panel.appendChild(title);

  const meta = document.createElement('div');
  meta.className = 'detail-meta';
  meta.textContent = `${g.files.length} 个文件 · ${identical ? '可释放' : '最多可释放'} ${humanSize(g.waste)}`;
  panel.appendChild(meta);

  const desc = document.createElement('div');
  desc.className = 'detail-desc';
  desc.textContent = identical
    ? '这些文件的内容逐字节相同，保留其中任意一份即可，其余的删掉不会丢数据。'
    : '这些文件只是名字相近，内容很可能并不相同，所以默认没有勾选。请逐个确认后再决定删哪些。';
  panel.appendChild(desc);

  const actions = document.createElement('div');
  actions.className = 'detail-actions';
  const suggested = suggestPaths(g);
  const applied = suggested.every((p) => state.checked.has(p));
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'btn ghost small';
  b.textContent = applied ? '整组保留' : `勾选其余 ${suggested.length} 个`;
  b.addEventListener('click', () => toggleGroup(g));
  actions.appendChild(b);
  panel.appendChild(actions);
}

function loadThumb(box, path, side) {
  const seq = ++state.thumbSeq;
  state.thumbPath = path;
  if (state.thumbs.has(path)) {
    showThumb(box, state.thumbs.get(path));
    return;
  }
  const size = Math.min(400, Math.max(64, Math.round(side * (window.devicePixelRatio || 1))));
  invoke('thumbnail', { path, size })
    .then((dataUrl) => {
      if (state.thumbs.size > 120) state.thumbs.clear(); // 每张预览图在内存里不小，别攒太多
      state.thumbs.set(path, dataUrl || null);
      if (seq !== state.thumbSeq || state.thumbPath !== path) return;
      showThumb(box, dataUrl || null);
    })
    .catch(() => {
      if (seq !== state.thumbSeq || state.thumbPath !== path) return;
      showThumb(box, null);
    });
}

function showThumb(box, dataUrl) {
  if (!box.isConnected) return;
  if (dataUrl) {
    box.innerHTML = '';
    const img = document.createElement('img');
    img.alt = '';
    img.draggable = false;
    img.src = dataUrl;
    box.appendChild(img);
  } else {
    box.innerHTML = `<div class="placeholder"><svg class="ico"><use href="#i-doc"/></svg></div>`;
  }
}

// ------------------------------------------------------------------ 勾选操作

function togglePaths(paths, value) {
  if (state.busy) return;
  const wanted = new Set(paths);
  if (value === undefined) {
    for (const p of paths) {
      if (state.checked.has(p)) state.checked.delete(p);
      else state.checked.add(p);
    }
  } else if (value) {
    for (const p of paths) state.checked.add(p);
  } else {
    for (const p of paths) state.checked.delete(p);
  }
  const gids = new Set();
  for (const g of state.groups) {
    if (g.files.some((f) => wanted.has(f.path))) gids.add(g.gid);
  }
  for (const gid of gids) paintGroup(gid);
  syncActions();
  refreshDetail();
}

function toggleGroup(g) {
  const suggested = suggestPaths(g);
  const any = suggested.some((p) => state.checked.has(p));
  togglePaths(suggested, !any);
}

function toggleOpen(g) {
  state.openState.set(g.gid, !isOpen(g));
  renderTree();
}

function expandAll() {
  const groups = visibleGroups();
  const opened = groups.some((g) => isOpen(g));
  for (const g of groups) state.openState.set(g.gid, !opened);
  renderTree();
  syncFoldButton(groups);
}

function selectSuggested() {
  if (state.busy) return;
  for (const g of state.groups) for (const p of suggestPaths(g)) state.checked.add(p);
  rerenderAfterSelection('已按建议勾选：每组保留一个，其余待删除。');
}

function clearSelection() {
  if (state.busy || !state.checked.size) return;
  state.checked.clear();
  rerenderAfterSelection('已清空勾选，不会删除任何文件。');
}

function invertSelection() {
  if (state.busy) return;
  const every = new Set();
  for (const g of state.groups) for (const f of g.files) every.add(f.path);
  state.checked = new Set([...every].filter((p) => !state.checked.has(p)));
  rerenderAfterSelection('已反选。');
}

function rerenderAfterSelection(message) {
  for (const g of state.groups) paintGroup(g.gid);
  syncActions();
  refreshDetail();
  setStatus(message, true);
}

/** 换了「保留」策略：还没被用户改动过的组，按新策略重新勾选。 */
function onKeepPolicy() {
  const previous = state.lastKeepPolicy;
  const current = state.settings.keep;
  state.lastKeepPolicy = current;
  if (previous === current) return;
  for (const g of state.groups) {
    const paths = new Set(g.files.map((f) => f.path));
    const prevSet = new Set(suggestPaths(g, previous));
    const inGroup = [...state.checked].filter((p) => paths.has(p));
    const untouched = inGroup.length === prevSet.size && inGroup.every((p) => prevSet.has(p));
    if (untouched) {
      for (const p of paths) state.checked.delete(p);
      for (const p of suggestPaths(g)) state.checked.add(p);
    }
  }
  renderTree();
  syncActions();
}

// ------------------------------------------------------------------ 删除

async function onDelete() {
  if (state.busy) return;
  const paths = [...state.checked].sort();
  if (!paths.length) {
    setStatus('还没有勾选任何文件。点文件名前面的方框即可勾选。', true);
    return;
  }
  const permanent = $('#opt-permanent').checked;
  const verb = permanent ? '永久删除' : '移入回收站';
  let size = 0;
  for (const p of paths) size += state.sizeOf.get(p) || 0;
  const checkedGroups = state.groups.filter((g) => g.files.some((f) => state.checked.has(f.path)));
  const similar = checkedGroups
    .filter((g) => g.reason === 'name')
    .reduce((n, g) => n + g.files.filter((f) => state.checked.has(f.path)).length, 0);
  const wiped = checkedGroups.filter((g) => g.files.every((f) => state.checked.has(f.path))).length;
  let system = 0;
  try {
    system = await invoke('count_system_paths', { paths });
  } catch (err) {
    system = 0;
  }

  const dangerous = permanent || similar > 0 || wiped > 0 || system > 0;
  const ok = await openDialog({
    title: '请确认',
    icon: dangerous ? 'i-warn' : 'i-info',
    iconTone: dangerous ? 'warn' : 'info',
    body: (body) => {
      const p1 = document.createElement('p');
      p1.textContent = `即将把 ${paths.length} 个文件${verb}，可释放约 ${humanSize(size)}。`;
      body.appendChild(p1);
      const addWarn = (text) => {
        const d = document.createElement('div');
        d.className = 'warn-line';
        d.textContent = text;
        body.appendChild(d);
      };
      if (similar) addWarn(`⚠ 其中 ${similar} 个只是「名称相似」，内容可能并不相同。`);
      if (wiped) addWarn(`⚠ 有 ${wiped} 组重复文件的每一份都被勾选了，删完后这些组一个副本都不剩。`);
      if (system) addWarn(`⚠ 有 ${system} 个文件位于系统目录（Windows / Program Files），删除后可能影响系统或软件。`);
      const pl = document.createElement('p');
      pl.textContent = '将删除：';
      body.appendChild(pl);
      const list = document.createElement('div');
      list.className = 'file-list';
      for (const p of paths.slice(0, 8)) {
        const d = document.createElement('div');
        d.textContent = basename(p);
        list.appendChild(d);
      }
      if (paths.length > 8) {
        const d = document.createElement('div');
        d.className = 'more';
        d.textContent = `…… 还有 ${paths.length - 8} 个`;
        list.appendChild(d);
      }
      body.appendChild(list);
      const pq = document.createElement('p');
      pq.textContent = '确定继续吗？';
      body.appendChild(pq);
    },
    buttons: [
      { label: '取消', value: false, variant: 'ghost' },
      { label: `确认${verb}`, value: true, variant: dangerous ? 'accent danger' : 'accent' },
    ],
    defaultIndex: dangerous ? 0 : 1,
    cancelValue: false,
  });
  if (!ok) {
    setStatus('已取消，文件没有改动。', true);
    return;
  }
  if (permanent) {
    const again = await openDialog({
      title: '再确认一次',
      icon: 'i-warn',
      iconTone: 'danger',
      body: (body) => {
        const p = document.createElement('p');
        p.style.whiteSpace = 'pre-line';
        p.textContent = '永久删除的文件无法恢复。\n\n真的要继续吗？';
        body.appendChild(p);
      },
      buttons: [
        { label: '取消', value: false, variant: 'ghost' },
        { label: '仍然永久删除', value: true, variant: 'accent danger' },
      ],
      defaultIndex: 0,
      cancelValue: false,
    });
    if (!again) {
      setStatus('已取消，文件没有改动。', true);
      return;
    }
  }
  state.deleteVerb = verb;
  setBusy('delete');
  setStatus(`正在${verb}，请稍候…`);
  try {
    await invoke('start_delete', { paths, toTrash: !permanent });
  } catch (err) {
    setBusy(null);
    showAlert({ title: '重复文件检查器', message: `删除失败：${err}`, tone: 'error' });
    setStatus('删除失败。');
  }
}

function msgDeleteProgress(done, total) {
  setStatus(`正在${state.deleteVerb} ${done} / ${total}…`);
}

async function msgDeleted(toTrash, result) {
  setBusy(null);
  const verb = toTrash ? '移入回收站' : '永久删除';
  const deleted = new Set(result.deleted);
  for (const g of state.groups) {
    g.files = g.files.filter((f) => !deleted.has(f.path));
    if (g.files.length > 1) g.waste = groupWaste(g);
    g._keeper = null;
    g._keeperPolicy = null;
  }
  state.groups = state.groups.filter((g) => g.files.length > 1);
  for (const p of deleted) {
    state.checked.delete(p);
    state.sizeOf.delete(p);
  }
  const remaining = state.groups.length;
  if (remaining) {
    if (state.pane === 'results') {
      if (state.selectedKey && !keyExists(state.selectedKey)) state.selectedKey = null;
      renderHeader();
      renderTree();
    }
  } else {
    state.selectedKey = null;
    showNotice('ok', '重复文件都处理完了', [`${deleted.size} 个文件已${verb}。`]);
  }
  syncActions();
  const failed = result.failed || [];
  if (result.cancelled) {
    const text = `操作已取消：${deleted.size} 个文件已${verb}，其余的没有改动。`;
    await showAlert({ title: '重复文件检查器', message: text, tone: 'info' });
    setStatus(text);
  } else if (failed.length) {
    const lines = failed.slice(0, 10).map((x) => `· ${basename(x.path)} —— ${x.reason}`);
    if (failed.length > 10) lines.push(`…… 还有 ${failed.length - 10} 个`);
    await showAlert({
      title: '重复文件检查器',
      message: `成功${verb} ${deleted.size} 个文件，${failed.length} 个没有删掉。\n\n${lines.join('\n')}`,
      tone: 'warning',
    });
    setStatus(`${deleted.size} 个文件已${verb}，${failed.length} 个没有删掉。`);
  } else {
    setStatus(`${deleted.size} 个文件已${verb}${remaining ? `，还剩 ${remaining} 组重复。` : '，重复文件都处理完了。'}`);
  }
}

// ------------------------------------------------------------------ 文件操作

async function openFile(path) {
  try {
    await invoke('open_file', { path });
  } catch (err) {
    showAlert({ title: '重复文件检查器', message: String(err), tone: 'error' });
  }
}

async function revealFile(path) {
  try {
    await invoke('reveal_in_explorer', { path });
  } catch (err) {
    const msg = String(err);
    if (msg.startsWith('文件已不存在')) showAlert({ title: '重复文件检查器', message: msg, tone: 'warning' });
    else showAlert({ title: '重复文件检查器', message: msg, tone: 'error' });
  }
}

async function copyPath(path) {
  try {
    await invoke('copy_text', { text: path });
    setStatus('已复制完整路径。', true);
    showToast('已复制完整路径');
  } catch (err) {
    showAlert({ title: '重复文件检查器', message: `复制失败：${err}`, tone: 'error' });
  }
}

// ------------------------------------------------------------------ 关闭窗口

async function onCloseRequested() {
  if (activeModal) return;
  if (state.busy) {
    const ok = await openDialog({
      title: '重复文件检查器',
      icon: 'i-warn',
      iconTone: 'warn',
      body: (body) => {
        const p = document.createElement('p');
        p.textContent = '后台任务还在进行，现在退出吗？';
        body.appendChild(p);
      },
      buttons: [
        { label: '取消', value: false, variant: 'ghost' },
        { label: '退出', value: true, variant: 'accent danger' },
      ],
      defaultIndex: 0,
      cancelValue: false,
    });
    if (!ok) return;
    if (state.busy === 'scan') invoke('cancel_scan').catch(() => {});
  }
  if (state.settings) {
    readControlsIntoSettings();
    await invoke('save_settings', { settings: state.settings }).catch(() => {});
  }
  await invoke('finalize_close').catch(() => {});
}

// ------------------------------------------------------------------ 窗口事件

function onWindowResize() {
  if (state.pane === 'results') {
    updateDetailLayout();
    if (state.resizeJob) clearTimeout(state.resizeJob);
    state.resizeJob = setTimeout(() => {
      state.resizeJob = null;
      refreshDetail();
    }, 80);
  }
}

async function updateMaxIcon() {
  try {
    const max = await appWindow.isMaximized();
    $('#win-max-ico').setAttribute('href', max ? '#i-restore' : '#i-max');
    $('#btn-win-max').title = max ? '还原' : '最大化';
  } catch (err) {
    /* ignore */
  }
}

// ------------------------------------------------------------------ 事件绑定

function bindEvents() {
  // 标题栏
  $('#btn-theme-quick').addEventListener('click', () => {
    const next = resolvedTheme() === 'dark' ? 'light' : 'dark';
    state.settings.theme = next;
    persistSettings();
    updateMenuLabels();
    applyTheme();
  });
  $('#btn-win-min').addEventListener('click', () => appWindow.minimize().catch(() => {}));
  $('#btn-win-max').addEventListener('click', () => {
    appWindow.toggleMaximize().then(updateMaxIcon).catch(() => {});
  });
  $('#btn-win-close').addEventListener('click', () => invoke('request_close').catch(() => {}));
  appWindow.onResized(() => {
    updateMaxIcon();
    onWindowResize();
  }).catch(() => {});
  window.addEventListener('resize', onWindowResize);

  // 路径输入
  const pathInput = $('#path-input');
  pathInput.addEventListener('input', () => {
    state.settings.folder = pathInput.value;
    $('#path-field').classList.remove('invalid');
    updatePathClear();
  });
  pathInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      onScan();
    }
  });
  $('#path-clear').addEventListener('click', () => {
    pathInput.value = '';
    state.settings.folder = '';
    updatePathClear();
    $('#path-field').classList.remove('invalid');
    pathInput.focus();
  });
  $('#btn-browse').addEventListener('click', onBrowse);
  $('#btn-idle-pick').addEventListener('click', onBrowse);
  $('#btn-scan').addEventListener('click', onScan);
  $('#btn-cancel-scan').addEventListener('click', cancelScan);
  $('#btn-rescan').addEventListener('click', onScan);

  // 选项开关
  for (const id of ['#opt-recursive', '#opt-hash', '#opt-name', '#opt-skip-system']) {
    $(id).addEventListener('change', () => {
      readControlsIntoSettings();
      if (id === '#opt-name') syncOptions();
      persistSettings();
    });
  }
  $('#opt-threshold').addEventListener('input', () => {
    state.settings.threshold = Number($('#opt-threshold').value);
    updateThresholdUI();
    scheduleSave();
  });
  $('#btn-advanced').addEventListener('click', () => {
    const show = !state.settings.advanced;
    state.settings.advanced = show;
    persistSettings();
    $('#advanced-row').hidden = !show;
    $('#btn-advanced').classList.toggle('open', show);
    $('#advanced-label').textContent = show ? '收起选项' : '高级选项';
  });
  $('#btn-min-size').addEventListener('click', (e) => {
    e.stopPropagation();
    openPopover(e.currentTarget, MIN_SIZES, state.settings.min_size, (value) => {
      if (state.settings.min_size === value) return;
      state.settings.min_size = value;
      persistSettings();
      updateMenuLabels();
      setStatus('下次扫描时生效', true);
    });
  });
  $('#btn-keep').addEventListener('click', (e) => {
    e.stopPropagation();
    openPopover(e.currentTarget, KEEP_POLICIES, state.settings.keep, (value) => {
      if (state.settings.keep === value) return;
      state.settings.keep = value;
      persistSettings();
      updateMenuLabels();
      onKeepPolicy();
    });
  });
  $('#btn-theme').addEventListener('click', (e) => {
    e.stopPropagation();
    openPopover(e.currentTarget, THEME_CHOICES, state.settings.theme, (value) => {
      if (state.settings.theme === value) return;
      state.settings.theme = value;
      persistSettings();
      updateMenuLabels();
      applyTheme();
    });
  });

  // 结果区工具
  $('#filter-pills').addEventListener('click', (e) => {
    const btn = e.target.closest('.pill');
    if (btn && btn.dataset.filter && btn.dataset.filter !== state.filterKind) setFilter(btn.dataset.filter);
  });
  $('#search-input').addEventListener('input', () => {
    if (state.searchJob) clearTimeout(state.searchJob);
    state.searchJob = setTimeout(() => {
      state.searchJob = null;
      if (state.pane !== 'results') return;
      state.search = $('#search-input').value.trim().toLowerCase();
      renderTree();
    }, 160);
  });
  $('#btn-fold').addEventListener('click', expandAll);
  $('#btn-detail-toggle').addEventListener('click', toggleDetail);

  // 结果树
  const tree = $('#tree');
  tree.addEventListener('click', (e) => {
    const row = e.target.closest('.row');
    if (!row) return;
    const gid = Number(row.dataset.gid);
    const g = groupByGid(gid);
    if (!g) return;
    if (e.target.closest('.chev-btn')) {
      toggleOpen(g);
      return;
    }
    if (e.target.closest('.checkbox')) {
      if (state.busy) return;
      if (row.dataset.kind === 'group') toggleGroup(g);
      else togglePaths([row.dataset.path]);
      return;
    }
    selectKey(rowKey(row));
  });
  tree.addEventListener('dblclick', (e) => {
    const row = e.target.closest('.row');
    if (!row) return;
    const gid = Number(row.dataset.gid);
    const g = groupByGid(gid);
    if (!g) return;
    // 双击落在勾选框或箭头上：浏览器已经把前两下当成两次单击处理了，这里再补一次，
    // 让「双击勾选框」和旧版一样只相当于单击一下，而不是翻了两次又回到原样
    if (e.target.closest('.chev-btn')) {
      toggleOpen(g);
      return;
    }
    if (e.target.closest('.checkbox')) {
      if (state.busy) return;
      if (row.dataset.kind === 'group') toggleGroup(g);
      else togglePaths([row.dataset.path]);
      return;
    }
    if (state.busy) return;
    if (row.dataset.kind === 'group') toggleOpen(g);
    else openFile(row.dataset.path);
  });
  tree.addEventListener('contextmenu', (e) => {
    e.preventDefault();
    const row = e.target.closest('.row');
    if (!row || state.busy) return;
    selectKey(rowKey(row));
    const gid = Number(row.dataset.gid);
    const g = groupByGid(gid);
    if (!g) return;
    const items = [];
    if (row.dataset.kind === 'file') {
      const path = row.dataset.path;
      const checked = state.checked.has(path);
      items.push({ label: '打开', icon: 'i-open', action: () => openFile(path) });
      items.push({ label: '在资源管理器中显示', icon: 'i-reveal', action: () => revealFile(path) });
      items.push({ label: '复制完整路径', icon: 'i-copy', action: () => copyPath(path) });
      items.push({ sep: true });
      items.push({ label: checked ? '取消勾选' : '勾选', icon: checked ? 'i-close' : 'i-check', action: () => togglePaths([path], !checked) });
    } else {
      const suggested = suggestPaths(g);
      items.push({ label: '勾选其余（保留第一个）', icon: 'i-check', action: () => togglePaths(suggested, true) });
      items.push({ label: '整组保留', icon: 'i-close', action: () => togglePaths(suggested, false) });
    }
    showContextMenu(e.clientX, e.clientY, items);
  });

  // 键盘：列表内上下移动 / 空格勾选 / 回车打开
  const scroll = $('#table-scroll');
  scroll.addEventListener('keydown', (e) => {
    if (state.pane !== 'results') return;
    const rows = $$('#tree .row');
    if (!rows.length) return;
    const cur = rows.findIndex((r) => rowKey(r) === state.selectedKey);
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (cur === -1) {
        selectKey(rowKey(rows[0]), { scroll: true });
        return;
      }
      const next = e.key === 'ArrowDown' ? Math.min(rows.length - 1, cur + 1) : Math.max(0, cur - 1);
      selectKey(rowKey(rows[next]), { scroll: true });
    } else if (e.key === ' ') {
      e.preventDefault();
      if (state.busy) return;
      const row = rows[cur];
      if (!row) return;
      const g = groupByGid(Number(row.dataset.gid));
      if (!g) return;
      if (row.dataset.kind === 'group') toggleGroup(g);
      else togglePaths([row.dataset.path]);
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const row = rows[cur];
      if (row && row.dataset.kind === 'file') openFile(row.dataset.path);
    }
  });

  // 底部操作栏
  $('#btn-suggest').addEventListener('click', selectSuggested);
  $('#btn-invert').addEventListener('click', invertSelection);
  $('#btn-clear').addEventListener('click', clearSelection);
  $('#opt-permanent').addEventListener('change', syncActions);
  $('#btn-delete').addEventListener('click', onDelete);

  // 全局：关闭浮层、F5、Esc
  document.addEventListener('click', (e) => {
    if (!ctxMenu.hidden && !ctxMenu.contains(e.target)) closeContextMenu();
    if (activePopover && !activePopover.contains(e.target)) closePopover();
  });
  document.addEventListener('contextmenu', (e) => {
    if (!e.target.closest('#tree') && !ctxMenu.contains(e.target)) closeContextMenu();
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'F5') {
      e.preventDefault();
      onScan();
      return;
    }
    if (e.key === 'Escape') {
      if (activeModal) {
        e.preventDefault();
        cancelActiveModal();
        return;
      }
      if (!ctxMenu.hidden) {
        closeContextMenu();
        return;
      }
      if (activePopover) {
        closePopover();
        return;
      }
      if (state.busy === 'scan') cancelScan();
    }
  });
}

// ------------------------------------------------------------------ Tauri 事件

async function bindTauriEvents() {
  await listen('scan-progress', (e) => msgProgress(e.payload));
  await listen('scan-done', (e) => msgDone(e.payload));
  await listen('scan-cancelled', () => msgCancelled());
  await listen('scan-error', (e) => msgError(e.payload));
  await listen('delete-progress', (e) => msgDeleteProgress(e.payload.done, e.payload.total));
  await listen('delete-done', (e) => msgDeleted(e.payload.to_trash, e.payload.result));
  await listen('close-requested', () => onCloseRequested());
}

// ------------------------------------------------------------------ 启动

async function init() {
  try {
    state.settings = await invoke('get_settings');
  } catch (err) {
    state.settings = {
      folder: '', recursive: true, hash: true, name: true, threshold: 80, min_size: 0,
      skip_system: true, keep: 'oldest', theme: 'system', detail: true, advanced: false, geometry: '',
    };
  }
  state.lastKeepPolicy = state.settings.keep;
  // 系统亚克力是否生效：不生效就切回不透明纸面
  try {
    const acrylic = await invoke('backdrop_supported');
    document.documentElement.dataset.backdrop = acrylic ? 'acrylic' : 'solid';
  } catch (err) {
    document.documentElement.dataset.backdrop = 'solid';
  }
  applySettingsToControls();
  applyTheme();
  darkQuery.addEventListener('change', () => {
    if (state.settings.theme === 'system') applyTheme();
  });
  bindEvents();
  await bindTauriEvents();
  syncOptions();
  syncActions();
  setPane('idle');
  try {
    await invoke('app_ready');
  } catch (err) {
    /* ignore */
  }
  updateMaxIcon();
}

window.addEventListener('error', (e) => {
  try {
    invoke('log_error', { message: `js error: ${e.message}\n${e.filename}:${e.lineno}` }).catch(() => {});
  } catch (err) {
    /* ignore */
  }
});
window.addEventListener('unhandledrejection', (e) => {
  try {
    invoke('log_error', { message: `js rejection: ${e.reason && e.reason.stack ? e.reason.stack : e.reason}` }).catch(() => {});
  } catch (err) {
    /* ignore */
  }
});

init();
