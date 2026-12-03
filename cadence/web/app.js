/* Cadence dashboard — vanilla JS, no build step, no framework.
 *
 * That is a deliberate choice, not a shortcut: the deployment target is a 1 GB
 * VPS, and shipping a React build would mean node on the box or a build
 * artifact in the repo. This file is ~35 KB, parses in milliseconds, and the
 * whole UI is re-rendered from state on each change — at this data volume a
 * virtual DOM would be solving a problem we do not have.
 */
'use strict';

/* ── api ──────────────────────────────────────────────────────────────── */
const API = {
  async req(method, path, body) {
    const opt = { method, headers: {} };
    if (body !== undefined) {
      opt.headers['content-type'] = 'application/json';
      opt.body = JSON.stringify(body);
    }
    const r = await fetch(path, opt);
    if (r.status === 401) { location.reload(); throw new Error('unauthorised'); }
    const text = await r.text();
    let data;
    try { data = text ? JSON.parse(text) : {}; } catch { data = { detail: text }; }
    if (!r.ok) throw new Error(data.detail || `${r.status} ${r.statusText}`);
    return data;
  },
  get:   (p)    => API.req('GET', p),
  post:  (p, b) => API.req('POST', p, b ?? {}),
  patch: (p, b) => API.req('PATCH', p, b),
  del:   (p)    => API.req('DELETE', p),
};

/* ── state ────────────────────────────────────────────────────────────── */
const S = {
  view: 'overview',
  accountId: null,
  overview: null,
  studio: null,
  system: null,
  posts: [],
  links: null,
  funnel: null,
  analytics: null,
  ads: null,
  snippet: null,
  audio: null,
  library: null,
  report: null,
  events: [],
  loading: true,
  expanded: new Set(),
  queueExpanded: new Set(),
  rawLog: false,
  carouselSlide: 0,
};

const VIEWS = [
  { id: 'overview',  label: 'Home', sub: 'Publishing pace, queue status, and next uploads.' },
  { id: 'brain',     label: 'Schedule & Timing', sub: 'Posting windows, rate limits, and format performance.' },
  { id: 'queue',     label: 'Posts', sub: 'Scheduled, awaiting review, and published posts.' },
  { id: 'library',   label: 'Sources & Ideas', sub: 'Connected blogs and extracted source points.' },
  { id: 'funnel',    label: 'Messages', sub: 'Keyword auto-replies and tracked links.' },
  { id: 'analytics', label: 'Analytics', sub: 'Published performance and latest account metrics.' },
  { id: 'report',    label: 'Reports', sub: 'Exportable account performance summary.' },
  { id: 'ads',       label: 'Ads', sub: 'Paid campaigns and spend limits.' },
  { id: 'settings',  label: 'Settings', sub: 'Account connection, cadence, and visual theme.' },
];

const NAV_GROUPS = [
  { id: 'home', label: 'Home', home: 'overview', views: ['overview'] },
  { id: 'content', label: 'Content', home: 'queue', views: ['queue', 'library'] },
  { id: 'growth', label: 'Insights', home: 'analytics', views: ['analytics', 'report', 'brain', 'ads'] },
  { id: 'messages', label: 'Messages', home: 'funnel', views: ['funnel'] },
  { id: 'settings', label: 'Settings', home: 'settings', views: ['settings'] },
];

/* ── helpers ──────────────────────────────────────────────────────────── */
const $ = (sel, root = document) => root.querySelector(sel);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

const fmt = (n) => {
  n = Number(n) || 0;
  if (Math.abs(n) >= 1e6) return (n / 1e6).toFixed(1).replace(/\.0$/, '') + 'M';
  if (Math.abs(n) >= 1e4) return (n / 1e3).toFixed(1).replace(/\.0$/, '') + 'k';
  return n.toLocaleString();
};
const money = (n) => '$' + (Number(n) || 0).toFixed(2).replace(/\.00$/, '');
const pct = (n) => (Number(n) || 0).toFixed(1) + '%';
const STRATEGY_NAMES = {
  anticipation: 'Payoff last', number: 'Source-backed list', myth: 'Myth check', question: 'Question to answer',
  specificity: 'One specific detail', identity: 'Relatable moment', plain: 'Clear takeaway',
};
const strategyName = (s) => STRATEGY_NAMES[s] || String(s || 'Clear takeaway').replace(/_/g, ' ');

function when(ts) {
  if (!ts) return '—';
  const d = new Date(ts * 1000), diff = (Date.now() / 1000) - ts;
  const abs = Math.abs(diff);
  if (abs < 60) return 'now';
  if (abs < 3600) return `${diff > 0 ? '' : 'in '}${Math.round(abs / 60)}m${diff > 0 ? ' ago' : ''}`;
  if (abs < 86400) return `${diff > 0 ? '' : 'in '}${Math.round(abs / 3600)}h${diff > 0 ? ' ago' : ''}`;
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' }) + ', ' +
         d.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
}
function scheduledAt(ts, timezone) {
  if (!ts) return '—';
  const date = new Date(Number(ts) * 1000);
  const options = { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' };
  try {
    return new Intl.DateTimeFormat(undefined, { ...options, timeZone: timezone || undefined }).format(date);
  } catch (_) {
    return new Intl.DateTimeFormat(undefined, options).format(date);
  }
}
function nextUploadLabel(account) {
  const ts = Number(account?.next_publish_at) || 0;
  if (!ts) return '—';
  const whenAt = scheduledAt(ts, account.timezone);
  return ts <= Date.now() / 1000 ? `Overdue · ${whenAt}` : whenAt;
}
function nextUploadValue(account) {
  const ts = Number(account?.next_publish_at) || 0;
  if (!ts) return '—';
  return ts <= Date.now() / 1000 ? 'Overdue' : scheduledAt(ts, account.timezone);
}
function nextUploadDetail(account) {
  const ts = Number(account?.next_publish_at) || 0;
  if (!ts) return 'No upload scheduled';
  const timezone = account.timezone || 'Local time';
  return ts <= Date.now() / 1000
    ? `Scheduled ${scheduledAt(ts, account.timezone)} · ${timezone}`
    : timezone;
}
const clock = (ts) => ts
  ? new Date(ts * 1000).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })
  : '';

function avatarColor(seed) {
  const colors = ['#6FD8A8', '#E2B176', '#9B8CF4', '#79B8E8', '#E8949E'];
  let h = 0;
  for (const ch of String(seed)) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return colors[h % colors.length];
}

const STATUS = {
  planned: ['idle', 'Planned'], rendering: ['wait', 'Rendering'],
  ready: ['wait', 'Ready'], awaiting_approval: ['wait', 'Needs approval'],
  approved: ['ok', 'Approved'], publishing: ['wait', 'Publishing'],
  published: ['ok', 'Live'], failed: ['err', 'Failed'], skipped: ['idle', 'Skipped'],
};

function toast(msg, kind = 'ok') {
  const el = document.createElement('div');
  el.className = `toast ${kind}`;
  el.textContent = msg;
  $('#toasts').appendChild(el);
  setTimeout(() => { el.style.opacity = '0'; el.style.transition = 'opacity .3s'; }, 3400);
  setTimeout(() => el.remove(), 3800);
}

async function act(fn, okMsg) {
  try { const r = await fn(); if (okMsg) toast(okMsg); return r; }
  catch (e) { toast(e.message, 'err'); throw e; }
}

function copy(text) {
  navigator.clipboard?.writeText(text).then(
    () => toast('Copied'), () => toast('Could not copy', 'err'));
}

/* Only ever produce links we built or that came from Instagram. An href is an
 * execution sink — `javascript:` in one runs on click — so anything that is
 * not plainly http(s) or a local path becomes inert. */
