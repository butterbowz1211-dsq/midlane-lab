const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const state = { heroByNpc: {}, payload: null, timer: null, jobId: null, libraryLoaded: false, pollFailures: 0 };

const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const num = n => Number(n ?? 0).toLocaleString('en-US');
const fmtT = sec => { sec = Math.max(0, Math.round(sec)); return Math.floor(sec / 60) + ':' + String(sec % 60).padStart(2, '0'); };
const pct = (v, max) => (max > 0 ? Math.max(0.8, (v / max) * 100).toFixed(1) : '0');

function heroOf(npc) { return state.heroByNpc[npc] || null; }
function heroImg(npc) {
  const h = heroOf(npc);
  return h ? '/ui/assets/heroes/' + h.slug + '.png' : '';
}
function nick(npc) {
  const h = heroOf(npc);
  return h ? h.slug : String(npc || '').replace('npc_dota_hero_', '');
}
function prettyAbility(key, attackerNpc) {
  let k = key.replace(/^item_/, '');
  const n = nick(attackerNpc);
  if (k.startsWith(n + '_')) k = k.slice(n.length + 1);
  k = k.replace(/_/g, ' ').trim();
  return k.replace(/\b[a-z]/g, c => c.toUpperCase());
}

/* ---------- boot / tabs ---------- */
async function boot() {
  try {
    const heroes = await (await fetch('/api/heroes')).json();
    for (const h of heroes) state.heroByNpc[h.npc] = h;
    const options = heroes.map(h => '<option value="' + esc(h.npc) + '">' + esc(h.cn || h.name || h.slug) + '</option>').join('');
    for (const id of ['#radiantMid', '#direMid']) $(id).innerHTML += options;
  } catch (e) { /* 头像缺失不影响统计 */ }
  $('#searchForm').addEventListener('submit', e => { e.preventDefault(); analyze(); });
  $$('.tab').forEach(t => t.addEventListener('click', () => showTab(t.dataset.tab)));
  loadLibrary();
  const q = new URLSearchParams(location.search);
  if (q.get('tab') === 'library') showTab('library');
  if (q.get('report')) { $('#mid').value = q.get('report'); openReport(Number(q.get('report'))); }
  try {
    const current = await (await fetch('/api/current')).json();
    if (current.job_id) {
      state.jobId = current.job_id;
      $('#goBtn').disabled = true;
      $('#progress').classList.add('show');
      pollJob();
    }
  } catch (e) {}
}
function showTab(name) {
  $$('.tab').forEach(t => t.classList.toggle('active', t.dataset.tab === name));
  $$('.view').forEach(v => v.classList.toggle('active', v.id === 'view-' + name));
  if (name === 'library') loadLibrary(true);
}

/* ---------- analyze ---------- */
async function analyze() {
  const raw = $('#mid').value.trim();
  if (!/^\d{6,12}$/.test(raw)) return showError('比赛编号不对', '请输入纯数字的 Dota 2 比赛编号，例如 1234567890。');
  const mids = [$('#radiantMid').value, $('#direMid').value];
  if (mids.some(Boolean) && (!mids.every(Boolean) || mids[0] === mids[1])) return showError('中单选择不完整', '请为天辉和夜魇各选择一名不同的英雄，或全部留空自动识别。');
  hideError(); state.payload = null; $('#result').classList.remove('show');
  $('#goBtn').disabled = true;
  $('#progress').classList.add('show');
  $('#log').innerHTML = '';
  setProgress('正在连接 OpenDota…');
  try {
    const r = await fetch('/api/analyze', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ match_id: Number(raw), minutes: Number($('#minutes').value), fast: $('#fast').checked, mid: mids.every(Boolean) ? mids.join(',') : null }),
    });
    const data = await r.json();
    if (!r.ok && !(r.status === 409 && data.job_id)) throw new Error(data.error || '服务端拒绝了这个请求');
    state.jobId = data.job_id;
    pollJob();
  } catch (e) {
    $('#progress').classList.remove('show');
    $('#goBtn').disabled = false;
    showError('没能开始分析', e.message);
  }
}

