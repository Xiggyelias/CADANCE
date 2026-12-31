/* Cadence dashboard — vanilla JS, no build step, no framework.
 *
 * That is a deliberate choice, not a shortcut: the deployment target is a 1 GB
 * VPS, and shipping a React build would mean node on the box or a build
 * artifact in the repo. This file parses in milliseconds, and the whole UI is
 * re-rendered from state on each change — at this data volume a virtual DOM
 * would be solving a problem we do not have.
 *
 * Two rules this file holds to, because the system publishes on its own and
 * the person reading it needs to be able to stop it:
 *
 *  1. The status strip is rendered on EVERY view. "Is it running, and is it
 *     sending?" must never be a question you navigate to find the answer to.
 *  2. Anything outward-facing or hard to undo goes through confirmAct(), which
 *     states what will actually happen in full sentences before it fires.
 *     Never window.confirm — it cannot say enough, and on a phone it is a
 *     grey box with no context at all.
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
  rerender: null,
  paceDraft: null,
  system: null,
  blog: null,
};

const VIEWS = [
  { id: 'overview',  label: 'Today', icon: 'today',
    sub: 'What went out today, what is waiting on you, and what publishes next.' },
  { id: 'queue',     label: 'Posts', icon: 'posts',
    sub: 'Everything planned, held for review, published or skipped.' },
  { id: 'control',   label: 'Controls', icon: 'control',
    sub: 'Every switch that changes what Cadence does — and what each one will do.' },
  { id: 'analytics', label: 'Results', icon: 'insights',
    sub: 'Measured performance of what has already gone out.' },
  { id: 'brain',     label: 'Timing', icon: 'insights',
    sub: 'Posting windows, pacing limits and which creative approaches are working.' },
  { id: 'library',   label: 'Sources', icon: 'posts',
    sub: 'Connected blogs and the source points extracted from them.' },
  { id: 'funnel',    label: 'Inbox', icon: 'messages',
    sub: 'Keyword auto-replies, tracked links and comments held for you.' },
  { id: 'report',    label: 'Report', icon: 'insights',
    sub: 'A shareable summary of the account.' },
  { id: 'ads',       label: 'Ads', icon: 'insights',
    sub: 'Paid campaigns and spend limits.' },
  { id: 'settings',  label: 'Settings', icon: 'settings',
    sub: 'Connection, brand look, storage and scheduled jobs.' },
];

/* Six destinations, because six is what fits across a phone within thumb
   reach. Everything else is a page inside one of them. */
const NAV_GROUPS = [
  { id: 'today',    label: 'Today',    icon: 'today',    home: 'overview', views: ['overview'] },
  { id: 'posts',    label: 'Posts',    icon: 'posts',    home: 'queue',    views: ['queue', 'library'] },
  { id: 'control',  label: 'Controls', icon: 'control',  home: 'control',  views: ['control'] },
  { id: 'insights', label: 'Results',  icon: 'insights', home: 'analytics',
    views: ['analytics', 'brain', 'report', 'ads'] },
  { id: 'messages', label: 'Inbox',    icon: 'messages', home: 'funnel',   views: ['funnel'] },
  { id: 'settings', label: 'Settings', icon: 'settings', home: 'settings', views: ['settings'] },
];

/* Stroked 24px glyphs, inline. A webfont for six icons would be a network
   request and a flash of nothing; emoji render differently on every platform
   and cannot take the accent colour. */
const ICON = {
  today: '<path d="M3 10h18M5 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2zM8 3v4M16 3v4"/>',
  posts: '<path d="M4 6h16M4 12h16M4 18h10"/>',
  control: '<path d="M3 8h11M18.5 8H21M3 16h4.5M12 16h9"/><circle cx="16" cy="8" r="2.4"/><circle cx="9.7" cy="16" r="2.4"/>',
  insights: '<path d="M4 19V10M10 19V5M16 19v-6M21.5 19h-19"/>',
  messages: '<path d="M4 5h16a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1z"/><path d="m3.6 6.4 8.4 5.9 8.4-5.9"/>',
  settings: '<circle cx="12" cy="12" r="3.1"/><path d="M12 2.6v3.1M12 18.3v3.1M2.6 12h3.1M18.3 12h3.1M5.3 5.3l2.2 2.2M16.5 16.5l2.2 2.2M18.7 5.3l-2.2 2.2M7.5 16.5l-2.2 2.2"/>',
};
const icon = (key) => `<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor"
  stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICON[key] || ''}</svg>`;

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

/* What is the system actually doing, right now?
 *
 * Four states, and they are not the same question. `paused` is the master
 * stop. `dry_run` is rehearsal — the whole pipeline runs against a mock, so
 * nothing reaches Instagram. `blocked` is live-but-broken, which used to look
 * identical to live-and-fine. `autopilot` decides whether a finished post
 * waits for you or goes on its own.
 *
 * This resolves to one word for the badge and one sentence for the strip,
 * because a row of coloured pills saying "Live · Autopilot enabled · blocked"
 * is three facts and no answer. */
function systemState(o) {
  const blockers = (o?.config_gaps || []).slice();
  const warnings = [];
  for (const a of o?.accounts || []) {
    if (a.token_days_left !== null && a.token_days_left !== undefined && a.token_days_left <= 7) {
      blockers.push(`@${a.handle} access token expires in ${a.token_days_left} day`
        + `${a.token_days_left === 1 ? '' : 's'}. Reconnect it in Settings.`);
    }
    /* A blocked Facebook cross-post does NOT stop Instagram publishing, so treat
       it as a visible warning instead of marking the whole system blocked. */
    const fbBlocked = Number(a.facebook_crosspost_counts?.blocked || 0);
    if (fbBlocked) {
      const why = String(a.facebook_block_reason || '').trim();
      warnings.push(`@${a.handle}: ${fbBlocked} Facebook cross-post`
        + `${fbBlocked === 1 ? '' : 's'} blocked. `
        + `${why || 'The Page connection needs attention — reconnect it in Settings.'} `
        + `Instagram publishing continues normally; reconnect to re-queue them.`);
    }
  }
  const stopped = !o?.scheduler?.running;
  const auto = !!o?.autopilot;

  if (o?.paused) {
    return { key: 'paused', tone: 'is-alarm', mark: 'stop', badge: 'Stopped',
      say: o.pause_reason
        ? `Nothing is being sent. Reason given: ${o.pause_reason}`
        : 'Nothing is being sent. Planning and rendering carry on, so the queue keeps filling.',
      blockers, warnings };
  }
  if (stopped) {
    return { key: 'scheduler-off', tone: 'is-alarm', mark: 'stop', badge: 'Not running',
      say: 'The background scheduler is stopped, so nothing is rendering or publishing. Restart the Cadence service.',
      blockers, warnings };
  }
  if (o?.dry_run) {
    return { key: 'preview', tone: '', mark: 'prep', badge: 'Rehearsing',
      say: 'Posts are being written and rendered, but nothing reaches Instagram. Switch to Live when you are happy with what is in the queue.',
      blockers, warnings };
  }
  if (blockers.length) {
    return { key: 'blocked', tone: 'is-alarm', mark: 'stop', badge: 'Live · blocked',
      say: `Live, but ${blockers.length} thing${blockers.length === 1 ? '' : 's'} would stop a publish from working. Fix ${blockers.length === 1 ? 'it' : 'them'} below.`,
      blockers, warnings };
  }
  if (warnings.length) {
    return { key: auto ? 'auto-warn' : 'manual-warn', tone: 'is-idle', mark: 'prep', badge: 'Live · FB warning',
      say: `Instagram is publishing normally, but ${warnings.length} Facebook warning${warnings.length === 1 ? '' : 's'} need attention below.`,
      blockers, warnings };
  }
  if (auto) {
    return { key: 'auto', tone: '', mark: 'live', badge: 'Live · on its own',
      say: 'Publishing on schedule without asking. Posts that trip a source check still wait for you.',
      blockers, warnings };
  }
  return { key: 'manual', tone: 'is-idle', mark: 'prep', badge: 'Live · you approve',
    say: 'Posts are prepared and then wait for your approval. Nothing goes out until you say so.',
    blockers, warnings };
}

/* The setup items, as a list you can act on rather than a banner you learn to
   ignore. They do not change until you edit .env or reconnect, so re-reading
   them daily is noise — it stays collapsed unless something is actually
   stopping publishing. */