function safeUrl(url) {
  const s = String(url || '').trim();
  if (/^https?:\/\//i.test(s) || s.startsWith('/')) return s;
  return '#';
}

/* Click delegation.
 *
 * Values used to be interpolated straight into onclick="copy('...')".
 * esc() escapes for HTML text, but the browser decodes entities in an
 * attribute BEFORE the JS is parsed — so an account handle containing an
 * apostrophe broke out of the string literal, killing the button at best and
 * executing attacker-chosen script at worst. dataset reads the decoded value
 * after parsing, which is the safe way round. */
document.addEventListener('click', (event) => {
  const copyEl = event.target.closest('[data-copy]');
  if (copyEl) { copy(copyEl.dataset.copy); return; }
  const jobEl = event.target.closest('[data-job]');
  if (jobEl) { UI.runJob(jobEl.dataset.job); }
});

/* ── svg charts ───────────────────────────────────────────────────────── */
function sparkline(values, color = 'var(--sage)') {
  const v = (values || []).filter((x) => Number.isFinite(x));
  if (v.length < 2) return '<div class="hint">Not enough data yet.</div>';
  const w = 240, h = 44, min = Math.min(...v), max = Math.max(...v);
  const span = (max - min) || 1;
  const pts = v.map((val, i) =>
    [(i / (v.length - 1)) * w, h - ((val - min) / span) * (h - 6) - 3]);
  const line = pts.map((p, i) => `${i ? 'L' : 'M'}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(' ');
  const area = `${line} L${w},${h} L0,${h} Z`;
  const id = 'g' + Math.random().toString(36).slice(2, 8);
  return `<svg class="spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none">
    <defs><linearGradient id="${id}" x1="0" x2="0" y1="0" y2="1">
      <stop offset="0%" stop-color="${color}" stop-opacity=".26"/>
      <stop offset="100%" stop-color="${color}" stop-opacity="0"/>
    </linearGradient></defs>
    <path d="${area}" fill="url(#${id})"/>
    <path d="${line}" fill="none" stroke="${color}" stroke-width="1.8"
          stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>
  </svg>`;
}

function lineChart(series, { height = 190, color = 'var(--sage)', labelEvery = 4 } = {}) {
  const pts = (series || []).filter((p) => Number.isFinite(p.y));
  if (pts.length < 2) return '<div class="empty-state"><p>Not enough history yet — this fills in once a few days of metrics land.</p></div>';
  const w = 720, h = height, pad = { l: 42, r: 12, t: 14, b: 24 };
  const ys = pts.map((p) => p.y);
  const min = Math.min(...ys), max = Math.max(...ys);
  const span = (max - min) || 1;
  const lo = min - span * 0.12, hi = max + span * 0.12;
  const X = (i) => pad.l + (i / (pts.length - 1)) * (w - pad.l - pad.r);
  const Y = (y) => pad.t + (1 - (y - lo) / (hi - lo)) * (h - pad.t - pad.b);

  let grid = '', axis = '';
  for (let i = 0; i <= 3; i++) {
    const val = lo + ((hi - lo) * i) / 3, y = Y(val);
    grid += `<line class="gridline" x1="${pad.l}" x2="${w - pad.r}" y1="${y}" y2="${y}"/>`;
    axis += `<text x="${pad.l - 8}" y="${y + 3}" text-anchor="end">${fmt(Math.round(val))}</text>`;
  }
  const step = Math.max(1, Math.floor(pts.length / labelEvery));
  let xlab = '';
  for (let i = 0; i < pts.length; i += step)
    xlab += `<text x="${X(i)}" y="${h - 6}" text-anchor="middle">${esc(pts[i].label || '')}</text>`;

  const line = pts.map((p, i) => `${i ? 'L' : 'M'}${X(i).toFixed(1)},${Y(p.y).toFixed(1)}`).join(' ');
  const id = 'c' + Math.random().toString(36).slice(2, 8);
  const last = pts[pts.length - 1];

  return `<svg class="chart" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none">
    <defs><linearGradient id="${id}" x1="0" x2="0" y1="0" y2="1">
      <stop offset="0%" stop-color="${color}" stop-opacity=".22"/>
      <stop offset="100%" stop-color="${color}" stop-opacity="0"/>
    </linearGradient></defs>
    ${grid}
    <path d="${line} L${X(pts.length - 1)},${h - pad.b} L${pad.l},${h - pad.b} Z" fill="url(#${id})"/>
    <path d="${line}" fill="none" stroke="${color}" stroke-width="2"
          stroke-linejoin="round" vector-effect="non-scaling-stroke"/>
    <circle cx="${X(pts.length - 1)}" cy="${Y(last.y)}" r="3.5" fill="${color}"/>
    ${axis}${xlab}
  </svg>`;
}

function barRow(label, value, max, gold = false) {
  const w = max > 0 ? Math.max(2, (value / max) * 100) : 0;
  return `<div class="bar-row">
    <div class="lbl">${esc(label)}</div>
    <div class="bar-track"><div class="bar-fill ${gold ? 'gold' : ''}" style="width:${w}%"></div></div>
    <div class="val">${typeof value === 'number' && value % 1 ? value.toFixed(1) : fmt(value)}</div>
  </div>`;
}

/* Setup notices, collapsed into one line.
 *
 * These used to be two or three stacked banners that pushed the actual data
 * below the fold on every single visit — and because they never change until
 * you edit .env, re-reading them daily is pure noise. One summary line that
 * opens on demand says the same thing without owning the screen. Anything
 * genuinely urgent (an expiring token) stays expanded. */
function setupStrip(o) {
  const blockers = o.config_gaps || [];
  const tokenWarnings = (o.accounts || []).filter(
    (x) => x.token_days_left !== null && x.token_days_left <= 7);
  const automatic = !!o.autopilot;
  let label, detail, action = '';
  let tone = '';

  if (o.paused) {
    label = 'All sending is paused';
    detail = o.pause_reason || 'Publishing, replies and ad changes are paused. Planning can continue.';
    tone = 'urgent';
    action = '<button class="btn primary sm" onclick="UI.togglePause()">Resume sending</button>';
  } else if (blockers.length) {
    label = o.dry_run ? 'Finish setup before publishing' : 'Publishing needs attention';
    detail = blockers.join(' ');
    tone = 'urgent';
    action = o.dry_run
      ? `<button class="btn sm" disabled title="Complete the setup items first">Start automatic publishing</button>`
      : '<button class="btn ghost sm" onclick="UI.setLive(true)">Pause publishing</button>';
  } else if (!o.scheduler?.running) {
    label = 'Background scheduler is stopped';
    detail = 'Automatic rendering and publishing are not running. Restart the Cadence service to resume scheduled work.';
    tone = 'urgent';
  } else if (o.dry_run) {
    label = 'Preview mode';
    detail = 'Posts can be planned and rendered, but nothing is sent to Instagram.';
    action = '<button class="btn sm" onclick="UI.setLive(false)">Start automatic publishing</button>';
  } else if (automatic) {
    label = 'Automatic publishing is on';
    detail = 'Posts publish on schedule. Posts flagged for a source review stay in the review queue.';
    action = '<button class="btn ghost sm" onclick="UI.setLive(true)">Pause publishing</button>';
  } else {
    label = 'Live mode · manual approval';
    detail = 'The system prepares posts; you approve each one before it is sent.';
    action = '<button class="btn sm" onclick="UI.enableAutopilot()">Enable autopilot</button>';
  }

  const warnings = tokenWarnings.map((x) =>
    `@${x.handle} access token expires in ${x.token_days_left} day${x.token_days_left === 1 ? '' : 's'}. Reconnect it in Settings.`);
  const list = [...new Set([...blockers, ...warnings])];
  if (!o.paused && !blockers.length && o.scheduler?.running && !o.dry_run && automatic && !list.length) {
    return '';
  }
  return `<div class="run-status${tone ? ` ${tone}` : ''}">
    <div class="run-status-copy">
      <strong>${esc(label)}</strong>
      <span>${esc(detail)}</span>
      ${o.paused && o.pause_reason ? `<span class="hint">Reason: ${esc(o.pause_reason)}</span>` : ''}
    </div>
    <div class="run-status-actions">${action}</div>
    ${list.length ? `<details class="run-status-details"><summary>${list.length} setup item${list.length === 1 ? '' : 's'}</summary>
      <ul>${list.map((x) => `<li>${esc(x)}</li>`).join('')}</ul></details>` : ''}
  </div>`;
}

/* An absent number must not look like a measured one. Reel views with nothing
   tracked yet rendered "—" in the accent colour at display size, which reads
   from across the room exactly like a figure worth looking at. Same slot, same
   card — but muted and small, so the eye skips it. */
const statCard = (k, v, d, cls = '', extra = '', move = null) => {
  const absent = v === '—' || v === '-' || v === '' || v === null || v === undefined;
  return `
  <div class="card stat${absent ? ' is-empty' : ''}">
    <div class="k">${esc(k)}</div>
    <div class="v ${absent ? 'empty' : cls}">${absent ? '—' : v}</div>
    ${move ? moveChip(move) : ''}
    ${extra}
    ${d ? `<div class="d ${d.startsWith('+') ? 'up' : d.startsWith('-') ? 'down' : ''}">${esc(d)}</div>` : ''}
  </div>`;
};

/* The number behind the number. A total says where the account stands; this
   says which way it is going, which is the only thing the owner is really
   asking. "—" when there is no baseline yet: a missing comparison must read
   as unknown, never as zero change, or a flat week looks like a measured one. */
function moveChip(m) {
  if (!m) return '';
  if (m.change === null || m.change === undefined) {
    return `<div class="move none" title="${esc(m.label || '')}">— no baseline yet</div>`;
  }
  const dir = m.change > 0 ? 'up' : m.change < 0 ? 'down' : 'flat';
  const arrow = dir === 'up' ? '▲' : dir === 'down' ? '▼' : '•';
  const sign = m.change > 0 ? '+' : '';
  const title = m.note ? `${m.label} — ${m.note}` : (m.label || '');
  return `<div class="move ${dir}" title="${esc(title)}">
    <span class="arrow">${arrow}</span>
    <b>${sign}${fmt(m.change)}</b>
    <span class="win">${esc(m.label || '')}</span>
  </div>`;
}

/* ── shell rendering ──────────────────────────────────────────────────── */
function account() {
  return (S.overview?.accounts || []).find((a) => a.id === S.accountId) || null;
}

function renderRail() {
  const o = S.overview;
  $('#version').textContent = o ? 'v' + o.version : '';

  const pendingTotal = (o?.accounts || []).reduce((n, a) => n + a.awaiting_approval, 0);
  const activeGroup = NAV_GROUPS.find((g) => g.views.includes(S.view))?.id;
  $('#nav').innerHTML = NAV_GROUPS.map((g) => `
    <button class="${activeGroup === g.id ? 'on' : ''}" onclick="UI.go('${g.home}')"
      ${activeGroup === g.id ? 'aria-current="page"' : ''}>
      <i class="dot" aria-hidden="true"></i>${g.label}
      ${g.views.includes('queue') && pendingTotal
        ? `<span class="badge" aria-label="${pendingTotal} posts need review">${pendingTotal}</span>`
        : ''}
    </button>`).join('');

  $('#account-list').innerHTML = (o?.accounts || []).map((a) => {
    const cls = a.status === 'active' ? '' : a.status === 'error' ? 'err' : 'off';
    const sel = a.id === S.accountId;
    return `<button class="acct ${sel ? 'on' : ''}" onclick="UI.pick(${a.id})"
      aria-pressed="${sel}" title="@${esc(a.handle)} — ${esc(a.status)}">
      <div class="av" style="background:${avatarColor(a.handle)}"
        aria-hidden="true">${esc(a.handle[0].toUpperCase())}</div>
      <div class="meta">
        <div class="h">@${esc(a.handle)}</div>
        <div class="s">${a.profile_updated_at ? `${fmt(a.followers)} followers` : 'Insights pending'}</div>
      </div>
      <i class="pulse ${cls}" aria-hidden="true"></i>
    </button>`;
  }).join('') || '<div class="hint" style="padding:0 11px">No accounts yet.</div>';

  const pills = [];
  if (o) {
    const liveBlocked = !o.paused && !o.dry_run
      && (!!(o.config_gaps || []).length || !o.scheduler?.running);
    pills.push(o.paused
      ? '<span class="pill warn"><i></i>Paused</span>'
      : (liveBlocked
        ? '<span class="pill warn"><i></i>Live · needs attention</span>'
        : o.dry_run
        ? '<span class="pill dry"><i></i>Preview only</span>'
        : '<span class="pill live"><i></i>Live</span>'));
    if (o.scheduler && !o.scheduler.running)
      pills.push('<span class="pill warn">Background scheduler is off</span>');
    else if (o.autopilot || account()?.autopilot)
      pills.push(`<span class="pill">${liveBlocked ? 'Autopilot enabled · blocked' : 'Automatic publishing on'}</span>`);
  }
  const stopped = !!(o && o.paused);
  $('#sys-pills').innerHTML =
    `<button class="btn ${stopped ? 'primary' : 'danger'} sm" style="width:100%"
       onclick="UI.togglePause()">${stopped ? 'Resume sending' : 'Pause all sending'}</button>`
    + pills.join('');
}

function renderHeader() {
  const v = VIEWS.find((x) => x.id === S.view);
  const group = NAV_GROUPS.find((g) => g.views.includes(S.view));
  $('#view-title').textContent = v.label;
  $('#view-sub').textContent = v.sub;
  const subnav = $('#view-subnav');
  const childViews = group?.views.length > 1 ? group.views.map((id) => VIEWS.find((x) => x.id === id)) : [];
  subnav.innerHTML = childViews.map((child) => `
    <button class="subnav-btn ${S.view === child.id ? 'on' : ''}"
      onclick="UI.go('${child.id}')" ${S.view === child.id ? 'aria-current="page"' : ''}>
      ${child.label}
    </button>`).join('');
  subnav.hidden = !childViews.length;

  const a = account();
  let actions = '';
  if (S.view === 'library' && a) {
    actions = `<button class="btn ghost sm" onclick="UI.runJob('ingest')">Poll blog</button>
      <button class="btn sm" onclick="UI.atomise()">Re-atomise</button>`;
  } else if (S.view === 'overview' || S.view === 'analytics') {
    actions = `<button class="btn ghost sm" onclick="UI.refresh()">Refresh</button>`;
  } else if (S.view === 'brain' && a) {
    actions = `<button class="btn ghost sm" onclick="UI.refresh()">Refresh results</button>`;
  }
  $('#view-actions').innerHTML = actions;
}

/* ── views ────────────────────────────────────────────────────────────── */
const V = {};

/* ── shared studio components ─────────────────────────────────────────── */
function findPost(id) {
  return (S.studio?.pipeline?.showcase || []).find((x) => x.id === id)
    || (S.posts || []).find((x) => x.id === id)
    || null;
}

function pipelineStrip(st, a, o) {
  const counts = st?.pipeline?.counts || {};
  const planned = counts.planned || 0;
  const rendering = counts.rendering || 0;
  const ready = (counts.ready || 0) + (counts.approved || 0) + (counts.awaiting_approval || 0);
  const live = counts.published || 0;
  const sh = st?.shield || {};
  const shStatus = sh.status || a?.shield?.status || 'healthy';
  const shCls = shStatus === 'cooldown' ? 'err' : shStatus === 'caution' ? 'wait' : 'ok';
  const shText = shStatus === 'cooldown' ? 'Cooldown active'
    : shStatus === 'caution' ? 'Pacing watch' : 'Shield Protected';
  const ringCls = !o?.scheduler?.running ? 'off' : shStatus === 'cooldown' ? 'warn' : '';
  const nextIso = st?.pipeline?.next_runs?.publish || st?.pipeline?.next_runs?.render;
  const nextTick = nextIso ? when(Math.floor(Date.parse(nextIso) / 1000)) : 'active';
  const nextPost = a?.next_publish_at ? nextUploadLabel(a) : 'none queued';

  return `<div class="studio-strip">
    <div class="studio-pulse">
      <span class="live-ring ${ringCls}" aria-hidden="true"></span>
      <div>
        <div style="font-size:13px;font-weight:620;letter-spacing:-.01em">
          @${esc(a.handle)} · ${o?.dry_run ? 'Studio Dry Run' : 'Autonomous Live'}
          <span class="tag ${shCls}" style="margin-left:6px">${esc(shText)}</span>
        </div>
        <div class="hint" style="margin-top:2px">
          Timezone <b style="color:var(--text)">${esc(st?.timezone || a.timezone || 'UTC')}</b> ·
          Next upload <b style="color:var(--sage)">${esc(nextPost)}</b> ·
          Worker pulse ${esc(nextTick)}
        </div>
      </div>
    </div>
    <div class="stage-track" aria-label="Production pipeline stages">
      <span class="stage-node ${planned ? 'active' : ''}">Planned <b>${planned}</b></span>
      <span class="stage-arrow">&rarr;</span>
      <span class="stage-node ${rendering ? 'active' : ''}">Rendering <b>${rendering}</b></span>
      <span class="stage-arrow">&rarr;</span>
      <span class="stage-node ${ready ? 'active' : ''}">Ready / Approved <b>${ready}</b></span>
      <span class="stage-arrow">&rarr;</span>
      <span class="stage-node ${live ? 'active' : ''}">Live on IG <b>${live}</b></span>
    </div>
  </div>`;
}

function attentionChartCard(st, compact = true) {
  const br = st?.brain;
  if (!br) return `<div class="card skel" style="height:260px"></div>`;
  const hours = br.hours || [];
  const wins = br.best_windows || [];
  const conf = br.confidence || 'Warming Up';
  const trials = br.total_trials || 0;

  return `<div class="card">
    <h3>
      <span>Audience Attention &amp; Posting Windows</span>
      <span style="display:flex;gap:7px;align-items:center">
        <span class="tag idle">${esc(conf)} · ${trials} results</span>
        ${compact ? `<button class="btn ghost sm" onclick="UI.go('brain')">Details</button>` : ''}
        <button class="btn ghost sm" onclick="UI.optimizeTimes()" title="Re-align queued slots to top hours">Rebalance times</button>
      </span>
    </h3>
    <div class="hint">
      ${esc(st.timezone)} · quiet hours 23:00–05:59 · badges show scheduled posts per hour.
    </div>
    <div class="attn-bars" role="img" aria-label="24-hour audience attention curve">
      ${hours.map((h) => {
        const pinned = h.pinned || [];
        const tip = `${h.label} (${h.pct}% attention · ${h.tier})` +
          (pinned.length ? `\nScheduled: ${pinned.map((p) => `${p.time} ${p.format} — ${p.title}`).join('; ')}` : '');
        const click = pinned.length ? `onclick="UI.inspectPost(${pinned[0].id})" style="cursor:pointer"` : '';
        return `<div class="attn-col" title="${esc(tip)}" ${click}>
          ${pinned.length ? `<span class="attn-pip">${pinned.length}</span>` : ''}
          <div class="attn-bar ${esc(h.tier)}" style="height:${Math.max(8, Math.round(h.pct * 0.96))}%"></div>
        </div>`;
      }).join('')}
    </div>
    <div class="attn-lbls">
      ${hours.map((h) => `<span>${h.hour % 3 === 0 ? String(h.hour).padStart(2, '0') : ''}</span>`).join('')}
    </div>
    <div class="win-row">
      ${wins.map((w, i) => `<div class="win-chip">
        <div class="wh">#${i + 1} · ${esc(w.label)} (${w.pct}%)</div>
        <div class="wl">${esc(w.window)}</div>
      </div>`).join('')}
    </div>
  </div>`;
}

function shieldCard(st, detailed = false) {
  const sh = st?.shield;
  if (!sh) return `<div class="card skel" style="height:260px"></div>`;
  const badgeCls = sh.status === 'cooldown' ? 'err' : sh.status === 'caution' ? 'wait' : 'ok';
  const badgeLbl = sh.status === 'cooldown' ? 'Cooldown active'
    : sh.status === 'caution' ? 'Caution' : 'Healthy';

  const meters = [
    ['3h Burst', sh.publish_3h],
    ['24h Publishes', sh.publish_24h],
    ['1h DMs', sh.dm_1h],
    ['24h DMs', sh.dm_24h],
  ];
  const cdMins = sh.cooldown_until > Math.floor(Date.now() / 1000)
    ? Math.max(1, Math.round((sh.cooldown_until - Date.now() / 1000) / 60))
    : 0;
  const guards = sh.guards || [];

  return `<div class="card">
    <h3>
      <span>Rate Limits &amp; Spacing</span>
      <span class="tag ${badgeCls}">${esc(badgeLbl)}</span>
    </h3>
    <div class="hint">
      Min interval ${sh.min_gap_minutes || 40}m · quiet hours 23:00–05:59
    </div>
    ${cdMins ? `<div class="banner danger" style="margin:12px 0 6px;padding:10px 12px">
      <div style="flex:1">
        <b>Cooldown active (${cdMins}m left)</b>
        <div style="font-size:11.5px;margin-top:3px">${esc(sh.cooldown_reason || '')}</div>
      </div>
      <button class="btn ghost sm" onclick="UI.clearShield()">Clear</button>
    </div>` : ''}
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:14px">
      ${meters.map(([label, m]) => {
        const used = m?.used || 0, cap = Math.max(1, m?.cap || 1);
        const pctUsed = Math.min(100, Math.round((used / cap) * 100));
        return `<div style="background:var(--bg);border:1px solid var(--line);border-radius:var(--r-sm);padding:9px 11px">
          <div style="font-size:10.5px;color:var(--faint);text-transform:uppercase;letter-spacing:.07em;font-weight:600">${esc(label)}</div>
          <div style="font-size:17px;font-weight:620;font-variant-numeric:tabular-nums;margin:4px 0">
            ${used} <span style="color:var(--faint);font-size:12px">/ ${cap}</span>
          </div>
          <div class="bar-track"><div class="bar-fill ${pctUsed >= 75 ? 'gold' : ''}" style="width:${pctUsed}%"></div></div>
        </div>`;
      }).join('')}
    </div>
    <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:12px">
      <span class="tag idle">Min gap: ${sh.min_gap_minutes || 40}m</span>
      <span class="tag idle">Quiet: 23:00–05:59</span>
      ${detailed ? `<span class="tag idle">2h errors: ${sh.failures_2h || 0}</span>` : ''}
    </div>
    ${(detailed && guards.length) ? `<div style="margin-top:12px;display:flex;flex-direction:column;gap:6px">
      ${guards.map((g) => `<div style="display:flex;align-items:center;justify-content:space-between;gap:10px;padding:7px 10px;border-radius:var(--r-sm);background:var(--bg);border:1px solid var(--line)">
        <span style="font-size:12px;font-weight:580">${esc(g.name)}</span>
        <span class="tag ${g.state === 'err' ? 'err' : g.state === 'warn' ? 'wait' : 'ok'}">${esc(g.detail)}</span>
      </div>`).join('')}
    </div>` : ''}
  </div>`;
}

const isVideoUrl = (u) => /\.mp4(\?|$)/i.test(String(u || ''));

function filmstripCard(p) {
  const [cls, label] = STATUS[p.status] || ['idle', p.status];
  const vid = (p.media || []).find(isVideoUrl);
  const img = p.gif_url || (p.media || []).find((m) => !isVideoUrl(m));
  let stage;
  if (vid) {
    const coverVid = `${vid}${String(vid).includes('#') ? '' : '#t=0.05'}`;
    stage = `<video class="art" src="${esc(coverVid)}" muted loop playsinline preload="metadata"
      onmouseenter="this.play().catch(()=>{})" onmouseleave="this.pause();try{this.currentTime=0.05}catch{}"></video>
      <span class="stage-play">&#9654; Preview</span>`;
  } else if (img) {
    // Two copies of the same file: one blurred to fill the tile, one shown
    // whole on top. Tiles then share a shape without any creative being
    // cropped — a 4:5 carousel and a 9:16 reel both arrive intact.
    stage = `<img class="backdrop" src="${esc(img)}" alt="" aria-hidden="true" loading="lazy">
      <img class="art" src="${esc(img)}" alt="" loading="lazy">
      <span class="stage-play">${p.slides?.length > 1 ? `${p.slides.length} slides` : 'Preview'}</span>`;
  } else {
    const hook = p.slides?.[0]?.headline || p.slides?.[0]?.text || p.title || '';
    stage = `<div class="stage-ph">
      <span class="tag idle" style="align-self:flex-start">${esc(p.topic || p.format)}</span>
      <div class="hook">${esc(hook.slice(0, 74))}</div>
      <span class="hint" style="font-size:10.5px">Pending render</span>
    </div>`;
  }
  return `<article class="studio-card" onclick="UI.inspectPost(${p.id})" tabindex="0"
    onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();UI.inspectPost(${p.id})}">
    <div class="stage">
      ${stage}
      <div class="stage-top">
        <span class="tag ${cls}">${esc(label)}</span>
        ${p.slot_pct ? `<span class="tag idle" title="${esc(p.slot_window)}">${p.slot_pct}%</span>` : ''}
      </div>
    </div>
    <div class="meta">
      <div class="ttl">${esc(p.title)}</div>
      <div class="foot">
        <span class="fmt">${esc(p.format)}</span>
        <span>${p.local_time ? esc(`${p.local_day} · ${p.local_time}`) : esc(when(p.scheduled_at))}</span>
      </div>
    </div>
  </article>`;
}

const SCOPE_META = {
  strategy: ['brain', 'BRAIN'],
  render:   ['studio', 'STUDIO'],
  audio:    ['studio', 'AUDIO'],
  publish:  ['studio', 'IG LIVE'],
  ratelimit:['shield', 'SHIELD'],
  dm:       ['brain', 'DM FUNNEL'],
  ingest:   ['idle', 'BLOG'],
  atomizer: ['idle', 'LIBRARY'],
  ads:      ['brain', 'META ADS'],
};

function studioFeed(events) {
  if (!events?.length) return '<div class="hint">No recent system activity.</div>';
  return `<div class="feed-list">${events.slice(0, 18).map((e) => {
    const [bCls, bLbl] = SCOPE_META[e.scope] || ['idle', String(e.scope || 'SYS').toUpperCase()];
    const cls = (e.level === 'error' || e.level === 'warn') ? 'err' : bCls;
    return `<div class="feed-item">
      <span class="feed-time">${clock(e.ts)}</span>
      <span class="feed-badge ${cls}">${esc(bLbl)}</span>
      <span class="feed-msg">${esc(e.message)}</span>
    </div>`;
  }).join('')}</div>`;
}

V.overview = () => {
  const o = S.overview;
  if (!o) return skeleton();
  if (!o.accounts.length) {
    return `<div class="empty-state">
      <h3>Start with one account and one content source</h3>
      <p>Cadence can prepare posts, schedule them and handle approved comment replies for you.</p>
      <button class="btn primary" onclick="UI.newAccount()">Add your first account</button>
    </div>`;
  }

  const a = account() || o.accounts[0];
  const st = S.studio;
  const counts = st?.pipeline?.counts || {};
  const perDay = Math.max(1, Math.round(Number(a.posts_per_day) || 10));
  const today = Math.max(0, Number(a.published_today) || 0);
  const reelPlays = Math.max(0, Number(a.reel_plays) || 0);
  const readyTotal = (counts.ready || 0) + (counts.approved || 0);
  const reviewTotal = counts.awaiting_approval || 0;
  const queuedTotal = (counts.planned || 0) + (counts.rendering || 0) + readyTotal + reviewTotal;
  const queueLimit = perDay * 3;
  const queueFull = queuedTotal >= queueLimit;
  const blocked = !!((o.config_gaps || []).length || !o.scheduler?.running);
  const queueHint = o.dry_run
    ? 'Preview mode active — posts render locally without uploading.'
    : blocked
      ? 'Publishing blocked — resolve setup alert above.'
      : `@${a.handle} · ${perDay} Reels/day · ${fmt(queuedTotal)} queued (${fmt(counts.planned || 0)} planned · ${fmt(counts.rendering || 0)} rendering · ${fmt(readyTotal)} ready · ${fmt(reviewTotal)} needs review) · ${queueFull ? 'queue full; planning resumes as it drains' : 'spaced uploads'}`;
  let html = setupStrip(o);
  if (a.last_error) {
    html += `<div class="banner danger"><div><b>Instagram error</b><br>${esc(a.last_error)}</div></div>`;
  }
  html += `<div class="card batch-card home-batch">
    <div class="batch-copy">
      <h2>Publishing Queue · ${fmt(readyTotal)} ready to publish</h2>
      <div class="hint" style="margin-top:4px">${esc(queueHint)}</div>
    </div>
    <div class="home-actions">
      <button class="btn primary sm" onclick="UI.planReels(${perDay})" ${queueFull ? 'disabled' : ''}>${queueFull ? 'Queue full' : `Plan ${perDay} Reels`}</button>
      <button class="btn ghost sm" onclick="UI.go('queue')">Manage queue</button>
    </div>
  </div>`;
  const quotaSlots = Math.min(14, perDay);
  const quotaDone = Math.min(quotaSlots, Math.round((today / Math.max(1, perDay)) * quotaSlots));
  const quotaBar = `<div class="quota-pips" aria-hidden="true">${
    Array.from({ length: quotaSlots }, (_, i) => `<span class="quota-pip${i < quotaDone ? ' done' : ''}"></span>`).join('')
  }</div>`;
  const todaySub = `${a.ig_synced_today ? '● IG Live Synced · ' : ''}${a.timezone || 'Local time'}`;
  html += `<div class="grid c4 home-stats">
    ${statCard('Published today', `${fmt(today)} / ${fmt(perDay)}`, todaySub, 'sage', quotaBar,
      a.pace)}
    ${statCard('28d Reach', a.profile_updated_at ? fmt(a.reach_28d) : '—',
      a.profile_updated_at ? `Updated ${when(a.profile_updated_at)}` : 'Pending sync',
      '', '', a.movement?.reach_28d)}
    ${statCard('Followers', a.profile_updated_at ? fmt(a.followers) : '—',
      a.movement?.readings ? `${a.movement.readings} readings` : 'Pending sync',
      '', '', a.movement?.followers)}
    ${statCard('Reel Views', a.measured_reels ? fmt(reelPlays) : '—',
      a.metrics_updated_at ? `${a.measured_reels || 0} tracked` : 'Pending insights', 'sage',
      '', a.movement?.reel_plays)}
    ${statCard('Next Upload', nextUploadValue(a), nextUploadDetail(a))}
  </div>`;

  const workflow = [
    ['Planned', counts.planned || 0],
    ['Rendering', counts.rendering || 0],
    ['Approved', (counts.ready || 0) + (counts.approved || 0)],
    ['Needs review', counts.awaiting_approval || 0],
    ['Published', counts.published || 0],
    ['Failed', counts.failed || 0],
  ];
  html += `<div class="section-hd home-section-hd"><h2>Pipeline</h2>
    <button class="btn ghost sm" onclick="UI.go('queue')">All posts</button>
  </div>
  <div class="card pipeline-summary" aria-label="Post counts by status">
    ${workflow.map(([label, count]) => `<div class="pipeline-count ${label === 'Failed' && count ? 'has-error' : ''}">
      <span>${label}</span><b>${fmt(count)}</b></div>`).join('')}
  </div>
  <div class="section-hd home-section-hd">
    <h2>Coming up</h2>
    <span class="note">Next scheduled uploads</span>
  </div>`;
  const rawShowcase = st?.pipeline?.showcase || [];
  const showcase = [];
  const seenVisuals = new Set();
  for (const p of rawShowcase) {
    if (p.status === 'published') continue;
    const visual = (p.media || []).find((m) => !isVideoUrl(m))
      || (p.media || []).find(isVideoUrl) || p.gif_url || '';
    const key = String(visual).split('?')[0];
    if (key && seenVisuals.has(key)) continue;
    if (key) seenVisuals.add(key);
    showcase.push(p);
    if (showcase.length === 4) break;
  }
  html += showcase.length
    ? `<div class="filmstrip">${showcase.map(filmstripCard).join('')}</div>`
    : `<div class="card"><div class="hint">No posts are scheduled yet. Prepare a batch above; Cadence will render it and use the scheduled slots.</div></div>`;

  const events = st?.pipeline?.events || [];
  html += `<div class="section-hd home-section-hd"><h2>Recent activity</h2>
    <span class="note">Latest system updates</span></div>
    <div class="card home-activity">${studioFeed(events.slice(0, 5))}</div>`;

  return html;
};

V.brain = () => {
  const a = account();
  if (!a) return noAccount();
  const st = S.studio;
  if (!st) return skeleton();
  const br = st.brain || {};
  const wins = br.best_windows || [];
  const tests = (br.creative_tests || []).filter((t) => ['reel', 'carousel'].includes(t.format));
  const mix = br.format_mix || {};

  let html = `<div class="grid c4">
    ${statCard('Prime Window', wins.length ? wins[wins.length - 1].label : '19:00',
      wins.length ? `${wins[wins.length - 1].pct}% attention score` : 'Circadian prior', 'sage')}
    ${statCard('Learning confidence', esc(br.confidence || 'Building'),
      `${br.total_trials || 0} posts with results`, 'violet')}
    ${statCard('Shield Status', esc((st.shield?.status || 'healthy').toUpperCase()),
      `${st.shield?.publish_3h?.used || 0}/${st.shield?.publish_3h?.cap || 4} in 3h burst`, 'gold')}
    ${statCard('Reels Share', Math.round((mix.reel || 0) * 100) + '%',
      `${Math.round((mix.carousel || 0) * 100)}% carousels in queue`)}
  </div>`;

  html += `<div style="margin-top:14px">${attentionChartCard(st, false)}</div>`;

  html += `<div class="studio-grid">
    ${shieldCard(st, true)}
    <div class="card">
      <h3>Creative tests</h3>
      <div class="hint">Each bar is a combined response score from 0 to 100, pooled across topics and posting windows. Low post counts are early signals.</div>
      <div style="margin-top:14px">
        ${tests.length ? tests.map((test) => `<div class="bar-row">
          <div class="lbl" style="width:210px;flex:0 0 210px">${esc(test.format)} · ${esc(strategyName(test.hook_style))}</div>
          <div class="bar-track"><div class="bar-fill" style="width:${test.trials ? Math.round(test.est * 100) : 0}%"></div></div>
          <div class="val">${test.trials ? `${Math.round(test.est * 100)} score · ${test.trials} posts · ${money(test.revenue)}` : 'Not tested'}</div>
        </div>`).join('') : `<div class="hint">New posts need about 20 hours and 30 reached people before they count toward results.</div>`}
      </div>
      <div style="border-top:1px solid var(--line);margin-top:14px;padding-top:12px">
        <div class="hint" style="margin-bottom:8px">Active Format Mix</div>
        ${Object.entries(mix).map(([f, share]) => `<div class="bar-row">
          <div class="lbl">${esc(f)}</div>
          <div class="bar-track"><div class="bar-fill gold" style="width:${Math.round((share || 0) * 100)}%"></div></div>
          <div class="val">${Math.round((share || 0) * 100)}%</div>
        </div>`).join('')}
      </div>
    </div>
  </div>`;

  return html;
};

V.queue = () => {
  const a = account();
  if (!a) return noAccount();
  const perDay = Math.max(1, Math.round(Number(a.posts_per_day) || 10));
  const queueCounts = S.studio?.pipeline?.counts || {};
  const queuePending = (queueCounts.planned || 0) + (queueCounts.rendering || 0)
    + (queueCounts.ready || 0) + (queueCounts.approved || 0)
    + (queueCounts.awaiting_approval || 0);
  const queueFull = queuePending >= perDay * 3;
  if (!S.posts.length) {
    return `<div class="empty-state">
      <h3>Nothing queued</h3>
      <p>Queue a batch of ${perDay} Reels or test carousels from your sources.</p>
      <button class="btn primary" onclick="UI.planReels(${perDay})" ${queueFull ? 'disabled' : ''}>${queueFull ? 'Queue full' : `Plan ${perDay} Reels`}</button>
      <button class="btn" style="margin-left:6px" onclick="UI.planBatch('carousel', 3)">Plan 3 carousels</button>
    </div>`;
  }

  const groups = { 'Needs attention': [], Scheduled: [], Published: [], Skipped: [] };
  for (const p of S.posts) {
    if (p.status === 'awaiting_approval' || p.status === 'failed') groups['Needs attention'].push(p);
    else if (p.status === 'published') groups.Published.push(p);
    else if (['planned', 'ready', 'approved', 'rendering', 'publishing'].includes(p.status))
      groups.Scheduled.push(p);
    else groups.Skipped.push(p);
  }

  let html = `<div style="display:flex;gap:9px;flex-wrap:wrap;margin-bottom:14px">
    <button class="btn primary sm" onclick="UI.planReels(${perDay})" ${queueFull ? 'disabled' : ''}>${queueFull ? 'Queue full' : `Plan ${perDay} Reels`}</button>
    <button class="btn sm" onclick="UI.planBatch('carousel', 3)">Plan 3 carousels</button>
  </div>`;
  for (const [name, list] of Object.entries(groups)) {
    if (!list.length) continue;
    const expanded = S.queueExpanded.has(name);
    const visible = expanded ? list : list.slice(0, 5);
    html += `<div class="section-hd"><h2>${name}</h2><span class="note">${list.length}</span></div>
      <div class="queue">${visible.map(postCard).join('')}</div>
      ${list.length > 5 ? `<button class="btn ghost sm queue-more" onclick="UI.toggleQueueGroup('${esc(name)}')">
        ${expanded ? 'Show fewer' : `Show all ${list.length}`}</button>` : ''}`;
  }
  return html;
};

function audioTag(a) {
  if (!a || !a.source || a.source === 'silent') return '';
  const isMock = String(a.audio_id || '').startsWith('mock_');
  const name = (isMock && a.preview_title) ? a.preview_title : (a.title || a.audio_id || 'audio');
  const who = (isMock && a.preview_title) ? '' : (a.artist ? ` — ${a.artist}` : '');
  const viral = !isMock && a.source === 'ig_audio' && a.is_viral;
  const src = isMock
    ? `Preview bed (${a.preview_title || 'local'}); simulated IG slot: ${a.title || a.audio_id}`
    : (a.source === 'ig_audio'
      ? (viral ? 'Trending on Instagram right now' : 'Instagram catalogue audio')
      : (a.licence || 'local file'));
  const len = a.duration_s ? ` · ${Math.round(a.duration_s)}s` : '';
  return `<span class="tag ${viral ? 'ok' : 'idle'}" title="${esc(src)}${esc(len)}">`
    + `${viral ? '&#128293;' : '&#9834;'} ${esc(name)}${esc(who)}</span>`;
}

function postCard(p) {
  const publishUncertain = String(p.error || '').startsWith('PUBLISH_UNCERTAIN:');
  const [cls, statusLabel] = STATUS[p.status] || ['idle', p.status];
  const label = publishUncertain ? 'Check Instagram' : statusLabel;
  const m = p.metrics || {};
  const open = S.expanded.has(p.id);
  const vidSrc = (p.media || []).find(isVideoUrl);
  const imgSrc = (p.media || []).find((m) => !isVideoUrl(m)) || p.gif_url || '';
  const thumbInner = vidSrc
    ? `<video class="thumb ratio-9x16" src="${esc(vidSrc)}#t=0.05"${p.gif_url ? ` poster="${esc(p.gif_url)}"` : ''} muted loop playsinline preload="metadata" onmouseenter="this.play().catch(()=>{})" onmouseleave="this.pause();try{this.currentTime=0.05}catch{}"></video>`
    : (imgSrc
      ? `<img class="thumb" src="${esc(imgSrc)}" alt="" loading="lazy">`
      : `<div class="thumb ph">${p.format === 'reel' ? 'reel' : 'pending'}</div>`);
  const thumb = `<div onclick="UI.inspectPost(${p.id})" style="cursor:pointer" title="Preview in Screening Room">${thumbInner}</div>`;

  const metrics = p.status === 'published' ? `<div class="mx">
      <div><b>${fmt(m.reach || 0)}</b> reach</div>
      ${p.format === 'reel' ? `<div><b>${fmt(m.plays || 0)}</b> views</div>` : ''}
      <div><b>${fmt(m.likes || 0)}</b> likes</div>
      <div><b>${fmt(m.saves || 0)}</b> saves</div>
      <div><b>${fmt(m.shares || 0)}</b> sends</div>
      ${m.watch_s ? `<div><b>${Number(m.watch_s).toFixed(1)}s</b> watch</div>` : ''}
      ${p.revenue ? `<div style="color:var(--gold)"><b>${money(p.revenue)}</b> earned</div>` : ''}
    </div>` : '';

  let acts = '';
  if (p.status === 'awaiting_approval') {
    acts = p.review_note
      ? `<button class="btn primary sm" onclick="UI.inspectPost(${p.id})">Review source</button>
        <button class="btn ghost sm" onclick="UI.skip(${p.id})">Skip</button>`
      : `<button class="btn primary sm" onclick="UI.approve(${p.id})">Approve</button>
        <button class="btn ghost sm" onclick="UI.publishNow(${p.id})">Publish now</button>
        <button class="btn ghost sm" onclick="UI.skip(${p.id})">Skip</button>`;
  } else if (p.status === 'failed') {
    acts = publishUncertain
      ? `<button class="btn sm" onclick="UI.retryUncertain(${p.id})">Retry after checking Instagram</button>
        <button class="btn ghost sm" onclick="UI.skip(${p.id})">Skip</button>`
      : `<button class="btn sm" onclick="UI.rerender(${p.id})">Re-render</button>
        <button class="btn ghost sm" onclick="UI.skip(${p.id})">Skip</button>`;
  } else if (p.status === 'planned') {
    acts = `<button class="btn sm" onclick="UI.rerender(${p.id})">Render now</button>
      <button class="btn ghost sm" onclick="UI.skip(${p.id})">Skip</button>`;
  } else if (p.status === 'approved' || p.status === 'ready') {
    acts = `<button class="btn sm" onclick="UI.publishNow(${p.id})">Publish now</button>
      <button class="btn ghost sm" onclick="UI.skip(${p.id})">Skip</button>`;
  } else if (p.status === 'published' && p.permalink) {
    acts = `<a class="btn ghost sm" href="${esc(safeUrl(p.permalink))}" target="_blank" rel="noopener">View</a>`;
  }
  acts = `<button class="btn primary sm" onclick="UI.inspectPost(${p.id})">Screen</button>` + acts;
  if (!publishUncertain) acts += `<button class="btn ghost sm" onclick="UI.editPost(${p.id})">Edit</button>`;

  return `<article class="post">
    ${thumb}
    <div class="body">
      <div class="row">
        <span class="tag ${cls}">${esc(label)}</span>
        <span class="fmt">${esc(p.format)}</span>
        <span class="tag idle">${esc(String(p.topic).replace(/_/g, ' '))}</span>
        ${p.cta_keyword ? `<span class="tag violet">DM: ${esc(p.cta_keyword)}</span>` : ''}
        ${audioTag(p.audio)}
        <span class="hint" style="margin-left:auto">${when(p.published_at || p.scheduled_at)}</span>
      </div>
      <div class="ttl">${esc(p.title)}</div>
      ${p.review_note ? `<div class="review-note"><b>${publishUncertain ? 'Check Instagram before retrying' : 'Source check needed'}</b><br>${esc(p.review_note)}
        ${publishUncertain ? '' : (p.source_url ? `<br>Source: <a href="${esc(safeUrl(p.source_url))}" target="_blank" rel="noopener">${esc(p.source_title || 'Open article')}</a>` : '<br>Source link unavailable; check the account library.')}</div>` : ''}
      <div class="cap ${open ? 'open' : ''}" onclick="UI.toggle(${p.id})"
           title="${esc(open ? 'Collapse' : 'Click to read the whole caption')}"
        >${esc(p.caption)}</div>
      ${(p.caption || '').length > 190 ? `<span class="cap-toggle" role="button"
           tabindex="0" aria-expanded="${open}" onclick="UI.toggle(${p.id})"
           onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();UI.toggle(${p.id})}"
        >${open ? 'Show less' : 'Show full caption'}</span>` : ''}
      ${p.error ? `<div class="hint" style="color:var(--danger);margin-top:6px">${esc(p.error)}</div>` : ''}
      ${p.media?.length > 1 ? `<div class="strip">${p.media.slice(0, 8).map(
        (m) => `<img src="${esc(m)}" alt="" loading="lazy">`).join('')}</div>` : ''}
      ${metrics}
    </div>
    <div class="acts">${acts}</div>
  </article>`;
}