function pollJob() {
  clearTimeout(state.timer);
  state.pollFailures = 0;
  const poll = async () => {
    let job;
    try {
      const response = await fetch('/api/job/' + state.jobId, { signal: AbortSignal.timeout(10000) });
      job = await response.json();
      if (!response.ok) throw new Error(job.error || '无法读取任务');
      state.pollFailures = 0;
    } catch (e) {
      if (++state.pollFailures < 5) {
        setProgress('连接中断，正在重试…');
        state.timer = setTimeout(poll, 1500);
        return;
      }
      $('#progress').classList.remove('show');
      $('#goBtn').disabled = false;
      return showError('连接中断', '无法获取分析进度。请刷新页面重连任务；若程序已退出，请重新打开。');
    }
    renderLog(job.lines || []);
    if (job.status === 'running') { setProgress(lastLine(job.lines) || '解析中…'); state.timer = setTimeout(poll, 700); return; }
    $('#goBtn').disabled = false;
    if (job.status === 'error') {
      $('#progress').classList.remove('show');
      const msg = job.error || '未知错误';
      const expired = /录像.*404/.test(msg);
      showError(expired ? '这场比赛的录像已经没了' : '分析失败',
        expired ? 'Valve 只保留约两周的录像，请换一场最近的比赛。\n\n原始信息：' + msg : msg);
      return;
    }
    $('#progress').classList.remove('show');
    if (job.payload) { state.payload = job.payload; renderResult(job.payload); loadLibrary(true); }
  };
  poll();
}

function lastLine(lines) { return lines && lines.length ? lines[lines.length - 1].replace(/^\[|\]$/g, '') : '解析中…'; }
function setProgress(t) { $('#progressText').textContent = t; }
function renderLog(lines) {
  const box = $('#log');
  box.innerHTML = lines.slice(-14).map(l => '<div>' + esc(l) + '</div>').join('');
  box.scrollTop = box.scrollHeight;
}
function showError(title, msg) {
  $('#error').innerHTML = '<b>' + esc(title) + '</b>' + esc(msg);
  $('#error').classList.add('show');
  $('#error').scrollIntoView({ behavior: 'smooth', block: 'center' });
}
function hideError() { $('#error').classList.remove('show'); }

/* ---------- render ---------- */
function renderResult(p, scroll = true) {
  state.payload = p;
  const mids = [...p.mids].sort((a, b) => (a.team === '天辉' ? 0 : 1) - (b.team === '天辉' ? 0 : 1));
  const A = mids[0], B = mids[1];
  if (!A || !B) return showError('解析结果不完整', '这场比赛没找到两名中单选手。');
  const rcA = p.right_click[A.hero + '->' + B.hero] || { hits: 0, damage: 0, avg: 0, max: 0 };
  const rcB = p.right_click[B.hero + '->' + A.hero] || { hits: 0, damage: 0, avg: 0, max: 0 };
  const net = rcA.damage - rcB.damage;
  const winTag = p.radiant_win ? '<span class="tag radiant">天辉胜</span>' : '<span class="tag dire">夜魇胜</span>';
  const date = p.start_time ? new Date(p.start_time * 1000) : null;
  const dateStr = date ? date.toLocaleDateString('zh-CN') : '';

  const html = []
  html.push('<div class="match-strip">');
  html.push('<span class="id">#' + p.match_id + '</span>');
  html.push('<span>' + fmtT(p.duration || 0) + '</span>' + winTag);
  if (dateStr) html.push('<span>' + dateStr + '</span>');
  html.push('<span class="sep"></span><span>统计窗口 0:00 – ' + p.minutes + ':00</span>');
  html.push('</div>');

  html.push('<div class="versus">');
  html.push(heroCard(A, B, rcA, 'radiant'));
  html.push('<div class="vs-col"><div class="vs-badge">VS</div>'
    + '<div class="vs-net ' + (net >= 0 ? 'pos' : 'neg') + '"><b>' + (net >= 0 ? '+' : '−') + num(Math.abs(net)) + '</b><span>伤害差</span></div></div>');
  html.push(heroCard(B, A, rcB, 'dire'));
  html.push('</div>');

  html.push('<div class="grid">');
  html.push(panel('每分钟平A命中', '命中的右键攻击，按分钟切开', chart(p, A, B)));
  html.push(panel('技能伤害', '两名中单互相造成的技能/法球伤害', skills(p, A, B)));
  html.push(panel('挨打来源', '除了对面中单，谁在打你', taken(p, A, B)));
  html.push(panel('击杀', '前 ' + p.minutes + ' 分钟与中单相关的英雄击杀', kills(p, A, B)));
  html.push(panel('恢复时间轴', '点的药有没有被打断 · 鼠标悬停看细节', timeline(p), 'wide'));
  html.push('</div>');

  html.push('<div class="actions">');
  html.push('<button class="btn" id="copyBtn">复制 Markdown</button>');
  html.push('<button class="btn" id="folderBtn">打开报告目录</button>');
  html.push('<button class="btn" id="againBtn">再分析一场</button>');
  html.push('</div>');

  const box = $('#result');
  box.innerHTML = html.join('');
  box.classList.add('show');
  $('#copyBtn').onclick = () => copyMd(p.match_id);
  $('#folderBtn').onclick = () => fetch('/api/open', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ what: 'reports' }) });
  $('#againBtn').onclick = () => { box.classList.remove('show'); $('#searchBox').style.display = ''; $('#mid').value = ''; $('#mid').focus(); window.scrollTo({ top: 0, behavior: 'smooth' }); };
  if (scroll) box.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