function setupNotes(st, forceOpen = false) {
  const list = [...new Set(st.blockers || [])];
  const warns = [...new Set(st.warnings || [])];
  const parts = [];
  if (list.length) {
    const open = forceOpen || st.mark === 'stop';
    parts.push(`<details class="card" ${open ? 'open' : ''} style="margin-bottom:14px">
      <summary style="cursor:pointer;font-weight:580;font-size:13.5px;color:var(--alarm)">
        ${list.length} thing${list.length === 1 ? '' : 's'} to fix before publishing can work
      </summary>
      <ul style="margin:12px 0 0 18px;color:var(--muted);font-size:12.5px;line-height:1.65">
        ${list.map((x) => `<li>${esc(x)}</li>`).join('')}
      </ul>
    </details>`);
  }
  if (warns.length) {
    parts.push(`<details class="card" ${forceOpen ? 'open' : ''} style="margin-bottom:14px">
      <summary style="cursor:pointer;font-weight:580;font-size:13.5px;color:var(--accent)">
        ${warns.length} warning${warns.length === 1 ? '' : 's'} (Instagram still publishes)
      </summary>
      <ul style="margin:12px 0 0 18px;color:var(--muted);font-size:12.5px;line-height:1.65">
        ${warns.map((x) => `<li>${esc(x)}</li>`).join('')}
      </ul>
    </details>`);
  }
  return parts.join('');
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

function pendingReview() {
  return (S.overview?.accounts || []).reduce((n, a) => n + (a.awaiting_approval || 0), 0);
}

function pendingReplies() {
  return Math.max(0, Number(account()?.needs_reply) || 0);
}

function navItems() {
  const pending = pendingReview();
  const replies = pendingReplies();
  const activeGroup = NAV_GROUPS.find((g) => g.views.includes(S.view))?.id;
  return NAV_GROUPS.map((g) => ({
    ...g,
    on: activeGroup === g.id,
    // Two different queues, two different badges. Posts counts what is
    // waiting on an approval; Inbox counts comments the triage refused to
    // answer — a medical question, mostly — which only a person can close.
    badge: g.views.includes('queue') ? pending
         : g.views.includes('funnel') ? replies
         : 0,
  }));
}

function renderRail() {
  const o = S.overview;
  $('#version').textContent = o ? 'v' + o.version : '';

  $('#nav').innerHTML = navItems().map((g) => `
    <button class="${g.on ? 'on' : ''}" onclick="UI.go('${g.home}')"
      ${g.on ? 'aria-current="page"' : ''}>
      ${icon(g.icon)}<span>${g.label}</span>
      ${g.badge ? `<span class="badge" aria-label="${g.badge} posts need review">${g.badge}</span>` : ''}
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

  const dark = (document.documentElement.dataset.theme || 'ink') === 'ink';
  $('#rail-foot').innerHTML = `
    <button class="btn ghost sm" onclick="UI.setTheme('${dark ? 'paper' : 'ink'}')"
      title="Switch between the dark and the light theme">
      ${dark ? 'Light theme' : 'Dark theme'}
    </button>
    <form method="post" action="/logout"><button class="btn ghost sm wide" type="submit">Sign out</button></form>`;
}

/* The one element on every view. Badge, sentence, stop button — in that order,
   because that is the order you read them in when something looks wrong. */
function renderStatusbar() {
  const bar = $('#statusbar');
  const o = S.overview;
  if (!o) { bar.innerHTML = ''; bar.className = 'statusbar'; return; }
  const st = systemState(o);
  bar.className = `statusbar ${st.tone}`;
  const stopped = !!o.paused;
  const toControls = S.view === 'control'
    ? ''
    : `<button class="btn ghost sm" onclick="UI.go('control')">Controls</button>`;
  bar.innerHTML = `
    <span class="status-mark ${st.mark}"><i aria-hidden="true"></i>${esc(st.badge)}</span>
    <span class="status-say">${esc(st.say)}</span>
    <span class="status-act">
      ${toControls}
      <button class="btn ${stopped ? 'primary' : 'danger'} sm" onclick="UI.togglePause()">
        ${stopped ? 'Resume sending' : 'Stop everything'}</button>
    </span>`;
}

function renderTabbar() {
  $('#tabbar').innerHTML = navItems().map((g) => `
    <button class="${g.on ? 'on' : ''}" onclick="UI.go('${g.home}')"
      ${g.on ? 'aria-current="page"' : ''}>
      ${icon(g.icon)}${g.label}
      ${g.badge ? `<span class="badge">${g.badge}</span>` : ''}
    </button>`).join('');
}

function renderHeader() {
  const v = VIEWS.find((x) => x.id === S.view) || VIEWS[0];
  const group = NAV_GROUPS.find((g) => g.views.includes(S.view));
  $('#view-title').textContent = v.label;
  $('#view-sub').textContent = v.sub;

  const subnav = $('#view-subnav');
  const childViews = group?.views.length > 1
    ? group.views.map((id) => VIEWS.find((x) => x.id === id)).filter(Boolean) : [];
  subnav.innerHTML = childViews.map((child) => `
    <button class="subnav-btn ${S.view === child.id ? 'on' : ''}"
      onclick="UI.go('${child.id}')" ${S.view === child.id ? 'aria-current="page"' : ''}>
      ${child.label}
    </button>`).join('');
  subnav.hidden = !childViews.length;

  const a = account();
  const acts = [];
  /* The account picker lives in the rail on a desktop, and the rail is hidden
     on a phone — so it also belongs here, next to the page title. */
  const accounts = S.overview?.accounts || [];
  if (accounts.length > 1) {
    acts.push(`<select class="acct-pick" onchange="UI.pick(parseInt(this.value,10))"
      aria-label="Account">${accounts.map((x) =>
        `<option value="${x.id}" ${x.id === S.accountId ? 'selected' : ''}>@${esc(x.handle)}</option>`
      ).join('')}</select>`);
  }
  if (S.view === 'library' && a) {
    acts.push(`<button class="btn ghost sm" onclick="UI.runJob('ingest')">Check the blog now</button>`);
    acts.push(`<button class="btn sm" onclick="UI.atomise()">Re-read articles</button>`);
  } else {
    acts.push(`<button class="btn ghost sm" onclick="UI.refresh()">Refresh</button>`);
  }
  $('#view-actions').innerHTML = acts.join('');
}

/* ── views ────────────────────────────────────────────────────────────── */
const V = {};

/* ── shared studio components ─────────────────────────────────────────── */
function findPost(id) {
  return (S.studio?.pipeline?.showcase || []).find((x) => x.id === id)
    || (S.posts || []).find((x) => x.id === id)
    || null;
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

// These values come from /api/system; fallbacks mirror the backend defaults.
/* "New on the blog", shown wherever the owner is looking.
   Two separate facts live here and both matter: what the blog published, and
   where the one link they pasted into Instagram is currently pointing. A card
   that showed only the first would leave them wondering whether the sticker
   had caught up. */
function blogCard(compact = false) {
  const b = S.blog;
  if (!b) return '';
  const art = b.article;
  if (!art) {
    return `<div class="card blogcard">
      <div class="blog-kicker">The blog</div>
      <p class="blog-empty">No posts have been read from the blog yet. Add it
        under Sources, then run the <b>ingest</b> job from Controls.</p>
    </div>`;
  }
  const posted = art.published_at || art.fetched_at || 0;
  const fresh = posted && (Date.now() / 1000 - posted) < 72 * 3600;
  const sticker = b.sticker_url || '';
  return `<div class="card blogcard${fresh ? ' fresh' : ''}">
    <div class="blog-kicker">${fresh ? 'New on the blog' : 'Latest on the blog'}
      ${posted ? `<span class="blog-when">${esc(when(posted))}</span>` : ''}</div>
    <a class="blog-title" href="${esc(safeUrl(art.url))}" target="_blank" rel="noopener">${esc(art.title || 'Untitled')}</a>
    ${art.excerpt && !compact ? `<p class="blog-blurb">${esc(String(art.excerpt).slice(0, 180))}</p>` : ''}
    ${sticker ? `<div class="blog-link">
      <div>
        <div class="blog-link-lbl">Story sticker &amp; bio link</div>
        <code class="mono">${esc(sticker)}</code>
      </div>
      <div class="blog-link-act">
        <button class="btn ghost sm" onclick="copy('${esc(sticker)}')">Copy</button>
        <button class="btn ghost sm" onclick="UI.refreshBlogLink()">Re-point</button>
      </div>
    </div>
    <p class="blog-foot">${b.pointing_at_latest
      ? 'Paste this once. It follows the blog from here on — every new post repoints it automatically.'
      : '<b>This link is not on the newest post yet.</b> Press Re-point, or wait for the next ingest pass.'}</p>`
    : `<div class="blog-link">
        <div><div class="blog-link-lbl">No sticker link yet</div></div>
        <div class="blog-link-act">
          <button class="btn sm primary" onclick="UI.refreshBlogLink()">Make one</button>
        </div>
      </div>
      <p class="blog-foot">One short URL you paste into the Story link sticker
        and your bio once. Cadence repoints it at every new post, so it never
        goes stale.</p>`}
  </div>`;
}

function maxPPD() {
  return Math.max(1, Number(S.system?.max_posts_per_day) || 6);
}
function defaultPPD() {
  return Math.max(0.25, Number(S.system?.default_posts_per_day) || 6);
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
      Min interval ${sh.min_gap_minutes || 75}m · quiet hours 23:00–05:59
    </div>
    ${sh.pace_verdict ? `<div class="pace-verdict ${sh.pace_verdict.state === 'warn' ? 'warn' : ''}">
      <b>${Number(sh.target_posts_per_day || 0)}/day</b>
      <span>${esc(sh.pace_verdict.say || '')}</span>
    </div>` : ''}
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
      <span class="tag idle">Min gap: ${sh.min_gap_minutes || 75}m</span>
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

/* A still that is safe to show for a post, in order of preference.
 *
 * A rendered image is a frame someone designed. The GIF the renderer writes
 * alongside a Reel is the next best thing — it is cut from the middle of the
 * clip, so it carries the hook text rather than whatever the very first frame
 * faded in from. Returns '' when there is nothing trustworthy, and callers
 * must handle that rather than fall back to the video's own first frame. */
function posterFor(p) {
  if (!p) return '';
  const still = (p.media || []).find((m) => !isVideoUrl(m));
  return still || p.gif_url || '';
}

function filmstripCard(p) {
  const [cls, label] = STATUS[p.status] || ['idle', p.status];
  const vid = (p.media || []).find(isVideoUrl);
  const img = posterFor(p);
  let stage;
  if (vid && img) {
    /* The tile shows the poster, never a frame off the video.
     *
     * `preload="metadata"` with no poster meant the browser decoded whatever
     * happened to be at the start of the file and painted that — and plenty
     * of this account's Reels open on a near-black frame, so the dashboard
     * read as broken when the Reel was fine. A poster plus `preload="none"`
     * means nothing is decoded until you actually hover to play it, which
     * also saves the VPS a pile of range requests on every page load. */
    stage = `<img class="backdrop" src="${esc(img)}" alt="" aria-hidden="true" loading="lazy">
      <video class="art" src="${esc(vid)}" poster="${esc(img)}" muted loop playsinline
        preload="none"
        onmouseenter="this.play().catch(()=>{})"
        onmouseleave="this.pause();this.removeAttribute('src');this.setAttribute('src','${esc(vid)}')"></video>
      <span class="stage-play">&#9654; Play</span>`;
  } else if (vid) {
    /* No poster to stand in for it. Rather than gamble on the first frame,
       show what the post actually says and let the screening room play it. */
    const hook = p.slides?.[0]?.headline || p.slides?.[0]?.text || p.title || '';
    stage = `<div class="stage-ph">
      <span class="tag idle" style="align-self:flex-start">${esc(p.topic || p.format)}</span>
      <div class="hook">${esc(hook.slice(0, 74))}</div>
      <span class="hint" style="font-size:10.5px">Rendered — open to watch</span>
    </div>
    <span class="stage-play">&#9654; Play</span>`;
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
      <h3>Start with one account and one blog</h3>
      <p>Cadence reads the blog, writes and renders posts from it, schedules them
         through the hours your audience is actually awake, and answers the
         comments it is allowed to answer.</p>
      <button class="btn primary" onclick="UI.newAccount()">Add your first account</button>
    </div>`;
  }

  const a = account() || o.accounts[0];
  const st = S.studio;
  const sys = systemState(o);
  const counts = st?.pipeline?.counts || {};
  const perDay = Math.max(1, Math.round(Number(a.posts_per_day) || defaultPPD()));
  const reelTarget = Math.min(4, perDay);
  const today = Math.max(0, Number(a.published_today) || 0);
  const readyNow = (counts.ready || 0) + (counts.approved || 0);
  const review = counts.awaiting_approval || 0;
  const queued = (counts.planned || 0) + (counts.rendering || 0) + readyNow + review;
  const fbCounts = a.facebook_crosspost_counts || {};
  const fbNeedsAttention = (fbCounts.blocked || 0) + (fbCounts.failed || 0) + (fbCounts.uncertain || 0);
  const fbPending = (fbCounts.queued || 0) + (fbCounts.retry || 0) + (fbCounts.publishing || 0);
  const fbTracked = Object.values(fbCounts).reduce((sum, count) => sum + (Number(count) || 0), 0);
  const facebookLine = !a.facebook_crosspost
    ? 'Facebook cross-posting is off'
    : !a.facebook_page_linked
      ? 'Link a Facebook Page to cross-post Reels'
      : fbNeedsAttention
        ? `Facebook Page · ${fmt(fbCounts.published || 0)} published · ${fmt(fbPending)} pending · ${fmt(fbNeedsAttention)} need attention`
        : fbTracked
          ? `Facebook Page · ${fmt(fbCounts.published || 0)} published · ${fmt(fbPending)} pending`
          : 'Facebook Page linked · new Reels cross-post after Instagram confirms them';
  const overdue = a.next_publish_at && a.next_publish_at <= Date.now() / 1000;

  let html = setupNotes(sys);
  if (a.last_error) {
    html += `<div class="banner danger" style="margin-bottom:14px">
      <div><b>Instagram refused the last request</b><br>${esc(a.last_error)}</div></div>`;
  }

  /* The writing quietly changes when no model answers.
   *
   * The offline templates still produce a complete, on-brand post with a
   * real purchase link, so nothing looks broken here -- it is a tip script
   * where the book story should be, and that difference was invisible. Show
   * it while it is happening, and show what is already queued that way. */
  const ai = o.llm || {};
  const offlineQueued = Number(ai.offline_scripts || 0);
  if (ai.offline || offlineQueued) {
    const benched = Object.keys(ai.benched || {});
    html += `<div class="banner ${ai.offline ? 'danger' : ''}" style="margin-bottom:14px">
      <div><b>${ai.offline
        ? 'No AI model is answering — the templates are writing'
        : 'Some posts were written without a model'}</b><br>
        ${ai.offline
          ? `${benched.length
              ? `${esc(benched.join(', '))} ${benched.length === 1 ? 'is' : 'are'} rate-limited or down.`
              : 'No provider is configured with a key.'} New scripts are tip
             scripts from the offline templates, not the book story.`
          : ''}
        ${offlineQueued
          ? `${fmt(offlineQueued)} queued ${offlineQueued === 1 ? 'post was' : 'posts were'}
             written that way and ${offlineQueued === 1 ? 'is' : 'are'} marked below.`
          : ''}
      </div></div>`;
  }

  /* Today, as a day of slots.
   *
   * A row of identical pips could not tell "nothing has gone out yet" from
   * "everything has". Filled slots are published, outlined slots are posts
   * that are finished and waiting their turn, and the empty ones are capacity
   * nothing has been written for yet. */
  const slots = Math.min(24, perDay);
  const done = Math.min(slots, today);
  const waiting = Math.min(slots - done, readyNow);
  // The key below has to describe the strip, not a different quantity. The
  // first waiting slot turns red when publishing is overdue, so that colour
  // needs naming; and `readyNow` is the whole finished backlog, which can be
  // far larger than the slots left today — printing it beside the colour of
  // two drawn slots read as though ten of them were on screen.
  const lateCount = overdue && waiting > 0 ? 1 : 0;
  const dueCount = Math.max(0, waiting - lateCount);
  const backlog = Math.max(0, readyNow - waiting);
  const strip = Array.from({ length: slots }, (_, i) => {
    if (i < done) return '<span class="slot done"></span>';
    if (i < done + waiting) {
      return `<span class="slot ${i === done && overdue ? 'late' : 'due'}"></span>`;
    }
    return '<span class="slot"></span>';
  }).join('');

  const nextLine = a.next_publish_at
    ? `${overdue ? 'Overdue since' : 'Next out'} <b>${esc(scheduledAt(a.next_publish_at, a.timezone))}</b>`
      + ` · ${esc(when(a.next_publish_at))}`
    : 'Nothing scheduled yet';

  html += `<div class="card daycard">
    <div class="dayhead">
      <div>
        <div class="k" style="font:600 10.5px/1 var(--sans);letter-spacing:.1em;text-transform:uppercase;color:var(--faint)">
          Published today · @${esc(a.handle)}</div>
        <div class="big">${fmt(done)}<span> / ${fmt(perDay)}</span></div>
        <div class="hint" style="margin-top:4px">Daily mix · up to ${reelTarget} Reels + 1 Story · Carousel Wednesday and Friday</div>
      </div>
      <div style="text-align:right">
        ${moveChip(a.pace)}
        <div class="hint" style="margin-top:6px">${nextLine}</div>
      </div>
    </div>
    <div class="daystrip" role="img"
      aria-label="${done} of ${perDay} posts published today, ${waiting} finished and waiting">${strip}</div>
    <div class="daykey">
      <span><i class="done"></i>${fmt(done)} published</span>
      ${lateCount ? `<span><i class="late"></i>${fmt(lateCount)} overdue</span>` : ''}
      ${dueCount ? `<span><i class="due"></i>${fmt(dueCount)} ready for the slots left</span>` : ''}
      <span><i></i>${fmt(Math.max(0, slots - done - waiting))} slots with nothing written yet</span>
    </div>
    ${backlog ? `<p class="daynote">
      <b>${fmt(readyNow)} posts are finished and waiting</b> — ${fmt(backlog)} more than
      today’s remaining slots can take. At ${fmt(perDay)} a day that is
      ${(readyNow / Math.max(1, perDay)).toFixed(1)} days of queue. They will go out in order;
      nothing is lost.</p>` : ''}
  </div>`;

  const goalBar = a.measured_reels
    ? `<div class="hint" style="margin:4px 0">${fmt(a.reel_plays)} / 1,000 tracked Reel views</div><div class="bar-track" role="progressbar" aria-label="Progress to 1,000 tracked Reel views" aria-valuemin="0" aria-valuemax="1000" aria-valuenow="${Math.min(1000, Number(a.reel_plays) || 0)}"><div class="bar-fill" style="width:${Math.min(100, Math.round((Number(a.reel_plays) || 0) / 10))}%"></div></div>`
    : '';
  html += `<div class="grid c4" style="margin-top:14px">
    ${statCard('28-day reach', a.profile_updated_at ? fmt(a.reach_28d) : '—',
      a.profile_updated_at ? `Instagram last answered ${when(a.profile_updated_at)}` : 'Waiting on insights',
      '', '', a.movement?.reach_28d)}
    ${statCard('Followers', a.profile_updated_at ? fmt(a.followers) : '—',
      a.movement?.readings ? `${a.movement.readings} readings so far` : 'Waiting on insights',
      '', '', a.movement?.followers)}
    ${statCard('Reel views', a.measured_reels ? fmt(a.reel_plays) : '—',
      a.measured_reels ? `across ${a.measured_reels} measured Reel${a.measured_reels === 1 ? '' : 's'}`
                       : 'Waiting for Instagram insights · first milestone 1,000', 'accent', goalBar, a.movement?.reel_plays)}
    ${statCard('In the queue', fmt(queued),
      `${fmt(counts.planned || 0)} to write · ${fmt(counts.rendering || 0)} rendering · ${fmt(readyNow)} finished`)}
  </div>`;

  /* The only list here that asks you for a decision. */
  const holding = (S.posts || []).filter(
    (p) => p.status === 'awaiting_approval' || p.status === 'failed');
  const safeToBulk = holding.filter(
    (p) => p.status === 'awaiting_approval' && !p.review_note
      && !String(p.error || '').startsWith('PUBLISH_UNCERTAIN:')).length;

  if (S.blog) {
    html += `<div class="section-hd"><h2>From the blog</h2>
      <span class="note">What the sticker link is advertising</span></div>`;
    html += blogCard(true);
  }

  html += `<div class="section-hd"><h2>Waiting on you</h2>
    ${safeToBulk > 1
      ? `<button class="btn sm" onclick="UI.approveAll()">Approve the ${safeToBulk} with no flags</button>`
      : `<span class="note">${holding.length ? `${holding.length} post${holding.length === 1 ? '' : 's'}` : 'Nothing held'}</span>`}
  </div>`;
  html += holding.length
    ? `<div class="card needs">${holding.slice(0, 6).map(needRow).join('')}</div>
       ${holding.length > 6
         ? `<button class="btn ghost sm queue-more" onclick="UI.go('queue')">See all ${holding.length} in Posts</button>`
         : ''}`
    : `<div class="card"><div class="hint">Nothing is held up.
        ${o.autopilot
          ? 'Finished posts publish on their own; anything that trips a source check will appear here.'
          : 'Posts land here for your approval as they finish rendering.'}</div></div>`;

  /* Coming up. De-duplicated by the still we would actually show, so two
     posts that happen to share a render do not both take a tile. */
  const showcase = [];
  const seen = new Set();
  for (const p of st?.pipeline?.showcase || []) {
    if (p.status === 'published') continue;
    const key = String(posterFor(p)).split('?')[0];
    if (key && seen.has(key)) continue;
    if (key) seen.add(key);
    showcase.push(p);
    if (showcase.length === 4) break;
  }
  html += `<div class="section-hd"><h2>Going out next</h2>
    <button class="btn ghost sm" onclick="UI.go('queue')">All posts</button></div>`;
  html += showcase.length
    ? `<div class="filmstrip">${showcase.map(filmstripCard).join('')}</div>`
    : `<div class="card"><div class="hint">Nothing is scheduled.
        <a href="#" onclick="event.preventDefault();UI.go('control')">Write a batch from Controls</a>
        and Cadence will render it and place it in the best slots it knows about.</div></div>`;

  const workflow = [
    ['To write', counts.planned || 0],
    ['Rendering', counts.rendering || 0],
    ['Finished', readyNow],
    ['Held for you', review],
    ['Published', counts.published || 0],
    ['Failed', counts.failed || 0],
    ['Stories queued', a.stories_queued || 0],
  ];
  html += `<div class="section-hd"><h2>The pipeline</h2>
      <span class="note">Posts and Stories, by stage</span></div>
  <div class="card pipeline-summary" aria-label="Post counts by stage">
    ${workflow.map(([label, count]) => `<div class="pipeline-count ${
      label === 'Failed' && count ? 'has-error' : count ? '' : 'is-zero'}">
      <span>${label}</span><b>${fmt(count)}</b></div>`).join('')}
  </div>`;
  html += `<div class="card" style="margin-top:8px;display:flex;gap:18px;flex-wrap:wrap;align-items:center">
    <b>Facebook Reels</b><span class="hint">${esc(facebookLine)}</span></div>`;

  html += `<div class="section-hd"><h2>Lately</h2>
    <button class="btn ghost sm" onclick="UI.go('settings')">Full log</button></div>
    <div class="card">${studioFeed((st?.pipeline?.events || []).slice(0, 6))}</div>`;

  return html;
};

/* One row in "Waiting on you". Deliberately not a postCard: the point here is
   to decide, not to study, so it carries the two or three buttons that end the
   decision and nothing else. */
function needRow(p) {
  const uncertain = String(p.error || '').startsWith('PUBLISH_UNCERTAIN:');
  const img = posterFor(p);
  const [cls, label] = STATUS[p.status] || ['idle', p.status];
  let acts;
  if (uncertain) {
    acts = `<button class="btn sm" onclick="UI.retryUncertain(${p.id})">Check Instagram first</button>`;
  } else if (p.status === 'failed') {
    acts = `<button class="btn sm" onclick="UI.rerender(${p.id})">Render again</button>
      <button class="btn ghost sm" onclick="UI.reject(${p.id})">Drop it</button>`;
  } else if (p.review_note) {
    acts = `<button class="btn primary sm" onclick="UI.inspectPost(${p.id})">Read the source</button>
      <button class="btn ghost sm" onclick="UI.reject(${p.id})">Drop it</button>`;
  } else {
    acts = `<button class="btn primary sm" onclick="UI.approve(${p.id})">Approve</button>
      <button class="btn ghost sm" onclick="UI.inspectPost(${p.id})">Look</button>
      <button class="btn ghost sm" onclick="UI.reject(${p.id})">Drop it</button>`;
  }
  return `<div class="need">
    ${img
      ? `<img class="need-thumb" src="${esc(img)}" alt="" loading="lazy"
           onclick="UI.inspectPost(${p.id})">`
      : `<div class="need-thumb ph" onclick="UI.inspectPost(${p.id})">${esc(p.format)}</div>`}
    <div class="need-copy">
      <div class="t">${esc(p.title)}</div>
      <div class="m">
        <span class="tag ${uncertain ? 'err' : cls}">${esc(uncertain ? 'Check Instagram' : label)}</span>
        <span class="fmt">${esc(p.format)}</span>
        ${p.review_note ? '<span class="tag wait">Source check</span>' : ''}
        ${p.written_offline ? `<span class="tag wait" title="Every AI model was unreachable when this was written, so the offline templates wrote it. It is a sound tip script, but not the book story.">Written offline</span>` : ''}
        <span>${esc(when(p.scheduled_at))}</span>
      </div>
    </div>
    <div class="need-act">${acts}</div>
  </div>`;
}

/* ── controls ─────────────────────────────────────────────────────────────
 * Everything that changes what the system does, in one place, each with a
 * sentence saying what it will do. The owner's complaint was that there were
 * "no controls, nothing there" — the operations existed, several of them only
 * as CLI commands, and none of them had a button. */
V.control = () => {
  const o = S.overview;
  if (!o) return skeleton();
  const a = account();
  if (!a) return noAccount();
  const sys = systemState(o);
  const st = S.studio;
  const counts = st?.pipeline?.counts || {};
  const perDay = Math.max(1, Math.round(Number(a.posts_per_day) || defaultPPD()));
  const reelTarget = Math.min(4, perDay);
  const pace = S.paceDraft === null ? perDay : S.paceDraft;
  const queued = (counts.planned || 0) + (counts.rendering || 0) + (counts.ready || 0)
    + (counts.approved || 0) + (counts.awaiting_approval || 0);
  const queueLimit = perDay * 3;
  const queueFull = queued >= queueLimit;
  const blocked = sys.mark === 'stop' && sys.key !== 'paused';
  const live = !o.dry_run;
  const auto = !!o.autopilot;

  let html = setupNotes(sys, true);

  html += `<div class="section-hd"><h2>Sending</h2>
    <span class="note">These three decide whether anything reaches Instagram</span></div>
    <div class="card controls">

      <div class="ctl">
        <div class="ctl-copy">
          <h4>Everything
            ${o.paused ? '<span class="tag err">Stopped</span>' : '<span class="tag ok">Running</span>'}</h4>
          <p>${o.paused
            ? 'Nothing outward-facing is happening. Resuming lets posts publish, DMs send and ad budgets change again, on whatever mode is set below.'
            : 'The master stop. It halts publishing, DMs, comment replies and ad spend <b>immediately</b> — planning and rendering keep going, so the queue is still full when you resume.'}</p>
        </div>
        <div class="ctl-act">
          <button class="btn ${o.paused ? 'primary' : 'solid-danger'}" onclick="UI.togglePause()">
            ${o.paused ? 'Resume sending' : 'Stop everything now'}</button>
        </div>
      </div>

      <div class="ctl">
        <div class="ctl-copy">
          <h4>Mode</h4>
          <p>${live
            ? 'Live. Posts in the queue are published to Instagram for real.'
            : 'Rehearsing. The whole pipeline runs against a mock, so you can watch it write, render and schedule without anything reaching Instagram.'}</p>
        </div>
        <div class="ctl-act">
          <div class="seg" role="group" aria-label="Mode">
            <button class="${!live ? 'on prep' : ''}" onclick="UI.setMode(false)">Rehearse</button>
            <button class="${live ? 'on live' : ''}" onclick="UI.setMode(true)"
              ${(sys.blockers.length && !live) ? 'disabled title="Fix the setup items above first"' : ''}>Live</button>
          </div>
        </div>
      </div>

      <div class="ctl">
        <div class="ctl-copy">
          <h4>Approvals</h4>
          <p>${auto
            ? 'Finished posts publish on their own, in their scheduled slots. Anything that trips a health-claim or brand-wording check still waits for you.'
            : 'Every finished post waits for you to approve it. Nothing goes out while you are asleep.'}</p>
        </div>
        <div class="ctl-act">
          <div class="seg" role="group" aria-label="Approvals">
            <button class="${!auto ? 'on prep' : ''}" onclick="UI.setAutopilot(false)">I approve each</button>
            <button class="${auto ? 'on live' : ''}" onclick="UI.setAutopilot(true)"
              ${(sys.blockers.length && live && !auto) ? 'disabled title="Fix the setup items above first"' : ''}>Publish on its own</button>
          </div>
        </div>
      </div>

      <div class="ctl">
        <div class="ctl-copy">
          <h4>Pace</h4>
          <p>A daily target, not a burst. Cadence spreads this across the hours
             your audience is actually awake and never sends the batch at once.
             The planner also holds a rolling buffer of
             <b>${fmt(queueLimit)}</b> posts — three days at this pace — and
             declines to queue beyond it.</p>
        </div>
        <div class="ctl-act">
          <div class="pace">
            <input type="range" id="pace-range" min="1" max="${maxPPD()}" step="1" value="${pace}"
              oninput="UI.pacePreview(this.value)" aria-label="Posts per day">
            <div>
              <div class="pace-read" id="pace-read">${pace}</div>
              <div class="pace-unit">per day</div>
            </div>
          </div>
          <button class="btn ${pace !== perDay ? 'primary' : ''}" onclick="UI.savePace()"
            ${pace === perDay ? 'disabled' : ''}>Save pace</button>
        </div>
      </div>
    </div>`;

  html += `<div class="section-hd"><h2>Make more</h2>
    <span class="note">${fmt(queued)} of ${fmt(queueLimit)} buffer slots used</span></div>
    <div class="card controls">

      <div class="ctl">
        <div class="ctl-copy">
          <h4>Write today’s Reels</h4>
          <p>Picks unused points out of the library, writes up to ${reelTarget} distinct
             Reels, schedules them into the best slots it knows and starts
             rendering. Duplicates are refused, so a batch can come back short
             if the library is thin.</p>
        </div>
        <div class="ctl-act">
          <button class="btn primary" onclick="UI.planReels(${reelTarget})" ${queueFull ? 'disabled' : ''}>
            ${queueFull ? 'Buffer is full' : `Write up to ${reelTarget} Reels`}</button>
        </div>
      </div>

      <div class="ctl">
        <div class="ctl-copy">
          <h4>Prepare the next Carousel test</h4>
          <p>One Carousel is scheduled on Wednesday and one on Friday. Each uses
             a different hook so results can be compared with your Reels.</p>
        </div>
        <div class="ctl-act">
          <button class="btn" onclick="UI.planBatch('carousel', 2)" ${queueFull ? 'disabled' : ''}>Prepare next Carousel</button>
        </div>
      </div>

      <div class="ctl">
        <div class="ctl-copy">
          <h4>Top up the next three days</h4>
          <p>Fills whatever gaps are left in the next three days of schedule
             without forcing a fixed count. This is the same job the scheduler
             runs on its own every three hours.</p>
        </div>
        <div class="ctl-act">
          <button class="btn" onclick="UI.plan()">Top up</button>
        </div>
      </div>

      <div class="ctl">
        <div class="ctl-copy">
          <h4>Move queued posts onto better hours</h4>
          <p>Re-times everything still queued onto the hours this account has
             actually performed in, respecting the minimum gap and quiet hours.
             Scheduled times change; the posts themselves do not.</p>
        </div>
        <div class="ctl-act">
          <button class="btn" onclick="UI.optimizeTimes()">Rebalance times</button>
        </div>
      </div>
    </div>`;

  /* Media brightness. A long job, so it reports progress rather than
     returning a bare ok and leaving you wondering. */
  const rr = S.rerender;
  const rrRunning = !!rr?.running;
  const rrPct = rr && rr.total
    ? Math.round(((rr.phase === 'rendering'
        ? rr.rerendered / Math.max(1, rr.dark)
        : rr.scanned / rr.total)) * 100)
    : 0;
  html += `<div class="section-hd"><h2>The blog link</h2>
    <span class="note">One URL for the Story sticker and the bio</span></div>`;
  html += blogCard(false);

  html += `<div class="section-hd"><h2>Media</h2>
    <span class="note">Fixing what has already been rendered</span></div>
    <div class="card controls">
      <div class="ctl">
        <div class="ctl-copy">
          <h4>Re-render anything too dark to read</h4>
          <p>Walks every post that already has media, measures how bright its
             opening frame is, and remakes the ones below the readable floor.
             Media rendered before the exposure fix keeps whatever its source
             photograph gave it, and nothing re-renders on its own — as far as
             the pipeline is concerned, a post with media is done.
             <b>Check first</b> reports without changing anything.</p>
          ${rr && (rrRunning || rr.message) ? `
            <div class="progress" aria-hidden="true"><i style="width:${Math.min(100, rrPct)}%"></i></div>
            <p style="margin-top:8px">
              ${rrRunning
                ? (rr.phase === 'rendering'
                    ? `Re-rendering ${rr.rerendered} of ${rr.dark}…`
                    : `Measuring ${rr.scanned} of ${rr.total || '…'} rendered posts…`)
                : esc(rr.message || '')}
            </p>` : ''}
        </div>
        <div class="ctl-act">
          <button class="btn ghost" onclick="UI.checkDark()" ${rrRunning ? 'disabled' : ''}>Check first</button>
          <button class="btn" onclick="UI.rerenderDark()" ${rrRunning ? 'disabled' : ''}>
            ${rrRunning ? 'Working…' : 'Re-render the dark ones'}</button>
        </div>
      </div>
    </div>`;

  if (st) html += `<div class="section-hd"><h2>Pacing limits</h2>
    <span class="note">Enforced locally, well under Instagram's own caps</span></div>
    ${shieldCard(st, true)}`;

  const jobs = S.system?.scheduler?.jobs || [];
  if (jobs.length) {
    html += `<div class="section-hd"><h2>Background jobs</h2>
      <span class="note">${S.system?.scheduler?.running ? 'Scheduler running' : 'Scheduler stopped'}</span></div>
      <div class="card pad-0"><table>
        <thead><tr><th>Job</th><th>What it does</th><th>Next run</th><th></th></tr></thead>
        <tbody>${jobs.map((j) => `<tr>
          <td class="mono">${esc(j.id)}</td>
          <td class="hint">${esc(j.name)}</td>
          <td class="hint">${j.next_run ? new Date(j.next_run).toLocaleTimeString() : '—'}</td>
          <td class="num"><button class="btn ghost sm" data-job="${esc(j.id)}">Run now</button></td>
        </tr>`).join('')}</tbody></table></div>`;
  }

  if (blocked) {
    html += `<div class="banner danger" style="margin-top:14px">
      <div><b>Live, but a publish would fail right now.</b> The items at the top
      of this page each stop publishing on their own. Nothing will go out until
      they are cleared.</div></div>`;
  }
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
  const perDay = Math.max(1, Math.round(Number(a.posts_per_day) || defaultPPD()));
  const reelTarget = Math.min(4, perDay);
  const queueCounts = S.studio?.pipeline?.counts || {};
  const queuePending = (queueCounts.planned || 0) + (queueCounts.rendering || 0)
    + (queueCounts.ready || 0) + (queueCounts.approved || 0)
    + (queueCounts.awaiting_approval || 0);
  const queueFull = queuePending >= perDay * 3;
  if (!S.posts.length) {
    return `<div class="empty-state">
      <h3>Nothing in the queue</h3>
      <p>Cadence writes posts out of the points it has extracted from your blog.
         Ask for a batch and it will write, schedule and render them.</p>
      <button class="btn primary" onclick="UI.planReels(${reelTarget})" ${queueFull ? 'disabled' : ''}>${
        queueFull ? 'Buffer full' : `Write up to ${reelTarget} Reels`}</button>
      <button class="btn" style="margin-left:6px" onclick="UI.planBatch('carousel', 2)" ${queueFull ? 'disabled' : ''}>Prepare next Carousel</button>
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

  const safeToBulk = groups['Needs attention'].filter(
    (p) => p.status === 'awaiting_approval' && !p.review_note
      && !String(p.error || '').startsWith('PUBLISH_UNCERTAIN:')).length;

  let html = `<div style="display:flex;gap:9px;flex-wrap:wrap;margin-bottom:16px">
    <button class="btn primary sm" onclick="UI.planReels(${reelTarget})" ${queueFull ? 'disabled' : ''}>${
      queueFull ? `Buffer full (${fmt(queuePending)})` : `Write up to ${reelTarget} Reels`}</button>
    <button class="btn sm" onclick="UI.planBatch('carousel', 2)" ${queueFull ? 'disabled' : ''}>Prepare next Carousel</button>
    <button class="btn ghost sm" onclick="UI.optimizeTimes()">Rebalance times</button>
    <button class="btn ghost sm" onclick="UI.go('control')">All controls</button>
  </div>`;
  for (const [name, list] of Object.entries(groups)) {
    if (!list.length) continue;
    const expanded = S.queueExpanded.has(name);
    const visible = expanded ? list : list.slice(0, 5);
    const bulk = name === 'Needs attention' && safeToBulk > 1
      ? `<button class="btn sm" onclick="UI.approveAll()">Approve the ${safeToBulk} with no flags</button>`
      : `<span class="note">${list.length}</span>`;
    html += `<div class="section-hd"><h2>${name}</h2>${bulk}</div>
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
  const fbState = String(p.facebook_crosspost_status || '');
  const fbTags = {
    queued: ['wait', 'Facebook queued'],
    retry: ['wait', 'Facebook retrying'],
    publishing: ['wait', 'Facebook sending'],
    published: ['ok', 'Facebook live'],
    paused: ['idle', 'Facebook paused'],
    blocked: ['err', 'Facebook blocked'],
    failed: ['err', 'Facebook failed'],
    uncertain: ['err', 'Check Facebook'],
  };
  const fbTag = fbTags[fbState]
    ? `<span class="tag ${fbTags[fbState][0]}" title="${esc(p.facebook_crosspost_error || '')}">${fbTags[fbState][1]}</span>`
    : '';
  const open = S.expanded.has(p.id);
  const vidSrc = (p.media || []).find(isVideoUrl);
  const imgSrc = posterFor(p);
  /* A still if we have one, in every case. A <video> here would paint its own
     opening frame, and a Reel that fades in from black makes the whole row
     look like a failed render. */
  const thumbInner = imgSrc
    ? `<img class="thumb${vidSrc ? ' ratio-9x16' : ''}" src="${esc(imgSrc)}" alt="" loading="lazy">`
    : `<div class="thumb${vidSrc ? ' ratio-9x16' : ''} ph">${vidSrc ? 'reel' : (p.format === 'reel' ? 'reel' : 'pending')}</div>`;
  const thumb = `<div onclick="UI.inspectPost(${p.id})" style="cursor:pointer" title="Open the preview">${thumbInner}</div>`;

  const metrics = p.status === 'published' ? `<div class="mx">
      <div><b>${fmt(m.reach || 0)}</b> reach</div>
      ${p.format === 'reel' ? `<div><b>${m.views_available ? fmt(m.plays || 0) : '—'}</b> views${m.views_available ? '' : '<span class="hint"> awaiting Instagram data</span>'}</div>` : ''}
      <div><b>${fmt(m.likes || 0)}</b> likes</div>
      <div><b>${fmt(m.saves || 0)}</b> saves</div>
      <div><b>${fmt(m.shares || 0)}</b> sends</div>
      ${m.watch_s ? `<div><b>${Number(m.watch_s).toFixed(1)}s</b> watch</div>` : ''}
      ${p.revenue ? `<div style="color:var(--gold)"><b>${money(p.revenue)}</b> earned</div>` : ''}
    </div>` : '';

  /* One row, every action that post can take. Approve / drop / regenerate /
     publish now / reschedule are the five the owner asked for; which of them
     is offered depends on the stage, because a planned post has nothing to
     publish and a published one cannot be rescheduled. */
  const drop = `<button class="btn ghost sm" onclick="UI.reject(${p.id})">Drop it</button>`;
  const retime = `<button class="btn ghost sm" onclick="UI.reschedule(${p.id})">Reschedule</button>`;
  let acts = '';
  if (publishUncertain) {
    acts = `<button class="btn sm" onclick="UI.retryUncertain(${p.id})">Check Instagram, then retry</button>${drop}`;
  } else if (p.status === 'awaiting_approval') {
    acts = p.review_note
      ? `<button class="btn primary sm" onclick="UI.inspectPost(${p.id})">Read the source</button>${drop}${retime}`
      : `<button class="btn primary sm" onclick="UI.approve(${p.id})">Approve</button>
        <button class="btn sm" onclick="UI.publishNow(${p.id})">Publish now</button>
        ${drop}${retime}
        <button class="btn ghost sm" onclick="UI.rerender(${p.id})">Regenerate</button>`;
  } else if (p.status === 'failed') {
    acts = `<button class="btn sm" onclick="UI.rerender(${p.id})">Regenerate</button>${drop}${retime}`;
  } else if (p.status === 'planned') {
    acts = `<button class="btn sm" onclick="UI.rerender(${p.id})">Render now</button>${drop}${retime}`;
  } else if (p.status === 'approved' || p.status === 'ready') {
    acts = `<button class="btn sm" onclick="UI.publishNow(${p.id})">Publish now</button>
      ${retime}
      <button class="btn ghost sm" onclick="UI.rerender(${p.id})">Regenerate</button>${drop}`;
  } else if (p.status === 'published' && p.permalink) {
    acts = `<a class="btn ghost sm" href="${esc(safeUrl(p.permalink))}" target="_blank" rel="noopener">Open on Instagram</a>`;
  }
  acts = `<button class="btn ghost sm" onclick="UI.inspectPost(${p.id})">Preview</button>` + acts;
  if (!publishUncertain && p.status !== 'published') {
    acts += `<button class="btn ghost sm" onclick="UI.editPost(${p.id})">Edit text</button>`;
  }

  return `<article class="post">
    ${thumb}
    <div class="body">
      <div class="row">
        <span class="tag ${cls}">${esc(label)}</span>
        <span class="fmt">${esc(p.format)}</span>
        <span class="tag idle">${esc(String(p.topic).replace(/_/g, ' '))}</span>
        ${p.cta_keyword ? `<span class="tag violet">DM: ${esc(p.cta_keyword)}</span>` : ''}
        ${audioTag(p.audio)}
        ${fbTag}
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
      ${fbState && p.facebook_crosspost_error ? `<div class="hint" style="color:var(--danger);margin-top:6px">${esc(p.facebook_crosspost_error)}</div>` : ''}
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
  const measuredReels = Number(perf.measured_reels) || 0;
  const updated = Number(perf.metrics_updated_at) || 0;

  let html = `<div class="grid c4">
    ${statCard('Reach', measured ? fmt(perf.reach) : '—', `${measured} of ${fmt(perf.published_posts || 0)} published posts measured`)}
    ${statCard('Reel views', measuredReels ? fmt(perf.plays) : '—', measuredReels ? `${fmt(measuredReels)} Reels with view data · latest ${when(updated)}` : 'Waiting for Instagram view data', 'sage')}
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
        <label class="f"><span>Publishing pace · at most ${maxPPD()} per day</span>
          <input type="number" id="s-ppd" step="1" min="1" max="${maxPPD()}"
            value="${Math.min(maxPPD(), Math.max(1, Number(a.posts_per_day) || defaultPPD()))}">
          <span class="hint">Your selected operating cap is ${maxPPD()} per account per day. Cadence spaces posts across active hours and keeps the three-post rolling burst guard. High volume does not guarantee more reach.</span></label>
        <label class="f"><span>Status</span>
          <select id="s-status">
            ${['active', 'paused', 'draft'].map((v) =>
              `<option value="${v}" ${a.status === v ? 'selected' : ''}>${v}</option>`).join('')}
          </select></label>
      </div>
      <label class="switch" style="margin:4px 0 16px">
        <input type="checkbox" id="s-facebook" ${a.facebook_crosspost ? 'checked' : ''}>
        <span class="track"></span>
        <span>Cross-post new Reels to the linked Facebook Page
          <span class="hint">Requires a linked Page and the Facebook permission <code class="mono">pages_manage_posts</code>. Instagram publishing continues if Facebook is unavailable.</span>
        </span>
      </label>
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

  const theme = document.documentElement.dataset.theme || 'ink';
  html += `<div class="section-hd"><h2>Appearance</h2></div>
    <div class="card controls"><div class="ctl">
      <div class="ctl-copy">
        <h4>Theme</h4>
        <p>Kept in this browser, so each device you check Cadence on can differ.
           The light theme is the readable one outdoors.</p>
      </div>
      <div class="ctl-act">
        <div class="seg" role="group" aria-label="Theme">
          <button class="${theme === 'ink' ? 'on' : ''}" onclick="UI.setTheme('ink')">Dark</button>
          <button class="${theme === 'paper' ? 'on' : ''}" onclick="UI.setTheme('paper')">Light</button>
        </div>
      </div>
    </div></div>`;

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

/* A confirmation that says what will actually happen.
 *
 * window.confirm cannot carry more than a line, renders as an unstyled grey
 * box, and on a phone gives no context at all — which is how you end up with
 * an owner who is afraid to touch their own controls. This states the
 * consequences as a list of plain sentences and names the button after the
 * action rather than "OK", so the last thing you read before committing is
 * what you are committing to. */
function confirmAct({ title, lead = '', what = [], confirmLabel, danger = false, onConfirm }) {
  _modalReturnFocus = document.activeElement;
  $('#modal-root').innerHTML = `<div class="modal-bg" onclick="if(event.target===this)UI.closeModal()">
    <div class="modal" role="dialog" aria-modal="true" aria-label="${esc(title)}">
      <h2>${esc(title)}</h2>
      ${lead ? `<div class="mh">${esc(lead)}</div>` : ''}
      ${what.length ? `<ul class="confirm-what${danger ? ' danger' : ''}">
        ${what.filter(Boolean).map((x) => `<li>${esc(x)}</li>`).join('')}</ul>` : ''}
      <div class="foot">
        <button type="button" class="btn ghost" onclick="UI.closeModal()">Cancel</button>
        <button type="button" class="btn ${danger ? 'solid-danger' : 'primary'}"
          id="confirm-go">${esc(confirmLabel)}</button>
      </div>
    </div></div>`;
  const go = $('#confirm-go');
  go.onclick = async () => {
    go.disabled = true;
    UI.closeModal();
    try { await onConfirm(); } catch (e) { /* act() has already said so */ }
  };
  setTimeout(() => go?.focus(), 60);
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
    S.paceDraft = null;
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
      if (S.view === 'overview' && id) {
        /* "Waiting on you" is the point of this view, so the held posts are
           fetched with it rather than only when you open Posts. */
        const [studioRes, postsRes] = await Promise.all([
          API.get(`/api/accounts/${id}/studio`),
          API.get(`/api/accounts/${id}/posts?status=awaiting_approval,failed&limit=40`),
        ]);
        S.studio = studioRes;
        S.posts = postsRes.posts;
      } else if (S.view === 'brain' && id) {
        S.studio = await API.get(`/api/accounts/${id}/studio`);
      } else if (S.view === 'control' && id) {
        const [studioRes, sysRes, rrRes] = await Promise.all([
          API.get(`/api/accounts/${id}/studio`),
          API.get('/api/system'),
          API.get('/api/system/rerender'),
        ]);
        S.studio = studioRes;
        S.system = sysRes;
        S.rerender = rrRes;
        if (S.paceDraft === null && account()) {
          S.paceDraft = Math.max(1, Math.round(Number(account().posts_per_day) || defaultPPD()));
        }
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
  retryUncertain(id) {
    const p = findPost(id);
    confirmAct({
      title: 'Only after you have checked Instagram',
      lead: p?.title || '',
      what: [
        'Cadence lost contact mid-publish and genuinely does not know whether this went out.',
        'Open the account on Instagram and look for it first.',
        'If it is already there and you confirm here, you will post it a second time.',
        'If it is absent, this publishes it now.',
      ],
      confirmLabel: 'It is not on Instagram — publish it',
      danger: true,
      onConfirm: async () => {
        const r = await act(() => API.post(`/api/posts/${id}/retry-uncertain`,
          { confirmed_not_published: true }));
        toast(r.ok ? 'Published' : `Not published: ${r.error || r.status}`, r.ok ? 'ok' : 'err');
        await loadCore(); await UI.loadView();
      },
    });
  },

  publishNow(id) {
    const p = findPost(id);
    const a = account();
    const slot = p?.local_time ? `${p.local_day} at ${p.local_time}` : '';
    confirmAct({
      title: 'Publish this one now?',
      lead: p?.title || '',
      what: [
        `It goes to @${a?.handle || 'this account'} immediately`
          + (slot ? `, ahead of its slot of ${slot}.` : '.'),
        'It counts against the 3-hour and 24-hour pacing limits, which may delay the next post.',
        'An Instagram post cannot be withdrawn from here; you would have to delete it in the app.',
        S.overview?.dry_run ? 'The mode is Rehearse, so this will be refused until you go Live.' : '',
      ],
      confirmLabel: 'Publish now',
      danger: true,
      onConfirm: async () => {
        toast('Publishing…');
        const r = await act(() => API.post(`/api/posts/${id}/publish`));
        toast(r.ok ? 'Published' : `Did not publish: ${r.error || r.status}`, r.ok ? 'ok' : 'err');
        await loadCore(); await UI.loadView();
      },
    });
  },

  async rerender(id) {
    toast('Rendering in the background…');
    const r = await act(() => API.post(`/api/posts/${id}/render?background=1`));
    toast(r.async ? 'Rendering — this page will update as it finishes'
      : (r.ok ? 'Rendered' : `Render failed: ${r.error}`), r.ok === false ? 'err' : 'ok');
    await loadCore();
    UI.loadView();
  },

  toggleRawLog() { S.rawLog = !S.rawLog; render(); },

  async optimizeTimes() {
    if (!S.accountId) return;
    toast('Moving queued posts onto the better hours…');
    const r = await act(() => API.post(`/api/accounts/${S.accountId}/brain/optimize-times`, {}));
    const n = r.rebalanced || 0;
    toast(n ? `Moved ${n} post${n === 1 ? '' : 's'} onto a stronger hour`
            : 'Everything queued is already on a good hour');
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
      actionBtns = `<button type="button" class="btn primary sm" onclick="UI.closeModal();UI.rerender(${p.id})">Render it now</button>
        <button type="button" class="btn ghost sm" onclick="UI.closeModal();UI.reschedule(${p.id})">Reschedule</button>` + actionBtns;
    } else if (p.status === 'awaiting_approval') {
      const approveLabel = p.review_note ? 'I have read the source — approve' : 'Approve';
      actionBtns = `<button type="button" class="btn primary sm" onclick="UI.closeModal();UI.approve(${p.id}, ${!!p.review_note})">${approveLabel}</button>
        <button type="button" class="btn ghost sm" onclick="UI.closeModal();UI.reschedule(${p.id})">Reschedule</button>
        <button type="button" class="btn ghost sm" onclick="UI.closeModal();UI.reject(${p.id})">Drop it</button>` + actionBtns;
    } else if (p.status === 'ready' || p.status === 'approved') {
      actionBtns = `<button type="button" class="btn primary sm" onclick="UI.closeModal();UI.publishNow(${p.id})">Publish now</button>
        <button type="button" class="btn ghost sm" onclick="UI.closeModal();UI.reschedule(${p.id})">Reschedule</button>
        <button type="button" class="btn ghost sm" onclick="UI.closeModal();UI.rerender(${p.id})">Regenerate</button>` + actionBtns;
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

  async planReels(count = 0) {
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

  async planBatch(mode = 'reel', count = 0) {
    // Reels have a four-per-day target. Story teasers are queued after a Reel
    // publishes, and Carousel slots are reserved for Wednesday and Friday.
    const pace = Math.max(1, Math.round(Number(account()?.posts_per_day) || defaultPPD()));
    const want = mode === 'carousel'
      ? Math.max(1, Math.min(2, Math.round(Number(count) || 2)))
      : Math.max(1, Math.min(4, pace, Math.round(Number(count) || 4)));
    const days = mode === 'carousel' ? 7 : 1;
    toast(mode === 'carousel' ? 'Preparing the next Wednesday/Friday Carousel…' : `Preparing ${want} unique Reels…`);
    const r = await act(() => API.post(`/api/accounts/${S.accountId}/plan`, {
      count: want, days, mode,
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
        : r.limited_by_schedule
          ? 'The Wednesday/Friday Carousel slots are already filled.'
          : 'No Carousel was made. Add fresh source material and try again.', created ? 'ok' : 'warn');
    } else {
      const auto = !S.overview?.dry_run && !S.overview?.paused
        && (!!S.overview?.autopilot || !!account()?.autopilot);
      toast(r.queue_full
        ? `Queue full (${fmt(r.queued)} queued). New posts can be added after scheduled posts publish.`
        : r.limited_by_queue
          ? `Added ${created} Reel${created === 1 ? '' : 's'} to keep a three-day queue (${fmt(r.queued)} total).${renderNote}`
        : r.limited_by_schedule
        ? 'The Reel slots for that day are full. The automatic planner will fill the next open day.'
        : created === want
        ? `${created} Reels added. Rendering starts automatically; ${auto ? 'publishing follows the spaced schedule.' : 'turn on live autopilot for automatic publishing.'}${renderNote}`
        : `${created} of ${want} Reels are ready to queue. Add fresh source material for more.`,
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

  /* ── the switches that decide whether anything reaches Instagram ──────
   * Each one says, before it fires, what it is about to do. These are the
   * controls the owner was missing, and an unlabelled toggle on a system that
   * publishes by itself is worse than no toggle at all. */

  togglePause() {
    const paused = !!S.overview?.paused;
    const o = S.overview;
    if (paused) {
      return confirmAct({
        title: 'Resume sending?',
        lead: 'Outward actions start again on whatever mode is currently set.',
        what: [
          o?.dry_run
            ? 'The mode is Rehearse, so nothing will actually reach Instagram until you set it to Live.'
            : (o?.autopilot
              ? 'The mode is Live with approvals off, so posts that are due will publish without asking.'
              : 'The mode is Live with approvals on, so posts wait for you one at a time.'),
          'Any post whose slot passed while stopped is overdue and may go out at once.',
          'Comment and DM auto-replies start sending again.',
        ],
        confirmLabel: 'Resume sending',
        onConfirm: async () => {
          await act(() => API.post('/api/flags', { paused: false }), 'Sending resumed');
          await loadCore(); await UI.loadView();
        },
      });
    }
    confirmAct({
      title: 'Stop everything now?',
      lead: 'The master stop. It is checked at the moment of each outward action, so it takes effect immediately rather than at the end of some cycle.',
      what: [
        'No posts publish, including any that are due this minute.',
        'No DMs and no comment replies go out.',
        'Ad budgets stop being changed.',
        'Writing, rendering and scheduling carry on, so the queue is still full when you resume.',
      ],
      confirmLabel: 'Stop everything',
      danger: true,
      onConfirm: async () => {
        await act(() => API.post('/api/flags', { paused: true, reason: 'stopped from the dashboard' }),
          'Stopped \u2014 nothing is being sent');
        await loadCore(); await UI.loadView();
      },
    });
  },

  setMode(goLive) {
    const o = S.overview;
    if (!o || goLive === !o.dry_run) return;
    if (!goLive) {
      return confirmAct({
        title: 'Go back to rehearsing?',
        lead: 'Cadence keeps writing, rendering and scheduling, but stops talking to Instagram.',
        what: [
          'Nothing publishes, including posts you have already approved.',
          'Comment and DM auto-replies stop going out.',
          'Reels fall back to local royalty-free audio instead of Instagram\u2019s catalogue.',
          'Everything already published stays published \u2014 this is not an undo.',
        ],
        confirmLabel: 'Rehearse only',
        onConfirm: async () => {
          await act(() => API.post('/api/flags', { dry_run: true }),
            'Rehearsing \u2014 nothing will be sent');
          await loadCore(); await UI.loadView();
        },
      });
    }
    const a = account();
    confirmAct({
      title: 'Publish to Instagram for real?',
      lead: `Posts will go to @${a?.handle || 'this account'}.`,
      what: [
        'Posts in the queue become eligible to publish to the live account.',
        o.autopilot
          ? 'Approvals are off, so finished posts will go out on their own schedule with no further prompt.'
          : 'Approvals are on, so each post still waits for you before it goes out.',
        'Approved comment and DM replies start sending to real people.',
        'Posts flagged for a source check stay held either way.',
        'An Instagram post cannot be withdrawn from here; you would have to delete it in the app.',
      ],
      confirmLabel: 'Go live',
      danger: true,
      onConfirm: async () => {
        await act(() => API.post('/api/flags', { dry_run: false }), 'Live \u2014 posts can now publish');
        await loadCore(); await UI.loadView();
      },
    });
  },

  setAutopilot(on) {
    const o = S.overview;
    if (!o || on === !!o.autopilot) return;
    if (on) {
      const counts = S.studio?.pipeline?.counts || {};
      const waiting = (counts.awaiting_approval || 0) + (counts.ready || 0);
      return confirmAct({
        title: 'Let Cadence publish without asking?',
        what: [
          waiting
            ? `${waiting} post${waiting === 1 ? '' : 's'} already finished and unflagged will be approved right now.`
            : 'Finished posts will be approved as soon as they render.',
          'From then on, posts publish in their scheduled slots with no prompt.',
          'Posts that trip a health-claim or brand-wording check still wait for you \u2014 this does not wave those through.',
          o.dry_run
            ? 'The mode is Rehearse, so none of this reaches Instagram yet.'
            : 'These go to the live Instagram account.',
        ],
        confirmLabel: 'Publish on its own',
        danger: !o.dry_run,
        onConfirm: async () => {
          await act(() => API.post('/api/flags', { autopilot: true }), 'Publishing on its own');
          await loadCore(); await UI.loadView();
        },
      });
    }
    confirmAct({
      title: 'Turn off automatic publishing?',
      what: [
        'Nothing publishes until you approve it, one post at a time.',
        'Posts keep being written, rendered and scheduled; they just wait for you.',
        'Any per-account override is cleared too, so nothing can keep publishing behind this switch.',
        'If you stop checking in, the queue fills to its buffer and planning pauses by itself.',
      ],
      confirmLabel: 'I will approve each one',
      onConfirm: async () => {
        await act(() => API.post('/api/flags', { autopilot: false }), 'Approvals are back on');
        await loadCore(); await UI.loadView();
      },
    });
  },

  /* Pace. Dragging only previews; nothing is written until you save, because
     the slider is easy to brush past on a phone. */
  pacePreview(value) {
    S.paceDraft = Math.max(1, Math.min(maxPPD(), parseInt(value, 10) || 1));
    const read = $('#pace-read');
    if (read) read.textContent = S.paceDraft;
    const btn = read?.closest('.ctl-act')?.querySelector('.btn');
    if (btn) {
      const current = Math.max(1, Math.round(Number(account()?.posts_per_day) || defaultPPD()));
      btn.disabled = S.paceDraft === current;
      btn.classList.toggle('primary', S.paceDraft !== current);
    }
  },

  async savePace() {
    const want = S.paceDraft;
    if (!S.accountId || want === null) return;
    await act(() => API.patch(`/api/accounts/${S.accountId}`, { posts_per_day: want }),
      `Pace set to ${want} a day`);
    S.paceDraft = null;
    await loadCore(); await UI.loadView();
  },

  /* Media brightness sweep. Long-running, so it polls and shows progress
     rather than returning a bare ok and leaving you guessing. */
  async refreshBlogLink() {
    toast('Pointing the link at the newest post…');
    const r = await act(() => API.post(`/api/accounts/${S.accountId}/blog/latest/refresh`, {}));
    await loadBlog();
    render();
    toast(r.title
      ? `The sticker link now opens "${r.title}".`
      : 'The sticker link now points at the newest post.', 'ok');
  },

  async checkDark() {
    S.rerender = await act(() => API.post('/api/system/rerender', { check: true }));
    toast('Measuring what is already rendered\u2026');
    render();
    UI.pollRerender();
  },

  rerenderDark() {
    confirmAct({
      title: 'Re-render anything too dark to read?',
      lead: 'Every rendered post is measured; the queued ones below the readable floor are made again.',
      what: [
        'The media file of each one is replaced. Captions, schedules and approvals are untouched.',
        'Posts that have already published are measured but never remade, so Instagram is not touched.',
        'It renders one at a time and can take several minutes on this server; other rendering will be slower meanwhile.',
        'A post that was approved goes back to waiting, because its media has changed.',
      ],
      confirmLabel: 'Re-render them',
      onConfirm: async () => {
        S.rerender = await act(() => API.post('/api/system/rerender', { limit: 40 }));
        toast('Started \u2014 this page will keep you posted');
        render();
        UI.pollRerender();
      },
    });
  },

  async pollRerender() {
    clearTimeout(UI._rrTimer);
    const tick = async () => {
      try { S.rerender = await API.get('/api/system/rerender'); }
      catch { return; }
      if (S.view === 'control') render();
      if (S.rerender.running) { UI._rrTimer = setTimeout(tick, 2500); return; }
      toast(S.rerender.message || 'Finished', S.rerender.phase === 'error' ? 'err' : 'ok');
      await loadCore();
      if (S.view === 'control') render();
    };
    UI._rrTimer = setTimeout(tick, 1200);
  },

  /* Approve the batch, never the flagged ones. The server enforces that too;
     this just says so before you press it. */
  approveAll() {
    const held = (S.posts || []).filter((p) => p.status === 'awaiting_approval');
    const safe = held.filter((p) => !p.review_note
      && !String(p.error || '').startsWith('PUBLISH_UNCERTAIN:'));
    const flagged = held.length - safe.length;
    if (!safe.length) { toast('Nothing to approve without a source check first.', 'warn'); return; }
    confirmAct({
      title: `Approve ${safe.length} post${safe.length === 1 ? '' : 's'}?`,
      what: [
        `${safe.length} post${safe.length === 1 ? ' raised' : 's raised'} no source-check flag and will be approved.`,
        flagged
          ? `${flagged} flagged for a source check ${flagged === 1 ? 'is' : 'are'} left alone \u2014 you still have to read ${flagged === 1 ? 'it' : 'them'}.`
          : 'Nothing is flagged for a source check.',
        S.overview?.dry_run
          ? 'The mode is Rehearse, so none of them reach Instagram.'
          : 'They will publish in their scheduled slots on the live account.',
      ],
      confirmLabel: `Approve ${safe.length}`,
      onConfirm: async () => {
        const r = await act(() => API.post(`/api/accounts/${S.accountId}/posts/approve-all`));
        toast(`Approved ${r.approved}`
          + (r.held_for_review ? ` \u2014 ${r.held_for_review} still held for a source check` : ''));
        await loadCore(); await UI.loadView();
      },
    });
  },

  reject(id) {
    const p = findPost(id);
    confirmAct({
      title: 'Drop this post?',
      lead: p?.title || '',
      what: [
        'It is marked skipped and will never publish.',
        'It leaves the queue, which frees a slot in the rolling buffer for a new post.',
        'Its rendered media stays on disk until housekeeping sweeps it.',
      ],
      confirmLabel: 'Drop it',
      onConfirm: async () => {
        await act(() => API.post(`/api/posts/${id}/skip`), 'Dropped');
        await loadCore(); await UI.loadView();
      },
    });
  },

  /* Reschedule. A real time field, not a text box you have to format by hand,
     plus the nudges that cover most of what you actually want. */
  reschedule(id) {
    const p = findPost(id);
    if (!p) return;
    const a = account();
    const base = p.scheduled_at ? new Date(p.scheduled_at * 1000) : new Date();
    const pad = (n) => String(n).padStart(2, '0');
    const asInput = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
      + `T${pad(d.getHours())}:${pad(d.getMinutes())}`;
    const best = (S.studio?.brain?.best_windows || [])[0];
    modal('Reschedule',
      `Times are in this browser\u2019s clock.${a?.timezone
        ? ` The account\u2019s own timezone is ${esc(a.timezone)}, which is what the posting windows are measured in.`
        : ''}`,
      `<label class="f"><span>Publish at</span>
         <input type="datetime-local" name="when" id="retime-at" value="${asInput(base)}" required>
       </label>
       <div style="display:flex;gap:7px;flex-wrap:wrap;margin:-4px 0 14px">
         <button type="button" class="btn ghost sm" onclick="UI.retimeNudge(1)">In an hour</button>
         <button type="button" class="btn ghost sm" onclick="UI.retimeNudge(4)">In four hours</button>
         <button type="button" class="btn ghost sm" onclick="UI.retimeNudge(24)">Tomorrow, same time</button>
       </div>
       ${best ? `<div class="hint">This account\u2019s strongest window is ${esc(best.label)}
         (${best.pct}% attention, ${esc(best.window)}). Rebalance times in Controls moves
         everything queued onto hours like that one in a single pass.</div>` : ''}`,
      async (d) => {
        const ts = Date.parse(String(d.when).replace(' ', 'T'));
        if (Number.isNaN(ts)) throw new Error('That is not a time I can read.');
        await API.patch(`/api/posts/${id}`, { scheduled_at: Math.floor(ts / 1000) });
        toast(`Moved to ${new Date(ts).toLocaleString()}`);
        await loadCore(); await UI.loadView();
      }, 'Move it');
  },

  retimeNudge(hours) {
    const input = $('#retime-at');
    if (!input) return;
    const pad = (n) => String(n).padStart(2, '0');
    const d = new Date(Date.now() + hours * 3600 * 1000);
    input.value = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
      + `T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  },

  setTheme(name) {
    document.documentElement.dataset.theme = name;
    try { localStorage.setItem('cadence.theme', name); } catch { /* private mode */ }
    const meta = document.querySelector('meta[name=theme-color]');
    if (meta) meta.content = name === 'paper' ? '#F5F1E8' : '#14110D';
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
      field('posts_per_day', `Daily publishing cap (1–${maxPPD()})`, { type: 'number', step: '1', value: String(defaultPPD()), hint: 'Current mix: up to 4 Reels, 1 Story, and a Carousel on Wednesday and Friday. Maximum 6 posts per day.' }) +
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
        ? 'Paste a Facebook Login token from Graph API Explorer. Cadence finds the Instagram account and linked Page. For Facebook Reels, grant pages_manage_posts as well as the Instagram publishing permissions. Leave the IDs blank for automatic discovery.'
        : '<b style="color:var(--danger)">This uses Instagram\'s internal API and breaches the Terms of Use.</b> The account can be restricted or permanently disabled. Everything that earns money here works on the official API instead.',
      graph
        ? field('access_token', 'Access token', { type: 'password', required: true,
            hint: 'Short-lived is fine — it gets exchanged for a long-lived one.' }) +
          field('username', 'Instagram username', { value: a.handle, required: true,
            hint: 'The account to connect here, exactly as it appears on Instagram.' }) +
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
                           { access_token: d.access_token, username: d.username });
        toast(`Connected${r.username ? ' @' + r.username : ''} — ${fmt(r.followers)} followers`);
        if (r.audio_note) toast(r.audio_note, r.audio_ok ? 'ok' : 'warn');
        if (a.facebook_crosspost && r.facebook_crosspost_ready === false) {
          toast('Instagram is connected, but Facebook cross-posting needs a linked Page and pages_manage_posts permission.', 'warn');
        }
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
    const facebookToggle = $('#s-facebook');
    if (facebookToggle) body.facebook_crosspost = facebookToggle.checked ? 1 : 0;
    const trial = $('#s-trial');
    if (trial) body.trial_rate = Math.max(0, Math.min(100, parseFloat(trial.value) || 0)) / 100;
    await act(() => API.patch(`/api/accounts/${S.accountId}`, body), 'Saved');
    await loadCore(); render();
  },

  delAccount() {
    const a = account();
    if (!a) return;
    confirmAct({
      title: `Delete @${a.handle}?`,
      what: [
        'The account, its saved Instagram credentials, its content library and everything the model has learned are removed.',
        'Every post belonging to it goes too, queued and published alike.',
        'Posts already on Instagram stay on Instagram; only the records here are deleted.',
        'This cannot be undone from the dashboard — only from a database backup.',
      ],
      confirmLabel: `Delete @${a.handle}`,
      danger: true,
      onConfirm: async () => {
        await act(() => API.del(`/api/accounts/${a.id}`), 'Deleted');
        S.accountId = null;
        await loadCore(); UI.go('overview');
      },
    });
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

  delLink(id) {
    confirmAct({
      title: 'Delete this link?',
      what: [
        'Anyone who already has the short link — in a caption, a DM or a bio — will get a 404.',
        'Clicks and sales already recorded against it are kept.',
      ],
      confirmLabel: 'Delete it',
      danger: true,
      onConfirm: async () => {
        await act(() => API.del(`/api/links/${id}`), 'Deleted');
        await UI.loadView();
      },
    });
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
  renderStatusbar();
  renderTabbar();
  renderHeader();
  const view = $('#view');
  const top = view.scrollTop;
  view.innerHTML = (V[S.view] || V.overview)();
  view.scrollTop = top;
}

async function loadCore() {
  try {
    // /api/system comes along on every refresh because two things that belong
    // on every view depend on it: the pace ceiling the slider and the settings
    // field must respect, and nothing else can supply it client-side.
    const [o, ev, sys] = await Promise.all([
      API.get('/api/overview'),
      API.get('/api/events?limit=60'),
      API.get('/api/system').catch(() => null),
    ]);
    S.overview = o;
    S.events = ev.events;
    if (sys) S.system = sys;
    if (!S.accountId || !o.accounts.some((a) => a.id === S.accountId)) {
      const saved = parseInt(localStorage.getItem('cadence.account') || '0', 10);
      S.accountId = o.accounts.some((a) => a.id === saved) ? saved : (o.accounts[0]?.id ?? null);
    }
    if (S.accountId) await loadBlog();
  } catch (e) {
    toast(e.message, 'err');
  }
}

// ── the blog alert ─────────────────────────────────────────────────────────
//
// The ingest job writes a `blog` event when the feed brings in something new.
// This reads it on every refresh and raises the alert once per post, keeping
// a high-water mark in localStorage so a post announces itself exactly once
// per browser rather than on every 30-second poll.
const BLOG_SEEN_KEY = 'cadence.blogSeen';

async function loadBlog() {
  try {
    const next = await API.get(`/api/accounts/${S.accountId}/blog/latest`);
    const was = S.blog?.article?.id ?? null;
    S.blog = next;
    const id = next?.article?.id ?? null;
    if (!id) return;
    let seen = 0;
    try { seen = parseInt(localStorage.getItem(BLOG_SEEN_KEY) || '0', 10) || 0; } catch (e) { seen = 0; }
    if (id > seen) {
      try { localStorage.setItem(BLOG_SEEN_KEY, String(id)); } catch (e) { /* private mode */ }
      // Only shout on a change we actually observed in this session; on the
      // first load the card already says it, and a toast on page open would
      // fire every time the owner signs in from a new browser.
      if (was !== null && was !== id) {
        toast(`New on the blog: ${next.article.title || 'a new post'}. The sticker link now points at it.`, 'ok');
      }
    }
  } catch (e) {
    /* the alert is not worth breaking a refresh over */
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

    if (['overview', 'brain', 'queue', 'analytics'].includes(S.view)) await UI.loadView();
    else render();
  }, 30000);
})();