V.library = () => {
  const a = account();
  if (!a) return noAccount();
  const lib = S.library?.library || a.library || {};
  const sources = S.library?.sources || [];

  let html = `<div class="grid c4">
    ${statCard('Articles ingested', fmt(lib.articles || 0))}
    ${statCard('Content pieces', fmt(lib.atoms_total || 0))}
    ${statCard('Unused', fmt(lib.atoms_unused || 0), 'ready to schedule', 'sage')}
    ${statCard('Runway', (lib.runway_days || 0) + 'd', 'at the current rate')}
  </div>`;

  const byKind = lib.by_kind || [];
  const maxKind = Math.max(1, ...byKind.map((k) => k.n));
  html += `<div class="split" style="margin-top:14px">
    <div class="card">
      <h3>Content mix</h3>
      <div class="hint">Each blog post is broken into hooks, tips, myths, mistakes and FAQs.
        A varied mix is what keeps the feed from repeating itself.</div>
      <div style="margin-top:16px">
        ${byKind.map((k) => barRow(k.kind, k.n, maxKind)).join('') || '<div class="hint">Nothing yet.</div>'}
      </div>
    </div>
    <div class="card">
      <h3>Sources</h3>
      <div class="hint">Cadence polls these every 3 hours.</div>
      <div style="margin-top:14px">
        ${sources.map((s) => `<div style="padding:9px 0;border-bottom:1px solid var(--line)">
          <div class="mono" style="color:var(--text);word-break:break-all;font-size:11.5px">${esc(s.url)}</div>
          <div class="hint">${esc(s.last_status || 'not polled yet')} · ${when(s.last_polled)}</div>
        </div>`).join('') || '<div class="hint">No sources yet.</div>'}
      </div>
      <button class="btn ghost sm" style="margin-top:12px;width:100%"
        onclick="UI.addSource()">+ Add a blog or feed</button>
    </div>
  </div>`;

  const atoms = S.library?.atoms || [];
  if (atoms.length) {
    html += `<div class="section-hd"><h2>Recent pieces</h2>
      <span class="note">Highest-scoring first. Quality drives which get used.</span></div>
      <div class="card pad-0"><table>
        <thead><tr><th>Kind</th><th>Text</th><th>Topic</th>
          <th class="num">Quality</th><th class="num">Used</th></tr></thead>
        <tbody>${atoms.slice(0, 40).map((t) => `<tr>
          <td><span class="tag idle">${esc(t.kind)}</span></td>
          <td style="max-width:460px">${esc(t.text)}</td>
          <td class="hint">${esc(String(t.topic).replace(/_/g, ' '))}</td>
          <td class="num mono">${Number(t.quality).toFixed(2)}</td>
          <td class="num mono">${t.used_count}</td>
        </tr>`).join('')}</tbody>
      </table></div>`;
  }
  return html;
};