function heroCard(m, other, rc, side) {
  const units = (state.payload.damage_from_units || {})[m.hero] || { hits: 0, damage: 0, kinds: {} };
  const gank = (state.payload.damage_from_other_heroes || {})[m.hero] || { hits: 0, damage: 0, by: {} };
  return '<article class="hero-card ' + side + '">'
    + '<div class="banner"><img src="' + heroImg(m.npc) + '" alt="' + esc(m.hero) + '" onerror="this.style.opacity=0">'
    + '<div class="hero-meta"><span class="team">' + (side === 'radiant' ? '天辉 · RADIANT' : '夜魇 · DIRE') + '</span>'
    + '<div class="name-row"><h2>' + esc(m.hero) + '</h2><span class="slot">slot ' + m.slot + '</span></div></div></div>'
    + '<div class="hero-stats">'
    + '<div><b>' + rc.hits + '</b><span>平A 命中</span></div>'
    + '<div><b>' + num(rc.damage) + '</b><span>对线伤害</span></div>'
    + '<div><b>' + (rc.avg || 0) + '</b><span>每击均伤</span></div>'
    + '</div></article>';
}

function panel(title, sub, body, cls) {
  return '<section class="panel ' + (cls || '') + '"><h3>' + title + '</h3><p class="sub">' + sub + '</p>' + body + '</section>';
}

function chart(p, A, B) {
  const a = (p.per_minute_hits || {})[A.hero] || [];
  const b = (p.per_minute_hits || {})[B.hero] || [];
  const max = Math.max(1, ...a, ...b);
  let out = '<div class="chart-wrap"><div class="chart">';
  for (let i = 0; i < (p.minutes || 6); i++) {
    out += '<div class="bgroup">'
      + '<div class="bar radiant" title="' + esc(A.hero) + ' ' + (a[i] || 0) + ' 下" style="height:' + pct(a[i] || 0, max) + '%"></div>'
      + '<div class="bar dire" title="' + esc(B.hero) + ' ' + (b[i] || 0) + ' 下" style="height:' + pct(b[i] || 0, max) + '%"></div>'
      + '<span class="lbl">' + i + "'</span></div>";
  }
  out += '</div></div>';
  out += '<div class="legend"><span><i style="background:#7fbf5c"></i>' + esc(A.hero) + '</span>'
    + '<span><i style="background:#d9604f"></i>' + esc(B.hero) + '</span></div>';
  return out;
}

function skills(p, A, B) {
  const rows = Object.entries(p.skills || {}).map(([k, v]) => {
    const [pair, ability] = [k.slice(0, k.lastIndexOf(':')), k.slice(k.lastIndexOf(':') + 1)];
    const [src, dst] = pair.split('->');
    return { src, dst, ability, dmg: v.dmg || 0, hits: v.hits || 0 };
  });
  if (!rows.length) return '<div class="empty" style="padding:18px">这段时间没有技能命中</div>';
  const bySrc = {};
  rows.forEach(r => (bySrc[r.src] = bySrc[r.src] || []).push(r));
  let out = '';
  for (const [src, list] of Object.entries(bySrc)) {
    const side = src === A.hero ? 'radiant' : 'dire';
    const color = side === 'radiant' ? '#7fbf5c' : '#d9604f';
    const max = Math.max(...list.map(x => x.dmg));
    out += '<div style="margin:14px 0 4px;font-size:11.5px;letter-spacing:.1em;color:' + color + '">' + esc(src).toUpperCase() + '</div>';
    list.sort((x, y) => y.dmg - x.dmg).slice(0, 6).forEach(r => {
      out += '<div class="skill-row">'
        + '<div class="skill-name"><i style="background:' + color + '"></i><span>' + esc(prettyAbility(r.ability, (src === A.hero ? A.npc : B.npc))) + '</span></div>'
        + '<div class="skill-val">' + num(r.dmg) + '</div>'
        + '<div class="skill-track"><i style="width:' + pct(r.dmg, max) + '%;background:' + color + '"></i></div>'
        + '</div>';
    });
  }
  return out;
}