V.funnel = () => {
  const a = account();
  if (!a) return noAccount();
  const f = S.funnel || {};
  const l = S.links || {};
  const links = l.links || [];

  let html = `<div class="card">
    <h3>Official Books Landing Page &amp; Google Embed</h3>
    <div class="hint">Share your curated book storefront in your IG bio or embed it straight into <strong>Google Sites</strong> (<em>Insert &rarr; Embed &rarr; Embed code</em>) or <strong>Google Blogger</strong> (<em>Pages &rarr; New Page &rarr; HTML view</em>). Every click &amp; sale tracks back here automatically.</div>
    <div class="copyfield" style="margin-top:12px">
      <code>${esc(l.bio_url || '')}</code>
      <button class="btn ghost sm" data-copy="${esc(l.bio_url || '')}">Copy URL</button>
      <a class="btn primary sm" href="${esc(safeUrl(l.bio_url))}" target="_blank" rel="noopener">Open Storefront</a>
    </div>
    <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:12px">
      <button class="btn sm" onclick="UI.copyLandingHtml()">Copy Google Sites / Blogger HTML</button>
      <button class="btn ghost sm" onclick="UI.downloadLandingHtml()">Download landing.html</button>
    </div>
    <div class="hint" style="margin-top:14px">Conversion webhook — point Selar / Gumroad here so purchases credit the exact post or DM:</div>
    <div class="copyfield" style="margin-top:6px">
      <code>${esc(l.conversion_webhook || '')}</code>
      <button class="btn ghost sm" data-copy="${esc(l.conversion_webhook || '')}">Copy</button>
    </div>
  </div>`;

  html += `<div class="section-hd"><h2>Links</h2>
    <button class="btn ghost sm" onclick="UI.addLink()">+ New link</button></div>
    <div class="card pad-0"><table>
      <thead><tr><th>Label</th><th>Short link</th><th class="num">Clicks</th>
        <th class="num">7d</th><th class="num">Sales</th><th class="num">Revenue</th>
        <th class="num">CVR</th><th></th></tr></thead>
      <tbody>${links.map((k) => `<tr>
        <td><strong>${esc(k.label || k.product || '—')}</strong>
          ${k.in_bio ? '<span class="tag ok" style="margin-left:6px">bio</span>' : ''}</td>
        <td><span class="mono" style="cursor:pointer" data-copy="${esc(k.short_url)}"
            role="button" tabindex="0" title="Click to copy">/l/${esc(k.slug)}</span></td>
        <td class="num mono">${fmt(k.clicks)}</td>
        <td class="num mono">${fmt(k.clicks_7d)}</td>
        <td class="num mono">${fmt(k.sales)}</td>
        <td class="num mono" style="color:var(--gold)">${money(k.revenue)}</td>
        <td class="num mono">${pct(k.cvr)}</td>
        <td class="num"><button class="btn ghost sm" onclick="UI.delLink(${k.id})">Delete</button></td>
      </tr>`).join('') || '<tr><td colspan="8" class="hint" style="padding:22px">No links yet.</td></tr>'}
      </tbody></table></div>`;

  const rules = f.rules || [];
  html += `<div class="section-hd"><h2>Comment-to-DM &amp; Inbox Books Funnel</h2>
    <div style="display:flex;gap:10px;align-items:center">
      <span class="note">${f.dms_sent || 0} DMs sent in ${f.days || 30} days</span>
      <button class="btn ghost sm" onclick="UI.syncFunnel()">Sync Book Replies</button>
    </div></div>
    <div class="card">
      <div class="hint" style="margin-bottom:14px">Replies automatically when someone comments a keyword or asks for <em>price / book / link</em> on any post, OR sends a direct message to your IG inbox — delivering direct checkout links + your landing page.</div>
      ${rules.map((r) => `<div style="display:flex;gap:12px;align-items:flex-start;
          padding:12px 0;border-top:1px solid var(--line)">
        <span class="tag violet" style="font-size:12px">${esc(r.keyword)}</span>
        <div style="flex:1;min-width:0">
          <div style="font-size:12.5px;color:var(--muted);white-space:pre-wrap">${esc(r.reply_text)}</div>
          <div class="hint">${r.recent || 0} sent recently · ${r.sent_count} all time ·
            cap ${r.cap_per_day}/day</div>
        </div>
        <button class="btn ghost sm" onclick="UI.delRule(${r.id})">Delete</button>
      </div>`).join('') || '<div class="hint">No triggers yet.</div>'}
      <button class="btn ghost sm" style="margin-top:12px" onclick="UI.addRule()">+ Add trigger</button>
    </div>`;

  const attention = f.needs_attention || [];
  html += `<div class="section-hd"><h2>Needs your reply</h2>
    <span class="note">Cadence never answers a medical question. These are held for you.</span></div>
    <div class="card pad-0"><table>
      <thead><tr><th>From</th><th>Comment</th><th>Type</th><th>On</th><th></th></tr></thead>
      <tbody>${attention.map((c) => `<tr>
        <td class="mono">@${esc(c.from_user)}</td>
        <td style="max-width:420px">${esc(c.text)}</td>
        <td><span class="tag ${c.intent === 'medical' ? 'err' : c.intent === 'spam' ? 'idle' : 'wait'}">${esc(c.intent)}</span></td>
        <td class="hint">${esc(c.title || '—')}</td>
        <td class="num"><button class="btn ghost sm" onclick="UI.handled(${c.id})">Done</button></td>
      </tr>`).join('') || '<tr><td colspan="5" class="hint" style="padding:22px">Nothing waiting.</td></tr>'}
      </tbody></table></div>`;

  return html;
};

V.analytics = () => {
  const a = account();
  if (!a) return noAccount();
  const an = S.analytics;
  if (!an) return skeleton();

  const growth = (an.growth || []).map((g) => ({
    y: g.followers,
    label: new Date(g.captured_at * 1000).toLocaleDateString(undefined, { month: 'short', day: 'numeric' }),
  }));
  const rev = an.revenue || {};
  const perf = an.performance || {};
  const measured = Number(perf.measured_posts) || 0;
  const updated = Number(perf.metrics_updated_at) || 0;

  let html = `<div class="grid c4">
    ${statCard('Reach', measured ? fmt(perf.reach) : '—', `${measured} of ${fmt(perf.published_posts || 0)} published posts measured`)}
    ${statCard('Reel views', measured ? fmt(perf.plays) : '—', measured ? `Latest data ${when(updated)}` : 'Waiting for Instagram insights', 'sage')}
    ${statCard('Saves · shares', measured ? `${fmt(perf.saves)} · ${fmt(perf.shares)}` : '—', measured ? `${fmt(perf.likes)} likes · ${fmt(perf.comments)} comments` : 'No post data received yet')}
    ${statCard('Followers', a.profile_updated_at ? fmt(a.followers) : '—',
      a.profile_updated_at ? (a.followers_delta_7d === null ? `No 7-day baseline · updated ${when(a.profile_updated_at)}` : `${a.followers_delta_7d >= 0 ? '+' : ''}${fmt(a.followers_delta_7d)} in 7d · updated ${when(a.profile_updated_at)}`) : 'Waiting for account insights', 'sage')}
  </div>`;

  html += `<div class="analytics-meta">${updated
    ? `Post insights are current through ${new Date(updated * 1000).toLocaleString()}. Totals use the latest available snapshot for each post.`
    : 'No post insights have been synced yet. Published posts appear here after Instagram returns their first measurements.'}
    <span>${fmt(perf.published_posts || 0)} posts published · ${an.days || 30}-day window</span></div>`;

  html += `<div class="grid c2" style="margin:12px 0">
    ${statCard('Skipped in first 3s', Number(perf.skip_samples) ? pct((Number(perf.skip_rate) || 0) * 100) : '—', Number(perf.skip_samples) ? `${fmt(perf.skip_samples)} Reels measured` : 'Waiting for Reel skip insights')}
    ${statCard('Average Reel watch time', Number(perf.watch_samples) ? `${Number(perf.avg_watch_s).toFixed(1)}s` : '—', Number(perf.watch_samples) ? `${fmt(perf.watch_samples)} Reels measured` : 'Waiting for Reel watch insights')}
  </div>`;

  html += `<div class="grid c4 analytics-commerce">
    ${statCard('Tracked revenue', money(rev.revenue || 0), `${rev.days || an.days || 30}-day link window`, 'gold')}
    ${statCard('Link sales', fmt(rev.sales || 0), `${fmt(rev.clicks || 0)} tracked clicks`)}
    ${statCard('Click to sale', pct(rev.cvr || 0), 'Tracked link conversions')}
    ${statCard('Attributed follows', measured ? fmt(perf.follows || 0) : '—', measured ? `${fmt(perf.profile_taps || 0)} profile visits` : 'No post data received yet')}
  </div>`;

  html += `<div class="section-hd"><h2>Follower growth</h2></div>
    <div class="card">${lineChart(growth)}</div>`;

  const bf = an.by_format || [];
  const maxReach = Math.max(1, ...bf.map((f) => f.avg_reach || 0));
  const mix = an.format_mix || {};
  html += `<div class="split" style="margin-top:14px">
    <div class="card">
      <h3>Average reach by format</h3>
      <div class="hint">Each published post is counted once, using its latest Instagram insights snapshot.</div>
      <div style="margin-top:16px">
        ${bf.map((f) => Number(f.measured_posts)
          ? `${barRow(`${f.format} · ${f.measured_posts} measured`, Math.round(f.avg_reach || 0), maxReach)}<div class="hint" style="margin:-3px 0 10px 12px">${f.avg_saves == null ? '—' : fmt(Math.round(f.avg_saves))} avg saves · ${f.avg_shares == null ? '—' : fmt(Math.round(f.avg_shares))} avg shares</div>`
          : `<div class="bar-row"><div class="lbl">${esc(f.format)}</div><div class="hint">No post insights synced yet</div></div>`).join('')
          || '<div class="hint">No published posts with metrics yet.</div>'}
      </div>
    </div>
    <div class="card">
      <h3>Current format mix</h3>
      <div class="hint">What the queue and feed actually look like.</div>
      <div style="margin-top:16px">
        ${Object.entries(mix).map(([k, v]) => barRow(k, Math.round(v * 100), 100, true)).join('')}
      </div>
    </div>
  </div>`;

  const arms = an.arms || [];
  html += `<div class="section-hd"><h2>What the model learned</h2>
    <span class="note">Each row shows how a creative treatment performed for a topic, format and posting window.</span></div>
    <div class="card pad-0"><table>
      <thead><tr><th>Topic</th><th>Format</th><th>Hook</th><th>Hour</th>
        <th class="num">Tried</th><th class="num">Score</th><th class="num">Revenue</th></tr></thead>
      <tbody>${arms.map((m) => `<tr>
        <td>${esc(String(m.topic).replace(/_/g, ' '))}</td>
        <td><span class="fmt">${esc(m.format)}</span></td>
        <td class="hint">${esc(strategyName(m.hook_style))}</td>
        <td class="mono">${m.hour_bucket * 4}:00–${m.hour_bucket * 4 + 3}:59</td>
        <td class="num mono">${m.trials}</td>
        <td class="num"><div style="display:flex;align-items:center;gap:8px;justify-content:flex-end">
          <div class="bar-track" style="width:60px"><div class="bar-fill"
            style="width:${Math.round(m.est * 100)}%"></div></div>
          <span class="mono">${(m.est * 100).toFixed(0)}</span></div></td>
        <td class="num mono" style="color:var(--gold)">${money(m.revenue)}</td>
      </tr>`).join('') || '<tr><td colspan="7" class="hint" style="padding:22px">The model needs a few published posts with metrics before it has anything to say.</td></tr>'}
      </tbody></table></div>`;

  const top = an.top_posts || [];
  if (top.length) {
    html += `<div class="section-hd"><h2>Top earning posts</h2></div>
      <div class="card pad-0"><table>
        <thead><tr><th>Post</th><th>Format</th><th class="num">Sales</th>
          <th class="num">Revenue</th></tr></thead>
        <tbody>${top.map((p) => `<tr>
          <td style="max-width:460px">${esc(p.title)}</td>
          <td><span class="fmt">${esc(p.format)}</span></td>
          <td class="num mono">${p.sales}</td>
          <td class="num mono" style="color:var(--gold)">${money(p.revenue)}</td>
        </tr>`).join('')}</tbody></table></div>`;
  }

  const rl = an.rate_limits || {};
  html += `<div class="section-hd"><h2>Rate limits</h2>
    <span class="note">Enforced locally, well under Instagram's own caps.</span></div>
    <div class="card"><div class="grid c4" style="gap:18px">
      ${Object.entries(rl).map(([k, v]) => `<div>
        <div class="hint" style="text-transform:uppercase;letter-spacing:.08em;font-weight:600;font-size:10.5px">${esc(k)}</div>
        <div style="font-size:18px;font-weight:620;font-variant-numeric:tabular-nums;margin:4px 0">
          ${v.used} <span style="color:var(--faint);font-size:13px">/ ${v.cap}</span></div>
        <div class="bar-track"><div class="bar-fill ${v.used / v.cap > .8 ? 'gold' : ''}"
          style="width:${Math.min(100, (v.used / v.cap) * 100)}%"></div></div>
      </div>`).join('')}
    </div></div>`;

  return html;
};