function taken(p, A, B) {
  const one = (m, side) => {
    const u = (p.damage_from_units || {})[m.hero] || { hits: 0, damage: 0, kinds: {} };
    const g = (p.damage_from_other_heroes || {})[m.hero] || { hits: 0, damage: 0, by: {} };
    const kinds = Object.entries(u.kinds || {}).sort((x, y) => y[1] - x[1]).map(([k, v]) => k + ' ' + v).join(' · ') || '无';
    const gankBy = Object.entries(g.by || {}).sort((x, y) => y[1] - x[1]).map(([k, v]) => k + ' ' + v).join(' · ') || '无';
    return '<div class="tcard"><div class="k">' + (side === 'radiant' ? '天辉' : '夜魇') + ' · 被小兵/塔</div>'
      + '<div class="v">' + num(u.damage) + '</div><div class="d">' + u.hits + ' 次 · ' + kinds + '</div></div>'
      + '<div class="tcard"><div class="k">' + (side === 'radiant' ? '天辉' : '夜魇') + ' · 被游走</div>'
      + '<div class="v">' + num(g.damage) + '</div><div class="d">' + g.hits + ' 次 · ' + gankBy + '</div></div>';
  };
  return '<div class="taken-grid">' + one(A, 'radiant') + one(B, 'dire') + '</div>';
}

function timeline(p) {
  const total = (p.minutes || 6) * 60;
  const all = (p.regen || []).filter(r => r.t <= total);
  if (!all.length) return '<div class="empty" style="padding:18px">这段时间没有喝药/吃树</div>';
  const KEY = ['item_clarity', 'item_flask', 'item_bottle'];
  const key = all.filter(r => KEY.includes(r.item));
  const other = all.filter(r => !KEY.includes(r.item));
  const mids = p.mids || [];
  const A = mids[0] || {};

  let out = '<div class="tl"><div class="tl-axis"></div>';
  for (let i = 1; i < (p.minutes || 6); i++) out += '<div class="tl-tick" style="left:' + (i / (p.minutes || 6) * 100) + '%"><span>' + i + "'</span></div>";
  const seq = { top: 0, bot: 0 };
  key.forEach(r => {
    const left = Math.min(98, Math.max(1.5, (r.t / total) * 100));
    const side = r.hero === A.hero ? 'top' : 'bot';
    const cls = (r.interrupted ? 'bad' : 'ok') + ' lvl' + (seq[side]++ % 2);
    const status = { complete: '持续时间完整', ended_early: '提前结束，原因未确认', unknown: '证据不足，无法确认' }[r.status] || '旧版报告，请重新分析确认';
    const tip = r.interrupted
      ? fmtT(r.t) + ' ' + r.cn + '：+' + Math.round(r.delay) + 's 疑似被 ' + r.by + ' 的 ' + r.dmg + ' 点伤害打断'
      : fmtT(r.t) + ' ' + r.cn + (r.window ? '（' + r.window.toFixed(1) + 's）' : '') + '：' + status;
    const cap = fmtT(r.t) + ' ' + r.cn + (r.interrupted ? ' ❌' : '');
    out += '<div class="ev ' + cls + ' ' + side + '" style="left:' + left + '%" title="' + esc(tip) + '">'
      + '<span class="cap">' + esc(cap) + '</span><span class="dot"></span></div>';
  });
  out += '</div>';

  const per = mids.map(m => {
    const mine = all.filter(r => r.hero === m.hero);
    const bad = mine.filter(r => r.interrupted).length;
    return '<span class="rsum">' + esc(m.hero) + ' 恢复 <b>' + mine.length + '</b> 次 · 疑似伤害打断 <b>' + bad + '</b> 次</span>';
  }).join('');
  const counts = {};
  other.forEach(r => { counts[r.cn] = (counts[r.cn] || 0) + 1; });
  const sum = Object.entries(counts).map(([k, v]) => '<span class="rsum">' + esc(k) + ' <b>×' + v + '</b> · 不会被打断</span>').join('');
  out += '<div class="recover-sum">' + per + '</div>';
  out += '<div class="legend"><span><i style="background:#c0392b"></i>疑似伤害打断</span>'
    + '<span><i style="background:#4b7f3a"></i>其他状态（悬停查看）</span></div>';
  if (sum) out += '<div class="recover-sum">' + sum + '</div>';
  return out;
}