V.report = () => {
  const a = account(), rep = S.report;
  if (!a) return noAccount();
  if (!rep) return skeleton();
  const prod = rep.production || {};
  const perf = rep.performance || {};
  const fun = rep.funnel || {};
  const ads = rep.ads || {};
  const byFmt = prod.by_format || {};
  const showcases = rep.showcases || [];

  let html = `<div class="grid c4">
    ${statCard('Reels · Carousels', `${byFmt.reel || 0} · ${byFmt.carousel || 0}`,
      `${prod.unique_reels || 0} unique Reel scripts · ${prod.articles || 0} articles`, 'sage')}
    ${statCard('Measured Reach', fmt(perf.reach || 0),
      `${fmt(perf.saves || 0)} saves · ${fmt(perf.shares || 0)} sends · ${fmt(perf.replays || 0)} replays`)}
    ${statCard('DM & Link Funnel', `${fmt(fun.dms_sent || 0)} DMs → ${fmt(fun.clicks || 0)} clicks`,
      `${fun.rules_count || 0} triggers active`)}
    ${statCard('Attributed Revenue', money((fun.revenue || 0) + (ads.revenue || 0)),
      `${fun.sales || 0} organic · ${Number(ads.roas || 0).toFixed(2)}x Ads ROAS`, 'gold')}
  </div>`;

  html += `<div class="card" style="margin-top:16px">
    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:12px">
      <div>
        <h3 style="margin-bottom:2px">Complete Pitch Brief &amp; Shareable Link</h3>
        <div class="hint">Ready-to-send summary for partners, brands, or prospects.</div>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button class="btn primary sm" onclick="copy(S.report?.pitch_text || '')">Copy Pitch Brief</button>
        <button class="btn sm" onclick="copy(S.report?.share_url || '')">Copy Share URL</button>
        <a class="btn ghost sm" href="${esc(safeUrl('/r/' + (rep.report_token || '')))}" target="_blank" rel="noopener">Open Public Deck</a>
      </div>
    </div>
    <pre style="white-space:pre-wrap;background:var(--bg);padding:14px;border-radius:10px;border:1px solid var(--line);font-size:12.5px;line-height:1.55;margin:0">${esc(rep.pitch_text || '')}</pre>
  </div>`;

  html += `<div class="section-hd"><h2>Produced Reels &amp; Carousels</h2>
    <span class="note">Shareable creative outputs rendered from your content library.</span></div>
    <div class="grid c4">${showcases.map((sc) => `<div class="card" style="padding:10px">
      ${sc.thumb_url
        ? `<img src="${esc(sc.thumb_url)}" alt="" style="width:100%;height:190px;object-fit:cover;border-radius:8px;background:var(--bg)">`
        : `<div style="height:190px;border-radius:8px;background:var(--bg);display:flex;align-items:center;justify-content:center;color:var(--faint);font-size:12px">${esc(sc.format)} ready</div>`}
      <div style="display:flex;justify-content:space-between;align-items:center;margin-top:8px;gap:6px">
        <span class="fmt">${esc(sc.format)}</span>
        ${sc.cta_keyword ? `<span class="tag violet">${esc(sc.cta_keyword)}</span>` : ''}
      </div>
      <div style="font-size:12.5px;font-weight:600;margin-top:6px;line-height:1.3">${esc((sc.title || '').slice(0, 72))}</div>
      ${sc.audio_label ? `<div class="hint" style="margin-top:4px">&#9834; ${esc(sc.audio_label)}</div>` : ''}
    </div>`).join('') || '<div class="hint">Render Reels or Carousels to populate visual previews.</div>'}</div>`;

  return html;
};

V.ads = () => {
  const a = account(), d = S.ads, o = S.overview;
  if (!a) return noAccount();
  if (!d) return skeleton();
  const adAcc = d.ad_account || {};
  const sum = d.summary || {};
  const adDry = o?.ad_dry_run ?? true;
  const adAuto = o?.ad_autopilot ?? false;

  let html = `<div class="grid c4">
    ${statCard('Ad spend (7d)', money((sum.spend_cents || 0) / 100), adDry ? 'dry-run simulator' : 'live Meta Ads')}
    ${statCard('Impressions', fmt(sum.impressions || 0), `${fmt(sum.clicks || 0)} clicks · ${(Number(sum.ctr || 0) * 100).toFixed(2)}% CTR`, 'sage')}
    ${statCard('Blog reads (LPV)', fmt(sum.lpv || 0), `${Math.round(Number(adAcc.blog_share ?? 0.7) * 100)}% budget → blog`, 'gold')}
    ${statCard('Book sales / ROAS', `${fmt(sum.purchases || 0)} · ${Number(sum.roas || 0).toFixed(2)}x`, `${money((sum.rev_cents || 0) / 100)} revenue`, 'gold')}
  </div>`;

  html += `<div class="card" style="margin-top:16px">
    <div class="row" style="justify-content:space-between;flex-wrap:wrap;gap:12px">
      <div>
        <h3 style="margin-bottom:4px">Autonomous Ad Engine · ${esc(adAcc.ad_account_id || 'not configured')}</h3>
        <div class="hint">Cap: <b>${money((adAcc.daily_budget_cap_cents || 2500) / 100)}/day</b>
          · Blog/Book split: <b>${Math.round(Number(adAcc.blog_share ?? 0.7) * 100)}% / ${100 - Math.round(Number(adAcc.blog_share ?? 0.7) * 100)}%</b>
          · Pixel: <code>${esc(adAcc.pixel_id || 'none')}</code></div>
      </div>
      <div class="row" style="gap:8px;flex-wrap:wrap">
        <button class="btn ${adDry ? 'ghost' : 'primary'} sm" onclick="UI.setAdFlag('ad_dry_run', ${!adDry})">
          ${adDry ? 'Mode: Dry-Run' : 'Mode: Live Meta Ads'}
        </button>
        <button class="btn ${adAuto ? 'primary' : 'ghost'} sm" onclick="UI.setAdFlag('ad_autopilot', ${!adAuto})">
          ${adAuto ? 'Ad Autopilot: ON' : 'Ad Autopilot: OFF'}
        </button>
        <button class="btn primary sm" onclick="UI.adsPlan()">Plan blog + book funnel</button>
        <button class="btn sm" onclick="UI.adsOptimize()">Sync &amp; optimize now</button>
        <button class="btn ghost sm" onclick="UI.adsSnippet()">Blogger Pixel &amp; GIF embed</button>
      </div>
    </div>
  </div>`;

  if (S.snippet) {
    html += `<div class="card" style="margin-top:16px">
      <h3>Blogger Integration Snippet (Pixel + CAPI EventID + GIF Book Card)</h3>
      <div class="hint" style="margin-bottom:8px">Paste the Pixel script into Blogger Theme &lt;head&gt; and the GIF book card into your posts or sidebar.</div>
      <textarea readonly style="width:100%;height:120px;font-family:monospace;font-size:12px;margin-bottom:8px">${esc(S.snippet.pixel_head_html)}</textarea>
      <textarea readonly style="width:100%;height:120px;font-family:monospace;font-size:12px">${esc(S.snippet.blog_widget_html)}</textarea>
    </div>`;
  }

  const cmps = d.campaigns || [];
  if (cmps.length) {
    html += `<div class="section-hd"><h2>Campaigns (${cmps.length})</h2>
      <span class="note">Traffic builds Website Custom Audiences on your blog; Sales retargets readers to your Selar books.</span></div>
      <div class="card tight"><table>
        <thead><tr><th>Campaign</th><th>Stage</th><th>Objective</th><th class="num">Daily budget</th><th>Status</th><th></th></tr></thead>
        <tbody>${cmps.map((c) => `<tr>
          <td><b>${esc(c.name)}</b><div class="hint mono">${esc(c.meta_campaign_id)}</div></td>
          <td><span class="tag ${c.funnel_stage === 'blog' ? 'ok' : 'violet'}">${esc(c.funnel_stage)}</span></td>
          <td class="mono">${esc(c.objective)}</td>
          <td class="num mono">${money((c.daily_budget_cents || 0) / 100)}</td>
          <td><span class="tag ${c.status === 'ACTIVE' ? 'ok' : 'idle'}">${esc(c.status)}</span></td>
          <td class="num"><button class="btn ghost sm" onclick="UI.adsToggleCampaign(${c.id}, '${c.status === 'ACTIVE' ? 'PAUSED' : 'ACTIVE'}')">${c.status === 'ACTIVE' ? 'Pause' : 'Activate'}</button></td>
        </tr>`).join('')}</tbody>
      </table></div>`;
  }

  const crs = d.creatives || [];
  if (crs.length) {
    html += `<div class="section-hd"><h2>Creative Reels &amp; GIF Ads (${crs.length})</h2>
      <span class="note">MP4 for Reels Ads; palette-optimized GIFs for blog embeds &amp; feed creatives.</span></div>
      <div class="grid c3">${crs.slice(0, 6).map((cr) => `<div class="card">
        ${cr.gif_url ? `<img src="${esc(cr.gif_url)}" alt="" style="width:100%;max-height:220px;object-fit:contain;border-radius:10px;margin-bottom:10px" loading="lazy">` : ''}
        <div class="row" style="gap:6px;margin-bottom:6px">
          <span class="tag idle">${esc(String(cr.archetype).replace(/_/g, ' '))}</span>
          <span class="tag ${cr.compliance_ok ? 'ok' : 'err'}">${cr.compliance_ok ? 'Policy OK' : 'Review'}</span>
        </div>
        <div style="font-weight:620;margin-bottom:4px">${esc(cr.headline)}</div>
        <div class="hint" style="margin-bottom:10px">${esc((cr.primary_text || '').slice(0, 110))}…</div>
        <div class="row" style="gap:8px">
          <button class="btn sm" onclick="UI.adsRenderCreative(${cr.id})">Render MP4 + GIF</button>
          ${cr.gif_url ? `<a class="btn ghost sm" href="${esc(cr.gif_url)}" target="_blank" rel="noopener">Open GIF</a>` : ''}
        </div>
      </div>`).join('')}</div>`;
  }

  const auds = d.audiences || [];
  const decs = d.decisions || [];
  html += `<div class="grid c2" style="margin-top:16px">
    <div class="card"><h3>Target Audiences (${auds.length})</h3>
      ${auds.map((au) => `<div class="row" style="justify-content:space-between;padding:6px 0;border-bottom:1px solid var(--line)">
        <span><b>${esc(au.name)}</b> <span class="tag idle">${esc(au.kind)}</span></span>
        <span class="mono hint">${fmt(au.estimated_size)}</span>
      </div>`).join('') || '<div class="hint">Click "Plan blog + book funnel" to build audiences.</div>'}
    </div>
    <div class="card"><h3>Optimizer Decisions &amp; CAPI Events (${decs.length})</h3>
      ${decs.slice(0, 8).map((dc) => `<div style="padding:6px 0;border-bottom:1px solid var(--line)">
        <span class="tag ${dc.action === 'pause_ad' ? 'err' : dc.action === 'scale_up' ? 'ok' : 'idle'}">${esc(dc.action)}</span>
        <span style="margin-left:6px">${esc(dc.reason)}</span>
      </div>`).join('') || '<div class="hint">No optimizer decisions recorded yet.</div>'}
    </div>
  </div>`;

  return html;
};

V.settings = () => {
  const o = S.overview, sys = S.system;
  if (!o) return skeleton();
  const a = account();

  let html = '';

  if (a) {
    html += `<div class="card">
      <h3>@${esc(a.handle)}</h3>
      <div class="hint">Automatic publishing sends eligible posts on schedule. Posts that trigger a source review stay in the queue for you.</div>
      <div class="grid c2" style="margin-top:16px">
        <label class="f"><span>Display name</span>
          <input type="text" id="s-name" value="${esc(a.display_name)}"></label>
        <label class="f"><span>Timezone</span>
          <input type="text" id="s-tz" value="${esc(a.timezone)}"
            placeholder="Africa/Harare"></label>
        <label class="f"><span>Publishing pace · maximum 15 per day</span>
          <input type="number" id="s-ppd" step="1" min="1" max="15"
            value="${Math.min(15, Math.max(1, Number(a.posts_per_day) || 15))}">
          <span class="hint">This is a daily target. Cadence spaces posts through active hours; it never sends the whole batch at once.</span></label>
        <label class="f"><span>Status</span>
          <select id="s-status">
            ${['active', 'paused', 'draft'].map((v) =>
              `<option value="${v}" ${a.status === v ? 'selected' : ''}>${v}</option>`).join('')}
          </select></label>
      </div>
      <div class="grid c2" style="margin-bottom:4px">
        <label class="f"><span>Palette</span>
          <select id="s-palette">
            ${['auto','sage','clay','slate','mist','ink','bloom'].map((p) =>
              `<option value="${p}" ${(a.brand?.palette || 'sage') === p ? 'selected' : ''}>${p}</option>`).join('')}
          </select></label>
        <label class="f"><span>Layout</span>
          <select id="s-layout">
            ${['editorial','centered','framed'].map((l) =>
              `<option value="${l}" ${(a.brand?.layout || 'editorial') === l ? 'selected' : ''}>${l}</option>`).join('')}
          </select></label>
      </div>
      <div class="hint" style="margin:-6px 0 16px">
        Compare them all with <code class="mono">python scripts/style_preview.py</code>.
        Changing either re-renders anything still in the queue.
      </div>
      ${audioPanel()}
      <div style="display:flex;gap:9px;flex-wrap:wrap">
        <button class="btn primary" onclick="UI.saveAccount()">Save</button>
        <button class="btn" onclick="UI.connect()">Connection…</button>
        <button class="btn ghost" onclick="UI.newAccount()">+ Add account</button>
        <button class="btn danger" onclick="UI.delAccount()">Delete account</button>
      </div>
    </div>`;
  }

  html += `<div class="section-hd"><h2>System</h2></div>`;
  if (sys) {
    const m = sys.memory || {}, s = m.system || {};
    html += `<div class="grid c3">
      ${statCard('Process memory', Math.round(m.rss_mb || 0) + ' MB',
        `ceiling ${m.ceiling_mb} MB`)}
      ${statCard('Host memory', s.total_mb ? Math.round(s.available_mb) + ' MB' : '—',
        s.total_mb ? `free of ${Math.round(s.total_mb)} MB` : 'unknown')}
      ${statCard('Caption engine', sys.llm?.live ? esc(sys.llm.provider) : 'offline',
        sys.llm?.live ? 'model connected' : 'templates, no API key needed')}
    </div>`;

    html += `<div class="card" style="margin-top:14px">
      <h3>Capabilities</h3>
      <div style="margin-top:12px;display:flex;flex-wrap:wrap;gap:8px">
        <span class="tag ${sys.ffmpeg ? 'ok' : 'err'}">ffmpeg ${sys.ffmpeg ? 'found' : 'missing'}</span>
        <span class="tag ${sys.fonts?.bold ? 'ok' : 'wait'}">${sys.fonts?.bold ? 'fonts ok' : 'default font'}</span>
        <span class="tag ${sys.dry_run ? 'wait' : 'ok'}">${sys.dry_run ? 'dry run' : 'live'}</span>
        <span class="tag ${sys.private_adapter_enabled ? 'err' : 'ok'}">
          private adapter ${sys.private_adapter_enabled ? 'ENABLED' : 'off'}</span>
      </div>
      ${sys.private_adapter_enabled ? `<div class="banner danger" style="margin-top:14px">
        <div>The private adapter is enabled. It drives Instagram's internal API,
        which breaches the Terms of Use and can get the account restricted or
        disabled. Everything that earns money here works on the official API —
        see <code class="mono">docs/ADAPTERS.md</code>.</div></div>` : ''}
    </div>`;

    html += storagePanel(sys.persistence);

    const jobs = sys.scheduler?.jobs || [];
    html += `<div class="section-hd"><h2>Scheduled jobs</h2>
      <span class="note">${sys.scheduler?.running ? 'Running' : 'Stopped'}</span></div>
      <div class="card pad-0"><table>
        <thead><tr><th>Job</th><th>Does</th><th>Next run</th><th></th></tr></thead>
        <tbody>${jobs.map((j) => `<tr>
          <td class="mono">${esc(j.id)}</td>
          <td class="hint">${esc(j.name)}</td>
          <td class="hint">${j.next_run ? new Date(j.next_run).toLocaleTimeString() : '—'}</td>
          <td class="num"><button class="btn ghost sm" data-job="${esc(j.id)}">Run now</button></td>
        </tr>`).join('')}</tbody></table></div>`;
  }

  html += `<div class="section-hd"><h2>Log</h2></div><div class="card">${renderLog()}</div>`;
  return html;
};

function storagePanel(ps) {
  if (!ps) return '';
  const mount = ps.mount || {};
  const mongo = ps.mongo || {};
  const mongoOk = !!(mongo.active && mongo.ok);
  const mongoCfg = !!mongo.configured;
  const lost = mount.state === 'ephemeral' && !mongoCfg;
  const proven = ps.persistent || mongoOk;

  // Three states worth distinguishing, because the action differs for each:
  // the data WILL be lost; it survived a redeploy and is proven; or it is on a
  // volume but no redeploy has happened yet to prove the volume is kept.
  const tone = lost ? 'danger' : (proven ? 'ok' : 'wait');
  const headline = lost
    ? 'Your data will be lost on the next deploy'
    : (mongoOk
      ? 'Protected by MongoDB Snapshot Mirror'
      : (proven ? `Data has survived ${ps.boots} restarts`
                : 'Data is on a volume — not yet proven across a deploy'));

  const body = lost
    ? `<div>${esc(mount.message)}</div>`
    : (mongoOk
      ? `<div>SQLite snapshots mirror automatically to MongoDB (${mongo.size_kb || 0} KB, ${mongo.accounts || ps.accounts} account(s)).${mongo.error ? ' Note: ' + esc(mongo.error) : ''}</div>`
      : (proven
      ? `<div>${esc(mount.message || ps.data_dir)} Everything that would hurt to
         lose — the connected account, the content library, what the model has
         learned — is being kept.</div>`
      : `<div>${esc(mount.message || ps.data_dir)} Redeploy once and come back:
         if the restart count below goes up, persistence is proven. If it
         resets to 1, the volume is being recreated each deploy and accounts
         will keep disappearing.</div>`));

  const mongoTag = mongoOk
    ? `<span class="tag ok">MongoDB synced${mongo.size_kb ? ` (${mongo.size_kb} KB)` : ''}</span>`
    : (mongoCfg
      ? `<span class="tag wait" title="${esc(mongo.error || 'Waiting for first sync')}">MongoDB configured</span>`
      : `<span class="tag idle">MongoDB unset</span>`);

  return `<div class="card" style="margin-top:14px">
    <div style="display:flex;justify-content:space-between;align-items:center">
      <h3>Storage &amp; MongoDB Mirror</h3>
      ${mongoCfg ? `<button class="btn ghost sm" onclick="UI.syncMongo()">Sync MongoDB now</button>` : ''}
    </div>
    <div class="banner ${tone === 'ok' ? '' : tone}" style="margin-top:12px">
      <div><b>${esc(headline)}</b><br>${body}</div></div>
    <div style="margin-top:12px;display:flex;flex-wrap:wrap;gap:8px">
      <span class="tag ${mount.state === 'ephemeral' ? 'err' : 'ok'}">${esc(mount.state || 'unknown')}</span>
      ${mongoTag}
      <span class="tag ${proven ? 'ok' : 'wait'}">${ps.boots} restart(s)</span>
      <span class="tag ${ps.backups ? 'ok' : 'wait'}">${ps.backups} backup(s)</span>
      <span class="tag ${ps.accounts ? 'ok' : 'wait'}">${ps.accounts} account(s)</span>
    </div>
    <div class="hint" style="margin-top:10px">${esc(ps.data_dir || '')}</div>
  </div>`;
}

function audioPanel() {
  const au = S.audio;
  if (!au) return '';

  const supported = au.supported;
  const warn = supported ? '' : `<div class="banner" style="margin:12px 0">
    <div>This connection can't reach Instagram's audio catalogue. The Audio API
    needs the <b>Facebook Login</b> auth path — apps on Instagram Login are
    excluded. Cadence will mix a local royalty-free track instead; drop files in
    <code class="mono">${esc(au.music_dir || 'cadence/assets/music')}</code>.</div></div>`;

  const trialPct = Math.round((au.trial_rate || 0) * 100);

  return `<div style="border-top:1px solid var(--line);margin:18px 0 0;padding-top:18px">
    <h3 style="margin-bottom:10px">Audio &amp; reach</h3>
    ${warn}
    <label class="switch" style="margin-bottom:14px">
      <input type="checkbox" id="s-audio" ${au.use_trending_audio ? 'checked' : ''}
        ${supported ? '' : 'disabled'}>
      <span class="track"></span>
      <span>Attach Instagram audio to Reels
        <span class="hint">${au.instagram_tracks} cached ·
          <b style="color:var(--sage)">${au.trending_now || 0} trending now</b> ·
          ${au.original_sounds || 0} original sounds · ${au.local_tracks} local</span></span>
    </label>

    ${(au.viral || []).length ? `<div style="margin-bottom:16px">
      <div class="hint" style="margin-bottom:8px">Trending right now — freshness
        decays over about a week, so these rotate on their own:</div>
      <div class="card pad-0" style="background:var(--bg)"><table>
        <thead><tr><th>Sound</th><th>Type</th><th class="num">Rank</th>
          <th class="num">Length</th><th class="num">Freshness</th></tr></thead>
        <tbody>${au.viral.slice(0, 6).map((t) => `<tr>
          <td>${esc(t.title || t.audio_id)}
            ${t.artist ? `<span class="hint"> ${esc(t.artist)}</span>` : ''}</td>
          <td><span class="tag ${t.audio_type === 'original_sound' ? 'violet' : 'idle'}">
            ${t.audio_type === 'original_sound' ? 'original' : 'music'}</span></td>
          <td class="num mono">#${t.trending_rank}</td>
          <td class="num mono">${(t.duration_ms / 1000).toFixed(0)}s</td>
          <td class="num"><div style="display:flex;align-items:center;gap:8px;justify-content:flex-end">
            <div class="bar-track" style="width:48px"><div class="bar-fill"
              style="width:${Math.round(t.freshness * 100)}%"></div></div>
            <span class="mono">${Math.round(t.freshness * 100)}</span></div></td>
        </tr>`).join('')}</tbody>
      </table></div>
    </div>` : ''}

    <label class="f" style="max-width:320px">
      <span>Trial Reels — ${trialPct}% of Reels go to non-followers first</span>
      <input type="number" id="s-trial" min="0" max="100" step="5" value="${trialPct}"
        ${au.trial_supported ? '' : 'disabled'}>
      <span class="hint" style="margin-top:5px;display:block">
        A trial is shown only to people who don't follow you, so it tests content
        cold without spending your audience's attention. Instagram can graduate a
        winner to your feed by itself. 25–30% is a sensible setting.</span>
    </label>

    <div style="display:flex;gap:9px;flex-wrap:wrap;margin-top:6px">
      <button class="btn ghost sm" onclick="UI.refreshAudio()"
        ${supported ? '' : 'disabled'}>Refresh trending audio</button>
      <button class="btn ghost sm" onclick="UI.runJob('recycle')">Recycle winners now</button>
    </div>

    <div style="margin-top:16px;padding-top:14px;border-top:1px solid var(--line)">
      <div class="hint" style="margin-bottom:8px"><b>Instagram Viral Sound Zone</b> — search trending
        music &amp; original sounds (Afrobeat, Amapiano, Noma, Afropop) and pin any track directly to the next queued Reel:</div>
      <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:8px">
        ${['afrobeat', 'amapiano', 'noma', 'afro chill', 'upbeat', ''].map((q) =>
          `<button type="button" class="btn ghost sm" onclick="UI.quickAudioSearch('${q}')">${q ? esc(q.replace(/\b\w/g, (c) => c.toUpperCase())) : 'Trending Now'}</button>`
        ).join('')}
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
        <input type="text" id="ig-sound-q" placeholder="Search Afrobeat, Amapiano, Noma, or artist…"
          style="max-width:260px">
        <select id="ig-sound-type" style="max-width:160px">
          <option value="">All sounds</option>
          <option value="music">Music only</option>
          <option value="original_sound">Original sounds</option>
        </select>
        <button class="btn sm" onclick="UI.searchAudio()">Search sounds</button>
      </div>
      <div id="ig-sound-results" style="margin-top:10px"></div>
    </div>

    ${(au.top || []).length ? `<div style="margin-top:16px">
      <div class="hint" style="margin-bottom:8px">Tracks that performed best for you:</div>
      ${au.top.slice(0, 5).map((t) => `<div class="bar-row">
        <div class="lbl" style="width:150px;flex:0 0 150px">${esc(t.title || t.audio_id)}</div>
        <div class="bar-track"><div class="bar-fill" style="width:${Math.round(t.est * 100)}%"></div></div>
        <div class="val">${t.trials}&times;</div>
      </div>`).join('')}
    </div>` : ''}
  </div>`;
}

function renderLog() {
  if (!S.events.length) return '<div class="hint">No activity recorded yet.</div>';
  return `<div class="log">${S.events.map((e) => `
    <div class="ln ${esc(e.level)}">
      <span class="ts">${clock(e.ts)}</span>
      <span class="sc">${esc(e.scope)}</span>
      <span class="ms">${esc(e.message)}</span>
    </div>`).join('')}</div>`;
}

const noAccount = () => `<div class="empty-state">
  <h3>Pick an account</h3><p>Select one from the sidebar, or add your first.</p>
  <button class="btn primary" onclick="UI.newAccount()">Add account</button></div>`;

const skeleton = () => `<div class="grid c4">${'<div class="card skel" style="height:104px"></div>'.repeat(4)}</div>
  <div class="card skel" style="height:220px;margin-top:14px"></div>`;

/* ── modals ───────────────────────────────────────────────────────────── */
let _modalReturnFocus = null;

/* Escape closes the dialog. Without this the only way out of a modal is the
 * Cancel button, which keyboard users reasonably do not expect. */
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && $('#modal-root').firstElementChild) {
    event.preventDefault();
    UI.closeModal();
  }
});

function rawModal(bodyHtml, wide = false) {
  _modalReturnFocus = document.activeElement;
  $('#modal-root').innerHTML = `<div class="modal-bg" onclick="if(event.target===this)UI.closeModal()">
    <div class="modal${wide ? ' wide' : ''}" role="dialog" aria-modal="true">${bodyHtml}</div>
  </div>`;
}

function modal(title, hint, bodyHtml, onSubmit, submitLabel = 'Save') {
  _modalReturnFocus = document.activeElement;
  const root = $('#modal-root');
  root.innerHTML = `<div class="modal-bg" onclick="if(event.target===this)UI.closeModal()">
    <div class="modal" role="dialog" aria-modal="true">
      <h2>${esc(title)}</h2>
      <div class="mh">${hint}</div>
      <form id="modal-form">${bodyHtml}
        <div class="foot">
          <button type="button" class="btn ghost" onclick="UI.closeModal()">Cancel</button>
          <button type="submit" class="btn primary">${esc(submitLabel)}</button>
        </div>
      </form>
    </div></div>`;
  $('#modal-form').onsubmit = async (e) => {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(e.target).entries());
    try { await onSubmit(data); UI.closeModal(); } catch (err) { toast(err.message, 'err'); }
  };
  setTimeout(() => $('#modal-form input, #modal-form textarea')?.focus(), 60);
}

const field = (name, label, opts = {}) => `<label class="f"><span>${esc(label)}</span>
  ${opts.textarea
    ? `<textarea name="${name}" ${opts.required ? 'required' : ''}
         placeholder="${esc(opts.placeholder || '')}">${esc(opts.value || '')}</textarea>`
    : opts.select
      ? `<select name="${name}">${opts.select.map((o) =>
          `<option value="${esc(o.v)}" ${o.v === opts.value ? 'selected' : ''}>${esc(o.l)}</option>`).join('')}</select>`
      : `<input type="${opts.type || 'text'}" name="${name}" value="${esc(opts.value ?? '')}"
           placeholder="${esc(opts.placeholder || '')}" ${opts.required ? 'required' : ''}
           ${opts.step ? `step="${opts.step}"` : ''}>`}
  ${opts.hint ? `<span class="hint" style="margin-top:5px;display:block">${opts.hint}</span>` : ''}
</label>`;