function kills(p, A, B) {
  const ks = p.hero_kills || [];
  if (!ks.length) return '<div class="empty" style="padding:18px">前 ' + p.minutes + ' 分钟没有中单相关的英雄击杀</div>';
  return ks.map(k => '<div class="kill"><span class="t">' + fmtT(k.t) + '</span>'
    + '<span class="killer">' + esc(k.killer) + '</span><span style="color:#5d6675">击杀</span>'
    + '<span class="victim">' + esc(k.victim) + '</span>'
    + '<span class="note">' + (k.victim_is_mid ? '中单阵亡' : '') + (k.victim_is_mid && k.killer_is_mid ? ' · ' : '') + (k.killer_is_mid ? '中单击杀' : '') + '</span></div>').join('');
}

/* ---------- library ---------- */
async function loadLibrary(force) {
  const grid = $('#libGrid');
  if (state.libraryLoaded && !force) return;
  let items = [];
  try {
    const response = await fetch('/api/reports');
    if (!response.ok) throw new Error('服务暂时不可用');
    items = (await response.json()).items || [];
  } catch (e) {
    grid.innerHTML = '<div class="empty">报告库加载失败，请稍后重新打开报告库。</div>';
    state.libraryLoaded = false;
    return;
  }
  state.libraryLoaded = true;
  $('#libCount').textContent = items.length ? '共 ' + items.length + ' 份 · 点卡片直接打开' : '';
  $('#recentRow').innerHTML = items.slice(0, 4).map(it => {
    const ms = it.mids || []; const a = ms[0] || {}, b = ms[1] || {};
    return '<div class="chip" data-mid="' + it.match_id + '"><img src="' + heroImg(a.npc) + '" onerror="this.style.opacity=.15">'
      + esc(a.hero || '?') + ' vs ' + esc(b.hero || '?') + ' <span class="m">#' + it.match_id + '</span></div>';
  }).join('');
  $$('.chip', $('#recentRow')).forEach(c => c.onclick = () => openReport(Number(c.dataset.mid)));
  if (!items.length) { grid.innerHTML = '<div class="empty">还没有报告，先在上面分析一场。</div>'; return; }
  grid.innerHTML = items.map(it => {
    const ms = it.mids || [];
    const a = ms[0] || {}, b = ms[1] || {};
    const dt = it.mtime ? new Date(it.mtime * 1000).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '';
    return '<article class="lib-card" data-mid="' + it.match_id + '">'
      + '<div class="thumb"><img src="' + heroImg(a.npc) + '" onerror="this.style.opacity=0"><img src="' + heroImg(b.npc) + '" onerror="this.style.opacity=0"></div>'
      + '<div class="meta"><div class="id">#' + it.match_id + ' · ' + fmtT(it.duration || 0) + ' · ' + (it.radiant_win ? '天辉胜' : '夜魇胜') + '</div>'
      + '<div class="nm">' + esc(a.hero || '?') + ' <span style="color:#5d6675">vs</span> ' + esc(b.hero || '?') + '</div>'
      + '<div class="dt">' + dt + '</div></div></article>';
  }).join('');
  $$('.lib-card', grid).forEach(c => c.onclick = () => openReport(Number(c.dataset.mid)));
}

async function openReport(mid) {
  try {
    const r = await fetch('/api/report/' + mid);
    if (!r.ok) throw new Error('报告不存在');
    const p = await r.json();
    state.payload = p.payload;
    showTab('single');
    hideError();
    $('#searchBox').style.display = 'none';
    renderResult(p.payload, false);
    window.scrollTo({ top: 0 });
  } catch (e) { showError('打不开这份报告', e.message); }
}

async function copyMd(mid) {
  try {
    const r = await fetch('/api/markdown/' + mid);
    if (!r.ok) throw new Error('报告不存在或无法读取');
    const text = await r.text();
    await navigator.clipboard.writeText(text);
    const btn = $('#copyBtn'); const old = btn.textContent;
    btn.textContent = '已复制 ✓'; setTimeout(() => (btn.textContent = old), 1400);
  } catch (e) { showError('复制失败', '浏览器不允许访问剪贴板：' + e.message); }
}

/* 立即发送心跳；服务端在无任务且长时间无心跳时退出。 */
fetch('/api/ping').catch(() => {});
setInterval(() => fetch('/api/ping', { cache: 'no-store' }).catch(() => {}), 5000);

boot();