/* ── controller ───────────────────────────────────────────────────────── */
const UI = {
  go(view) { S.view = view; render(); UI.loadView(); },

  pick(id) {
    S.accountId = id;
    S.studio = null;
    S.analytics = null;
    localStorage.setItem('cadence.account', id);
    UI.loadView();
    render();
  },

  toggle(id) {
    S.expanded.has(id) ? S.expanded.delete(id) : S.expanded.add(id);
    render();
  },

  closeModal() {
    const v = $('#sr-video');
    const a = $('#sr-music');
    try { v?.pause(); } catch {}
    try { a?.pause(); } catch {}
    $('#modal-root').innerHTML = '';
    // Send focus back where it came from, so keyboard users don't land at the
    // top of the document every time they cancel.
    if (_modalReturnFocus && document.contains(_modalReturnFocus)) {
      try { _modalReturnFocus.focus(); } catch { /* element went away */ }
    }
    _modalReturnFocus = null;
  },

  async refresh() { await loadCore(); await UI.loadView(); toast('Refreshed'); },

  async loadView() {
    const id = S.accountId;
    try {
      if ((S.view === 'overview' || S.view === 'brain') && id) {
        S.studio = await API.get(`/api/accounts/${id}/studio`);
      } else if (S.view === 'queue' && id) {
        const [postsRes, studioRes] = await Promise.all([
          API.get(`/api/accounts/${id}/posts?limit=120`),
          S.studio ? Promise.resolve(S.studio) : API.get(`/api/accounts/${id}/studio`),
        ]);
        S.posts = postsRes.posts;
        S.studio = studioRes;
      } else if (S.view === 'library' && id) {
        const [src, atoms] = await Promise.all([
          API.get(`/api/accounts/${id}/sources`),
          API.get(`/api/accounts/${id}/atoms?limit=60`),
        ]);
        S.library = { ...src, ...atoms };
      } else if (S.view === 'funnel' && id) {
        const [links, funnel] = await Promise.all([
          API.get(`/api/accounts/${id}/links`),
          API.get(`/api/accounts/${id}/funnel`),
        ]);
        S.links = links; S.funnel = funnel;
      } else if (S.view === 'analytics' && id) {
        S.analytics = await API.get(`/api/accounts/${id}/analytics`);
      } else if (S.view === 'report' && id) {
        S.report = await API.get(`/api/accounts/${id}/report`);
      } else if (S.view === 'ads' && id) {
        S.ads = await API.get(`/api/accounts/${id}/ads`);
      } else if (S.view === 'settings') {
        const [sys, au] = await Promise.all([
          API.get('/api/system'),
          id ? API.get(`/api/accounts/${id}/audio`) : Promise.resolve(null),
        ]);
        S.system = sys;
        S.audio = au;
      }
    } catch (e) { toast(e.message, 'err'); }
    render();
  },

  /* ads */
  async adsPlan() {
    if (!S.accountId) return;
    await act(() => API.post(`/api/accounts/${S.accountId}/ads/plan`, { render_media: false }), 'Ad funnel planned');
    UI.loadView();
  },
  async adsOptimize() {
    if (!S.accountId) return;
    await act(() => API.post(`/api/accounts/${S.accountId}/ads/optimize`, {}), 'Synced & optimized');
    UI.loadView();
  },
  async adsToggleCampaign(cid, status) {
    if (!S.accountId) return;
    await act(() => API.post(`/api/accounts/${S.accountId}/ads/campaign/${cid}/status`, { status }), `Campaign → ${status}`);
    UI.loadView();
  },
  async adsRenderCreative(crId) {
    if (!S.accountId) return;
    toast('Rendering Reel MP4 + GIF…');
    await act(() => API.post(`/api/accounts/${S.accountId}/ads/creative/${crId}/render`, {}), 'Rendered MP4 + GIF');
    UI.loadView();
  },
  async adsSnippet() {
    if (!S.accountId) return;
    S.snippet = await API.get(`/api/accounts/${S.accountId}/ads/blogger-snippet`);
    render();
  },
  async setAdFlag(key, val) {
    await act(() => API.post('/api/flags', { [key]: val }), 'Flag updated');
    await loadCore();
    UI.loadView();
  },

  /* posts */
  async approve(id, sourceReviewed = false) {
    await act(() => API.post(`/api/posts/${id}/approve`, sourceReviewed ? { source_reviewed: true } : {}), 'Approved');
    UI.loadView();
  },
  async skip(id)    { await act(() => API.post(`/api/posts/${id}/skip`), 'Skipped'); UI.loadView(); },
  async retryUncertain(id) {
    const confirmed = window.confirm(
      'First check Instagram for this Reel. Retry only if you confirmed it is not already published. Continue?'
    );
    if (!confirmed) return;
    const r = await act(
      () => API.post(`/api/posts/${id}/retry-uncertain`, { confirmed_not_published: true })
    );
    toast(r.ok ? 'Published' : `Not published: ${r.error || r.status}`, r.ok ? 'ok' : 'err');
    await UI.loadView();
  },
  async publishNow(id) {
    toast('Publishing…');
    const r = await act(() => API.post(`/api/posts/${id}/publish`));
    toast(r.ok ? 'Published' : `Did not publish: ${r.error || r.status}`, r.ok ? 'ok' : 'err');
    UI.loadView();
  },
  async rerender(id) {
    toast('Starting studio render in background…');
    const r = await act(() => API.post(`/api/posts/${id}/render?background=1`));
    toast(r.async ? 'Rendering in studio — view updates automatically'
      : (r.ok ? 'Rendered' : `Render failed: ${r.error}`), r.ok ? 'ok' : 'err');
    await loadCore();
    UI.loadView();
  },

  toggleRawLog() { S.rawLog = !S.rawLog; render(); },

  async optimizeTimes() {
    if (!S.accountId) return;
    toast('Aligning scheduled posts onto peak attention windows…');
    const r = await act(() => API.post(`/api/accounts/${S.accountId}/brain/optimize-times`, {}));
    toast(`Brain aligned ${r.rebalanced || 0} slot(s) onto optimal times`);
    await loadCore();
    await UI.loadView();
  },

  async clearShield(kind = '') {
    if (!S.accountId) return;
    await act(() => API.post(`/api/accounts/${S.accountId}/shield/clear`, { kind }), 'Anti-spam cooldown cleared');
    await loadCore();
    await UI.loadView();
  },

  inspectPost(id, slideIdx = 0) {
    const p = findPost(id);
    if (!p) return;
    const [cls, label] = STATUS[p.status] || ['idle', p.status];
    const media = p.media || [];
    const slides = p.slides || [];
    const vids = media.filter(isVideoUrl);
    const imgs = media.filter((m) => !isVideoUrl(m));
    const totalSlides = Math.max(imgs.length, slides.length);
    const idx = totalSlides ? ((slideIdx % totalSlides) + totalSlides) % totalSlides : 0;
    S.carouselSlide = idx;

    let stageHtml = '';
    const isFourFive = (p.format === 'carousel' || p.format === 'image');
    if (vids.length) {
      stageHtml = `<div class="phone-frame">
        <video id="sr-video" src="${esc(vids[0])}" controls autoplay playsinline loop preload="auto"></video>
      </div>`;
    } else if (imgs.length) {
      stageHtml = `<div class="phone-frame ratio-4x5">
        <img src="${esc(imgs[Math.min(idx, imgs.length - 1)])}" alt="">
      </div>`;
    } else {
      const cur = slides[idx] || {};
      const heading = cur.headline || cur.heading || p.title || '';
      const body = cur.voiceover || cur.spoken || cur.body || cur.text || '';
      stageHtml = `<div class="phone-frame ${isFourFive ? 'ratio-4x5' : ''}">
        <div class="phone-ph">
          <div style="display:flex;justify-content:space-between;align-items:center">
            <span class="tag violet">${esc(p.format)} storyboard</span>
            ${totalSlides ? `<span class="hint mono">${idx + 1}/${totalSlides}</span>` : ''}
          </div>
          <div>
            <div style="font-size:17px;font-weight:650;line-height:1.28;color:var(--text)">${esc(heading)}</div>
            ${body ? `<div style="font-size:13px;color:var(--muted);margin-top:10px;line-height:1.5">${esc(body)}</div>` : ''}
          </div>
          <div class="hint">Pending render — voiceover, captions, and visual cuts generate automatically 4h before publish.</div>
        </div>
      </div>`;
    }

    const pager = totalSlides > 1 ? `<div class="slide-nav">
      <button type="button" class="btn ghost sm" onclick="UI.inspectPost(${p.id}, ${idx - 1})">&larr; Prev</button>
      <span class="hint mono">Slide ${idx + 1} / ${totalSlides}</span>
      <button type="button" class="btn ghost sm" onclick="UI.inspectPost(${p.id}, ${idx + 1})">Next &rarr;</button>
    </div>` : '';

    // Resolve attention window rationale even if opened from Queue
    let slotPct = p.slot_pct || 0;
    let slotWin = p.slot_window || '';
    if (!slotPct && p.scheduled_at && S.studio?.brain?.hours) {
      const d = new Date(p.scheduled_at * 1000);
      const hr = S.studio.brain.hours.find((x) => x.hour === d.getHours());
      if (hr) { slotPct = hr.pct; slotWin = hr.window; }
    }

    const audio = p.audio || {};
    const audioLine = audio.source && audio.source !== 'silent'
      ? `${audio.title || audio.preview_title || audio.audio_id}${audio.artist ? ' — ' + audio.artist : ''} (${audio.mix_mode || 'voice_bed'})`
      : 'Voiceover / Clean studio bed';

    const beatsHtml = slides.length
      ? `<div class="beat-list">${slides.map((s, i) => `<div class="beat">
          <div class="bh">0${i + 1} · ${i === 0 ? 'Hook' : i === slides.length - 1 ? 'CTA' : `Scene ${i + 1}`}</div>
          ${(s.voiceover || s.spoken) ? `<div class="bt">"${esc(s.voiceover || s.spoken)}"</div>` : ''}
          ${(s.body || s.text || s.visual) ? `<div class="bv">${esc(s.body || s.text || s.visual)}</div>` : ''}
        </div>`).join('')}</div>`
      : '<div class="hint">Single-frame caption post.</div>';

    let actionBtns = `<button type="button" class="btn ghost sm" onclick="UI.closeModal();UI.editPost(${p.id})">Edit</button>`;
    const publishUncertain = String(p.error || '').startsWith('PUBLISH_UNCERTAIN:');
    if (p.status === 'failed' && publishUncertain) {
      actionBtns = `<button type="button" class="btn primary sm" onclick="UI.closeModal();UI.retryUncertain(${p.id})">Retry only if absent on Instagram</button>`;
    } else if (p.status === 'planned' || p.status === 'failed') {
      actionBtns = `<button type="button" class="btn primary sm" onclick="UI.closeModal();UI.rerender(${p.id})">Render MP4 now</button>` + actionBtns;
    } else if (p.status === 'awaiting_approval') {
      const approveLabel = p.review_note ? 'I checked the source — approve' : 'Approve';
      actionBtns = `<button type="button" class="btn primary sm" onclick="UI.closeModal();UI.approve(${p.id}, ${!!p.review_note})">${approveLabel}</button>` + actionBtns;
    } else if (p.status === 'ready' || p.status === 'approved') {
      actionBtns = `<button type="button" class="btn primary sm" onclick="UI.closeModal();UI.publishNow(${p.id})">Publish now</button>
        <button type="button" class="btn ghost sm" onclick="UI.closeModal();UI.rerender(${p.id})">Re-render</button>` + actionBtns;
    }

    rawModal(`<div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px;margin-bottom:16px">
        <div>
          <h2>${esc(p.title)}</h2>
          <div class="hint" style="display:flex;gap:7px;flex-wrap:wrap;margin-top:6px">
            <span class="tag ${cls}">${esc(label)}</span>
            <span class="fmt">${esc(p.format)}</span>
            <span class="tag idle">${esc(String(p.topic || '').replace(/_/g, ' '))}</span>
            ${p.hook_style ? `<span class="tag idle">${esc(strategyName(p.hook_style))} test</span>` : ''}
            ${p.cta_keyword ? `<span class="tag violet">DM: ${esc(p.cta_keyword)}</span>` : ''}
          </div>
        </div>
        <button type="button" class="btn ghost sm" onclick="UI.closeModal()">Close</button>
      </div>
      <div class="screen-room">
        <div>
          ${p.review_note ? `<div class="review-note"><b>${publishUncertain ? 'Check Instagram before retrying' : 'Source check needed before approval'}</b><br>${esc(p.review_note)}
            ${publishUncertain ? '' : (p.source_url ? `<br>Source: <a href="${esc(safeUrl(p.source_url))}" target="_blank" rel="noopener">${esc(p.source_title || 'Open article')}</a>` : '<br>Source link unavailable; check the account library.')}
            ${publishUncertain ? '' : '<br>Check the source material and edit any unsupported wording before approving.'}</div>` : ''}
          ${stageHtml}
          ${pager}
          <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:12px;justify-content:center">${actionBtns}</div>
        </div>
        <div>
          <div class="beat" style="margin-bottom:12px">
            <div class="bh">Schedule Slot</div>
            <div class="bt">
              <b>${p.local_time ? esc(`${p.local_day} · ${p.local_time}`) : esc(when(p.scheduled_at))}</b>
              ${slotPct ? ` · <span style="color:var(--sage)">${slotPct}% window</span>` : ''}
            </div>
          </div>
          <div class="beat" style="margin-bottom:12px">
            <div class="bh">Audio</div>
            <div class="bt">&#9834; ${esc(audioLine)}</div>
            ${vids.length && !audio.baked_music
              ? `<div style="display:flex;gap:6px;margin-top:8px">
                   <button type="button" class="btn ghost sm" onclick="UI.setPreviewVol(0)">Mute IG (0%)</button>
                   <button type="button" class="btn ghost sm" onclick="UI.setPreviewVol(0.08)">Whisper Bed (8%)</button>
                   <button type="button" class="btn ghost sm" onclick="UI.setPreviewVol(0.22)">Groove (22%)</button>
                 </div>
                 <audio id="sr-music" controls preload="auto" src="/api/posts/${p.id}/music-preview" style="width:100%;height:32px;margin-top:8px"></audio>`
              : (audio.preview_url ? `<audio controls preload="none" src="${esc(safeUrl(audio.preview_url))}" style="width:100%;height:32px;margin-top:8px"></audio>` : '')}
          </div>
          <div style="font-size:11.5px;font-weight:700;text-transform:uppercase;letter-spacing:.07em;color:var(--faint);margin-top:14px">Voiceover &amp; Storyboard</div>
          ${beatsHtml}
          <div style="font-size:11.5px;font-weight:700;text-transform:uppercase;letter-spacing:.07em;color:var(--faint);margin-top:14px">Instagram Caption</div>
          <pre style="white-space:pre-wrap;font-family:inherit;font-size:12.5px;color:var(--muted);background:var(--bg);border:1px solid var(--line);border-radius:var(--r-sm);padding:10px 12px;margin-top:6px;max-height:170px;overflow-y:auto;line-height:1.5">${esc(p.caption || '')}</pre>
        </div>
      </div>`, true);
    if (vids.length && !audio.baked_music) UI.syncScreeningAudio(audio);
  },

  syncScreeningAudio(audioCfg) {
    const v = $('#sr-video');
    const m = $('#sr-music');
    if (!v || !m) return;
    const rawVol = Number(audioCfg?.audio_volume ?? 6);
    const targetVol = rawVol <= 12
      ? Math.max(0.05, Math.min(0.14, (rawVol / 100) + 0.02))
      : Math.max(0.08, Math.min(0.65, (rawVol / 100) + 0.04));
    m.volume = targetVol;
    m.loop = true;
    let lastT = 0;
    const startSync = () => {
      if (m.dataset.userMuted === '1') return;
      m.muted = v.muted;
      if (Math.abs((m.currentTime || 0) - (v.currentTime || 0)) > 0.35 && m.duration) {
        try { m.currentTime = v.currentTime % m.duration; } catch {}
      }
      m.play().catch(() => {});
    };
    v.addEventListener('play', startSync);
    v.addEventListener('playing', startSync);
    v.addEventListener('pause', () => { try { m.pause(); } catch {} });
    v.addEventListener('ended', () => { try { m.pause(); m.currentTime = 0; } catch {} });
    v.addEventListener('volumechange', () => { m.muted = v.muted; });
    v.addEventListener('seeked', () => {
      if (m.duration) try { m.currentTime = v.currentTime % m.duration; } catch {}
    });
    v.addEventListener('timeupdate', () => {
      if (v.currentTime + 0.4 < lastT && m.duration) {
        try { m.currentTime = v.currentTime % m.duration; } catch {}
      }
      lastT = v.currentTime;
    });
    if (!v.paused) startSync();
  },

  setPreviewVol(vol) {
    const m = $('#sr-music');
    if (!m) return;
    if (vol <= 0) {
      m.dataset.userMuted = '1';
      m.volume = 0;
      m.pause();
      toast('IG music muted for speech focus');
    } else {
      m.dataset.userMuted = '0';
      m.volume = vol;
      if (!$('#sr-video')?.paused) m.play().catch(() => {});
      toast(`Preview bed set to ${Math.round(vol * 100)}%`);
    }
  },

  editPost(id) {
    const p = findPost(id);
    if (!p) return;
    modal('Edit post',
      'Changing the caption takes effect immediately. Changing slide text sends the post back for a re-render.',
      field('caption', 'Caption', { textarea: true, value: p.caption }) +
      field('scheduled_at', 'Scheduled (local time)', {
        type: 'text',
        value: new Date(p.scheduled_at * 1000).toISOString().slice(0, 16).replace('T', ' '),
        hint: 'Format: YYYY-MM-DD HH:MM',
      }),
      async (d) => {
        const body = { caption: d.caption };
        const ts = Date.parse(d.scheduled_at.replace(' ', 'T'));
        if (!Number.isNaN(ts)) body.scheduled_at = Math.floor(ts / 1000);
        await API.patch(`/api/posts/${id}`, body);
        toast('Saved'); UI.loadView();
      });
  },

  async plan() {
    toast('Planning…');
    const r = await act(() => API.post(`/api/accounts/${S.accountId}/plan`, { days: 3 }));
    toast(r.planned ? `Queued ${r.planned} post${r.planned > 1 ? 's' : ''}`
                    : 'Nothing to add — the queue is already full or the library is empty.');
    await loadCore(); UI.loadView();
  },

  async planReels(count = 15) {
    return UI.planBatch('reel', count);
  },

  async copyLandingHtml() {
    const res = await act(() => API.get(`/api/accounts/${S.accountId}/landing-html`));
    if (!res?.html) return;
    await navigator.clipboard.writeText(res.html);
    toast('Copied standalone Google Sites / Blogger landing page HTML', 'ok');
  },

  async downloadLandingHtml() {
    const res = await act(() => API.get(`/api/accounts/${S.accountId}/landing-html`));
    if (!res?.html) return;
    const blob = new Blob([res.html], { type: 'text/html' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = `${(account()?.handle || 'cadence')}-books-landing.html`;
    a.click();
    URL.revokeObjectURL(a.href);
    toast('Downloaded landing page HTML', 'ok');
  },

  async syncFunnel() {
    await act(() => API.post(`/api/accounts/${S.accountId}/funnel/sync`, {}));
    await UI.loadView();
    toast('Synced book DM replies & storefront links', 'ok');
  },

  async planBatch(mode = 'reel', count = 15) {
    if (mode === 'reel' && count === 15 && Number(account()?.posts_per_day || 0) < 15) {
      toast('Setting this account to a 15-per-day target…');
      await act(() => API.patch(`/api/accounts/${S.accountId}`, { posts_per_day: 15 }));
      await loadCore();
    }
    toast(mode === 'carousel' ? 'Testing different carousel approaches…' : `Preparing ${count} unique Reels…`);
    const r = await act(() => API.post(`/api/accounts/${S.accountId}/plan`, {
      count, days: 1, mode,
    }));
    const created = Number(r.created) || 0;
    const renderNote = r.render_deferred
      ? ' Rendering is queued for the next automatic worker pass.'
      : '';
    if (mode === 'carousel') {
      const approaches = (r.strategies || []).map(strategyName).join(', ');
      toast(r.queue_full
        ? `Queue full (${fmt(r.queued)} queued). New posts can be added after scheduled posts publish.`
        : created
        ? `Created ${created} carousel test${created === 1 ? '' : 's'}${approaches ? `: ${approaches}` : ''}.${r.limited_by_queue ? ' Limited to the three-day queue.' : ''}${renderNote}`
        : 'No new carousel tests: add fresh source material first.', created ? 'ok' : 'warn');
    } else {
      const auto = !S.overview?.dry_run && !S.overview?.paused
        && (!!S.overview?.autopilot || !!account()?.autopilot);
      toast(r.queue_full
        ? `Queue full (${fmt(r.queued)} queued). New posts can be added after scheduled posts publish.`
        : r.limited_by_queue
          ? `Added ${created} Reel${created === 1 ? '' : 's'} to keep a three-day queue (${fmt(r.queued)} total).${renderNote}`
          : created === count
        ? `${created} Reels added. Rendering starts automatically; ${auto ? 'publishing follows the spaced schedule.' : 'turn on live autopilot for automatic publishing.'}${renderNote}`
        : `${created} of ${count} Reels are ready to queue. Add fresh source material for more.`,
        created ? 'ok' : 'warn');
    }
    await loadCore(); UI.loadView();
  },

  toggleQueueGroup(name) {
    if (S.queueExpanded.has(name)) S.queueExpanded.delete(name);
    else S.queueExpanded.add(name);
    render();
  },

  async atomise() {
    toast('Working through the backlog…');
    const r = await act(() => API.post(`/api/accounts/${S.accountId}/atomise`));
    toast(`Created ${r.atoms} new pieces`);
    UI.loadView();
  },

  async togglePause() {
    const on = !!(S.overview && S.overview.paused);
    if (on) {
      await act(() => API.post('/api/flags', { paused: false }), 'Resumed');
    } else {
      if (!confirm('Pause publishing, replies and ad changes? Planning and rendering can continue.')) return;
      await act(() => API.post('/api/flags', { paused: true }),
        'Sending paused — planning can continue');
    }
    await loadCore();
    render();
  },

  async setLive(pause) {
    const goingLive = !pause;
    const msg = goingLive
      ? 'Start automatic publishing for all active accounts? Posts and approved replies can reach Instagram. Posts flagged for a source review will stay held.'
      : 'Pause publishing? Cadence keeps planning and rendering, but nothing will be sent.';
    if (!confirm(msg)) return;
    await act(() => API.post('/api/flags', goingLive
      ? { dry_run: false, autopilot: true }
      : { dry_run: true }),
    goingLive ? 'Automatic publishing started' : 'Preview mode — nothing will be sent');
    await loadCore();
    render();
  },

  async enableAutopilot() {
    if (!confirm('Enable automatic publishing for all active accounts? Safe posts already in the queue will publish on schedule; posts flagged for source review will stay held.')) return;
    await act(() => API.post('/api/flags', { autopilot: true }), 'Autopilot enabled');
    await loadCore();
    render();
  },

  async refreshAudio() {
    toast('Asking Instagram for trending audio…');
    const r = await act(() => API.post(`/api/accounts/${S.accountId}/audio/refresh`));
    toast(`Cached ${r.cached} track(s)`);
    UI.loadView();
  },

  quickAudioSearch(q) {
    const inp = $('#ig-sound-q');
    if (inp) inp.value = q;
    return UI.searchAudio();
  },

  async searchAudio() {
    const q = ($('#ig-sound-q')?.value || '').trim();
    const audio_type = $('#ig-sound-type')?.value || '';
    const box = $('#ig-sound-results');
    if (box) box.innerHTML = '<div class="hint">Searching Viral Sound Zone…</div>';
    try {
      const qs = new URLSearchParams({ q, audio_type, limit: '12' });
      const res = await API.get(`/api/accounts/${S.accountId}/audio/search?${qs.toString()}`);
      const tracks = res.tracks || [];
      if (!box) return;
      if (!tracks.length) {
        box.innerHTML = '<div class="hint">No matching sounds found.</div>';
        return;
      }
      box.innerHTML = `<div class="card pad-0" style="background:var(--bg)"><table>
        <tbody>${tracks.map((t) => `<tr>
          <td><b>${esc(t.title || t.audio_id)}</b>
            ${t.artist ? `<span class="hint"> ${esc(t.artist)}</span>` : ''}</td>
          <td><span class="tag ${t.audio_type === 'original_sound' ? 'violet' : 'idle'}">${t.audio_type === 'original_sound' ? 'original' : 'music'}</span></td>
          <td class="num mono">${t.duration_ms ? Math.round(t.duration_ms / 1000) + 's' : '—'}</td>
          <td class="num"><button class="btn ghost sm" onclick="UI.pinAudio('${esc(t.audio_id)}')">Pin to next Reel</button></td>
        </tr>`).join('')}</tbody>
      </table></div>`;
    } catch (e) {
      if (box) box.innerHTML = `<div class="hint">Search failed: ${esc(e.message)}</div>`;
    }
  },

  async pinAudio(audioId) {
    const target = (S.posts || []).find((p) =>
      p.format === 'reel' && ['planned', 'ready', 'awaiting_approval', 'approved'].includes(p.status)
    );
    if (!target) {
      toast('Queue a Reel first before pinning a sound.', 'err');
      return;
    }
    await act(() => API.post(`/api/posts/${target.id}/audio`, { audio_id: audioId, mix_mode: 'voice_bed' }),
      `Pinned sound to Reel #${target.id}`);
    await loadCore(); UI.loadView();
  },

  async runJob(id) {
    toast(`Running ${id}…`);
    const r = await act(() => API.post(`/api/jobs/${id}/run`));
    toast(r.ok ? `${id}: ${JSON.stringify(r.result)}` : `${id} failed: ${r.error}`,
          r.ok ? 'ok' : 'err');
    await loadCore(); UI.loadView();
  },

  async syncMongo() {
    toast('Mirroring SQLite snapshot to MongoDB…');
    const r = await act(() => API.post('/api/system/mongo-sync'));
    toast(r.ok ? `MongoDB synced (${r.size_kb || 0} KB)` : `MongoDB sync: ${r.error || 'failed'}`,
          r.ok ? 'ok' : 'err');
    await loadCore(); UI.loadView();
  },

  /* accounts */
  newAccount() {
    modal('Add an Instagram account',
      'Start with the handle and the blog you want it to promote. You can connect credentials next.',
      field('handle', 'Instagram handle', { required: true, placeholder: 'balancebodyblueprint' }) +
      field('display_name', 'Brand name', { placeholder: 'Balance Body Blueprint' }) +
      field('blog_url', 'Blog or RSS feed', {
        placeholder: 'https://balancebodyblueprint.blogspot.com/',
        hint: 'A plain blog URL works — Cadence finds the feed itself.' }) +
      field('timezone', 'Timezone', { value: Intl.DateTimeFormat().resolvedOptions().timeZone }) +
      field('posts_per_day', 'Publishing pace (1–15 per day)', { type: 'number', step: '1', value: '15', hint: 'Cadence spaces posts through active hours. It does not publish the batch at once.' }) +
      field('adapter', 'Connection', {
        select: [{ v: 'graph', l: 'Official Graph API (recommended)' },
                 { v: 'private', l: 'Private API — violates Instagram ToS' }],
        value: 'graph' }),
      async (d) => {
        const r = await API.post('/api/accounts', d);
        toast(`Added @${r.handle}`);
        await loadCore();
        UI.pick(r.id);
      }, 'Add account');
  },

  connect() {
    const a = account();
    if (!a) return;
    const graph = a.adapter === 'graph';
    modal(`Connect @${a.handle}`,
      graph
        ? 'Paste one token from Graph API Explorer. Cadence upgrades it to a 60-day token, finds the Page and the Instagram account itself, and checks the permissions it depends on before storing anything. Leave the two fields below blank unless you want to override what it finds.'
        : '<b style="color:var(--danger)">This uses Instagram\'s internal API and breaches the Terms of Use.</b> The account can be restricted or permanently disabled. Everything that earns money here works on the official API instead.',
      graph
        ? field('access_token', 'Access token', { type: 'password', required: true,
            hint: 'Short-lived is fine — it gets exchanged for a long-lived one.' }) +
          field('ig_user_id', 'Instagram Business account ID',
            { hint: 'Optional. Discovered automatically.' }) +
          field('fb_page_id', 'Facebook Page ID', { hint: 'Optional. Discovered automatically.' })
        : field('password', 'Instagram password', { type: 'password', required: true }),
      async (d) => {
        toast('Verifying with Instagram…');
        // With no ids supplied, let the server discover them. Supplying one is
        // an explicit override, so take the manual path and change nothing else.
        const manual = !graph || d.ig_user_id;
        const r = manual
          ? await API.post(`/api/accounts/${a.id}/connect`, { adapter: a.adapter, ...d })
          : await API.post(`/api/accounts/${a.id}/connect-token`,
                           { access_token: d.access_token });
        toast(`Connected${r.username ? ' @' + r.username : ''} — ${fmt(r.followers)} followers`);
        if (r.audio_note) toast(r.audio_note, r.audio_ok ? 'ok' : 'warn');
        await loadCore(); UI.loadView();
      }, 'Connect');
  },

  async saveAccount() {
    const body = {
      display_name: $('#s-name').value,
      timezone: $('#s-tz').value,
      posts_per_day: parseFloat($('#s-ppd').value),
      status: $('#s-status').value,
    };
    const pal = $('#s-palette'), lay = $('#s-layout');
    if (pal && lay) body.brand = { palette: pal.value, layout: lay.value };
    const audioToggle = $('#s-audio');
    if (audioToggle) body.use_trending_audio = audioToggle.checked ? 1 : 0;
    const trial = $('#s-trial');
    if (trial) body.trial_rate = Math.max(0, Math.min(100, parseFloat(trial.value) || 0)) / 100;
    await act(() => API.patch(`/api/accounts/${S.accountId}`, body), 'Saved');
    await loadCore(); render();
  },

  async delAccount() {
    const a = account();
    if (!confirm(`Delete @${a.handle} and everything belonging to it? This cannot be undone.`)) return;
    await act(() => API.del(`/api/accounts/${a.id}`), 'Deleted');
    S.accountId = null;
    await loadCore(); UI.go('overview');
  },

  /* sources, links, rules */
  addSource() {
    modal('Add a content source',
      'Any RSS or Atom feed. Backfilling walks the archive so the library starts full instead of empty.',
      field('url', 'Blog or feed URL', { required: true,
        placeholder: 'https://balancebodyblueprint.blogspot.com/' }) +
      field('label', 'Label', { placeholder: 'blog' }) +
      `<label class="switch" style="margin-bottom:8px">
        <input type="checkbox" name="backfill" checked><span class="track"></span>
        <span>Backfill the archive now (up to 150 posts)</span></label>`,
      async (d) => {
        toast('Reading the feed…');
        const r = await API.post(`/api/accounts/${S.accountId}/sources`,
          { ...d, backfill: !!d.backfill });
        toast(`Ingested ${r.added + (r.backfilled || 0)} articles → ${r.atoms} content pieces`);
        await loadCore(); UI.loadView();
      }, 'Add source');
  },

  addLink() {
    modal('New trackable link',
      'Clicks through this link are attributed to whichever post produced them.',
      field('target_url', 'Destination URL', { required: true, type: 'url',
        placeholder: 'https://selar.com/...' }) +
      field('label', 'Label', { placeholder: 'The Clear Skin Reset' }) +
      field('product', 'Product name', {
        hint: 'Must match what your storefront sends on a sale, so revenue attaches correctly.' }) +
      field('price', 'Price', { type: 'number', step: '0.01', value: '0' }) +
      `<label class="switch"><input type="checkbox" name="in_bio" checked>
        <span class="track"></span><span>Show on the link-in-bio page</span></label>`,
      async (d) => {
        await API.post(`/api/accounts/${S.accountId}/links`,
          { ...d, price: parseFloat(d.price || 0), in_bio: !!d.in_bio });
        toast('Link created'); UI.loadView();
      }, 'Create link');
  },

  async delLink(id) {
    if (!confirm('Delete this link? Anyone who has it will get a 404.')) return;
    await act(() => API.del(`/api/links/${id}`), 'Deleted'); UI.loadView();
  },

  addRule() {
    modal('New comment-to-DM trigger',
      'When someone comments this word on any of your posts, Cadence DMs them the message below and replies publicly under their comment.',
      field('keyword', 'Trigger word', { required: true, placeholder: 'RESET',
        hint: 'One word, matched whole — "resetting" will not trigger "RESET".' }) +
      field('reply_text', 'The DM', { textarea: true, required: true,
        placeholder: "Hey! Here's the guide I promised: https://…" }) +
      field('cap_per_day', 'Daily cap', { type: 'number', value: '150' }),
      async (d) => {
        await API.post(`/api/accounts/${S.accountId}/dm-rules`,
          { ...d, cap_per_day: parseInt(d.cap_per_day || 150, 10) });
        toast('Trigger created'); UI.loadView();
      }, 'Create trigger');
  },

  async delRule(id) {
    await act(() => API.del(`/api/dm-rules/${id}`), 'Deleted'); UI.loadView();
  },

  async handled(id) {
    await act(() => API.post(`/api/comments/${id}/handled`)); UI.loadView();
  },
};

window.UI = UI;
window.copy = copy;

/* ── boot ─────────────────────────────────────────────────────────────── */
/* Is the user mid-interaction? The background poll re-renders by replacing
 * innerHTML, which destroys focus, selection and any unsaved input. Before
 * this guard, typing a timezone into Settings lost your keystrokes every 30
 * seconds. */
function isUserBusy() {
  if ($('#modal-root').firstElementChild) return true;      // a dialog is open
  const el = document.activeElement;
  if (el && (el.isContentEditable
      || ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName))) return true;
  const sel = window.getSelection && window.getSelection();
  if (sel && !sel.isCollapsed && String(sel).trim().length > 0) return true;
  return false;
}

function render() {
  renderRail();
  renderHeader();
  const view = $('#view');
  const top = view.scrollTop;
  view.innerHTML = (V[S.view] || V.overview)();
  view.scrollTop = top;
}

async function loadCore() {
  try {
    const [o, ev] = await Promise.all([API.get('/api/overview'), API.get('/api/events?limit=60')]);
    S.overview = o;
    S.events = ev.events;
    if (!S.accountId || !o.accounts.some((a) => a.id === S.accountId)) {
      const saved = parseInt(localStorage.getItem('cadence.account') || '0', 10);
      S.accountId = o.accounts.some((a) => a.id === saved) ? saved : (o.accounts[0]?.id ?? null);
    }
  } catch (e) {
    toast(e.message, 'err');
  }
}

(async function boot() {
  await loadCore();
  render();
  await UI.loadView();
  // Poll quietly. Only the cheap endpoints, only when the tab is visible, and
  // never while the user is in the middle of something.
  setInterval(async () => {
    if (document.hidden) return;
    if (isUserBusy()) return;
    await loadCore();

    // Settings is a form, not a live view. Re-rendering it would discard
    // unsaved edits, so only the sidebar chrome refreshes here.
    if (S.view === 'settings') { renderRail(); return; }

    if (S.view === 'overview' || S.view === 'brain' || S.view === 'queue' || S.view === 'analytics') await UI.loadView();
    else render();
  }, 30000);
})();
