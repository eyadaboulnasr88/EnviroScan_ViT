'use strict';
const $ = id => document.getElementById(id);
const el = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };
const LITTER = '#e5541b', GREEN = '#17493a';
const fmt = (v, d = 0) => v == null ? 'None yet' : v.toLocaleString('en', { maximumFractionDigits: d });
const clock = s => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;
const thumb = (sid, id) => `/api/sessions/${sid}/file/thumbs/${id}.jpg`;

async function api(url, opt) {
  let r;
  try { r = await fetch(url, opt); } catch { throw new Error('The ground station program is not answering. Check that it is still running.'); }
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : 'Please check the values and try again.');
  return d;
}
const post = (url, body) => api(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

/* ---------- map ---------- */
class SurveyMap {
  constructor(id) {
    this.map = L.map(id, { maxZoom: 23, zoomSnap: 0.5, attributionControl: true, preferCanvas: true });
    this.map.attributionControl.setPrefix(false);
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 23, maxNativeZoom: 19, opacity: .75, attribution: '© OpenStreetMap contributors' }).addTo(this.map);
    this.map.createPane('ground').style.zIndex = 250;
    this.path = L.polyline([], { color: GREEN, weight: 3, opacity: .9 }).addTo(this.map);
    this.hot = L.layerGroup(); this.route = L.layerGroup();
    this.dots = L.layerGroup().addTo(this.map);
    this.marks = new Map(); this.ground = null; this.follow = true;
    this.map.on('dragstart', () => this.follow = false);
    L.control.scale({ imperial: false }).addTo(this.map);
  }
  reset(start) {
    this.path.setLatLngs([]); this.dots.clearLayers(); this.hot.clearLayers(); this.route.clearLayers(); this.marks.clear();
    this.ground?.remove(); this.ground = null; this.drone?.remove(); this.drone = null; this.follow = true;
    this.map.setView([start.lat, start.lon], 21.5);
  }
  setGround(url, bounds, show = true) {
    if (!bounds) return;
    if (!this.ground) { this.ground = L.imageOverlay(url, bounds, { pane: 'ground' }); if (show) this.ground.addTo(this.map); return; }
    const img = new Image();                      // swap only once loaded, so the map never flickers
    img.onload = () => { this.ground?.setBounds(bounds); this.ground?.setUrl(url); };
    img.src = url;
  }
  fly(p) {
    if (!this.drone) {
      const svg = '<svg viewBox="-20 -20 40 40" width="40" height="40"><path d="M0-15 10 12 0 7-10 12Z" fill="#17493a" stroke="#fff" stroke-width="2.5" stroke-linejoin="round"/></svg>';
      this.drone = L.marker([p.lat, p.lon], { icon: L.divIcon({ className: 'drone', html: svg, iconSize: [40, 40], iconAnchor: [20, 20] }), zIndexOffset: 1000, interactive: false }).addTo(this.map);
    }
    this.drone.setLatLng([p.lat, p.lon]);
    this.drone.getElement().firstChild.style.transform = `rotate(${p.yaw}deg)`;
    this.path.addLatLng([p.lat, p.lon]);
    if (this.follow && !this.map.getBounds().pad(-.25).contains([p.lat, p.lon])) this.map.panTo([p.lat, p.lon]);
  }
  add(sid, f, pick) {
    const m = L.circleMarker([f.lat, f.lon], { radius: 5, color: '#fff', weight: 1.5, fillColor: LITTER, fillOpacity: 1 }).addTo(this.dots);
    m.bindPopup(() => el('div', {}, el('img', { src: thumb(sid, f.id), alt: '' }), el('strong', { textContent: `Find ${f.id}` }), el('br'),
      `About ${fmt(f.size_cm)} cm, ${fmt(f.conf * 100)}% confidence`));
    if (pick) m.on('click', () => pick(f.id));
    this.marks.set(f.id, m);
  }
}

/* ---------- figures ---------- */
function figures(box, s, photo) {
  const items = photo
    ? [['Pieces of litter', fmt(s.total), 'hero'], ['Average confidence', s.mean_conf ? fmt(s.mean_conf * 100) + '%' : 'None yet'], ['Largest piece', s.largest_cm ? fmt(s.largest_cm) + ' cm' : 'None yet'], ['Ground in view', fmt(s.area_m2, 1) + ' m²']]
    : [['Unique pieces of litter', fmt(s.total), 'hero'], ['Area covered', fmt(s.area_m2) + ' m²'], ['Pieces per 100 m²', fmt(s.per_100m2, 1)], ['Litter level', s.level || 'None yet'],
       ['Distance', fmt(s.distance_m, 1) + ' m'], ['Flight time', clock(s.seconds)], ['Average confidence', s.mean_conf ? fmt(s.mean_conf * 100) + '%' : 'None yet'], ['Largest piece', s.largest_cm ? fmt(s.largest_cm) + ' cm' : 'None yet']];
  if (box.children.length !== items.length) box.replaceChildren(...items.map(([l, , c]) => el('div', { className: 'fig ' + (c || '') }, el('b'), el('span', { textContent: l }))));
  items.forEach(([l, v], i) => { box.children[i].firstChild.textContent = v; box.children[i].lastChild.textContent = l; });
}

function card(sid, f, onPick, onReview) {
  const c = el('article', { className: 'find ' + f.status });
  c.dataset.id = f.id;
  c.append(el('button', { type: 'button', title: 'Show on map', onclick: () => onPick(f.id) }, el('img', { src: thumb(sid, f.id), alt: `Find ${f.id}`, loading: 'lazy' }),
    el('div', {}, el('strong', { textContent: `Find ${f.id}` }), el('br'), `${fmt(f.size_cm)} cm, ${fmt(f.conf * 100)}% sure`, ...(f.note ? [el('br'), f.note] : []))));
  if (onReview) {
    const b = (label, st) => { const x = el('button', { type: 'button', textContent: label, onclick: () => onReview(f, f.status === st ? 'new' : st) }); x.setAttribute('aria-pressed', f.status === st); return x; };
    c.append(el('div', { className: 'acts' }, b('Litter', 'confirmed'), b('Not litter', 'rejected')));
  }
  return c;
}

/* ---------- live ---------- */
let conf, liveMap, startMark, live = { phase: 'idle' }, shown = -1, groundAt = 0, last = null, flightId = null;
const ctx = $('video').getContext('2d');

function origin() {
  const n = id => Number($(id).value);
  return { lat: n('lat'), lon: n('lon'), heading: n('heading') };
}
function markStart() {
  const o = origin();
  if (Number.isFinite(o.lat) && Number.isFinite(o.lon)) startMark.setLatLng([o.lat, o.lon]);
}
async function pollDrones() {
  if (live.phase === 'live' || document.hidden || !$('live').classList.contains('on')) return;
  try {
    const s = await api('/api/state'), old = document.querySelector('[name=drone]:checked')?.value;
    $('found').textContent = s.drones.length ? 'Found on this network:' : 'Looking for a drone on this network';
    $('drones').replaceChildren(...s.drones.map((d, i) => {
      const r = el('input', { type: 'radio', name: 'drone', value: d.address });
      r.checked = old ? old === d.address : i === 0;
      return el('label', {}, r, `${d.name}, flight ${d.flight} (${d.address})`);
    }));
  } catch (e) { $('found').textContent = e.message; }
}
async function connect() {
  const address = $('address').value.trim() || document.querySelector('[name=drone]:checked')?.value;
  if (!address) { $('liveError').textContent = 'No drone found yet. Start the drone program on the other laptop, or type its address below.'; document.querySelector('details').open = true; return; }
  $('liveError').textContent = ''; $('go').disabled = true;
  try { await post('/api/live/connect', { address, model: $('model').value, origin: origin() }); }
  catch (e) { $('liveError').textContent = e.message; $('go').disabled = false; }
}
async function connectLocal() {
  $('liveError').textContent = ''; $('go').disabled = $('goLocal').disabled = true; $('goLocal').textContent = 'Starting the drone';
  try { await post('/api/live/local', { flight: $('flightPick').value, model: $('model').value, origin: origin() }); }
  catch (e) { $('liveError').textContent = e.message; $('go').disabled = $('goLocal').disabled = false; }
  $('goLocal').textContent = 'Use this laptop as the drone';
}
async function newFlight(id) {
  flightId = id; shown = -1; last = null;
  $('feed').replaceChildren(); $('liveFigures').replaceChildren();
  const d = await api(`/api/sessions/${id}`);     // also restores the picture after a page reload
  if (flightId !== id) return;
  liveMap.reset(d.origin); startMark.remove();
  liveMap.path.setLatLngs(d.path.map(p => [p[0], p[1]]));
  d.findings.filter(f => f.status !== 'rejected').forEach(found);
  figures($('liveFigures'), d.stats);
}
function found(f) {
  if (liveMap.marks.has(f.id)) return;
  liveMap.add(flightId, f);
  $('feed').prepend(card(flightId, f, id => { const m = liveMap.marks.get(id); liveMap.follow = false; liveMap.map.panTo(m.getLatLng()); m.openPopup(); }));
  while ($('feed').children.length > 14) $('feed').lastChild.remove();
}
function onState(s) {
  live = s;
  const flying = s.phase === 'live' || s.phase === 'reconnecting', busy = s.phase === 'connecting';
  $('connect').hidden = flying || s.phase === 'ended';
  $('go').disabled = $('goLocal').disabled = busy; $('go').textContent = busy ? (s.message || 'Connecting') : 'Live video';
  $('liveError').textContent = s.phase === 'error' ? s.message : '';
  $('hud').hidden = !flying; $('controls').hidden = !(flying || s.phase === 'ended');
  $('pause').hidden = $('stop').hidden = $('droneScreen').hidden = !flying;
  if (s.drone) $('droneScreen').href = `http://${s.drone}`;
  $('open').hidden = $('again').hidden = s.phase !== 'ended';
  $('phase').textContent = s.phase === 'reconnecting' ? 'Reconnecting' : 'Live';
  if (s.session) $('open').href = `#survey/${s.session}`;
  if (s.session && s.session !== flightId) newFlight(s.session).catch(e => $('liveError').textContent = e.message);
  if (s.phase === 'ended') { refreshGround(true); loadList(); }
}
async function refreshGround(force) {
  if (!flightId || (!force && Date.now() - groundAt < 1500)) return;
  groundAt = Date.now();
  const id = flightId;
  try { const d = await api(`/api/sessions/${id}`); if (id === flightId) liveMap.setGround(`/api/sessions/${id}/file/mosaic.png?v=${Date.now()}`, d.mosaic_bounds); } catch { /* next refresh retries */ }
}
async function onFrame(buf) {
  const n = new DataView(buf).getUint32(0), h = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, n)));
  if (flightId !== live.session) return;
  if (h.t < shown) return;
  shown = h.t; last = h;
  h.new.forEach(found); h.removed.forEach(id => { liveMap.marks.get(id)?.remove(); $('feed').querySelector(`[data-id="${id}"]`)?.remove(); }); liveMap.fly(h.pose); figures($('liveFigures'), h.stats); refreshGround();
  $('clock').textContent = `${clock(h.t)} of ${clock(h.duration)}`;
  $('speed').textContent = `${h.speed_mps.toFixed(1)} m/s`; $('alt').textContent = `${h.alt_m} m high`;
  $('flown').style.width = 100 * h.t / h.duration + '%';
  $('phase').textContent = h.facing_down ? 'Live' : 'Camera not facing down';
  const img = await createImageBitmap(new Blob([new Uint8Array(buf, 4 + n)], { type: 'image/jpeg' }));
  if (last !== h) return img.close();
  const c = ctx.canvas; if (c.width !== img.width) { c.width = img.width; c.height = img.height; }
  ctx.drawImage(img, 0, 0); img.close();
  ctx.font = '600 15px "Avenir Next","Segoe UI",sans-serif'; ctx.lineWidth = 2.5;
  for (const b of h.boxes) {
    const [x1, y1, x2, y2] = b.box, t = b.conf.toFixed(2), w = ctx.measureText(t).width + 8, y = Math.max(y1 - 19, 0);
    ctx.strokeStyle = LITTER; ctx.strokeRect(x1, y1, x2 - x1, y2 - y1);
    ctx.fillStyle = LITTER; ctx.fillRect(x1 - 1, y, w, 19); ctx.fillStyle = '#17120f'; ctx.fillText(t, x1 + 3, y + 14);
  }
}
function socket() {
  const w = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/live`);
  w.binaryType = 'arraybuffer';
  w.onmessage = e => typeof e.data === 'string' ? onState(JSON.parse(e.data)) : onFrame(e.data);
  w.onclose = () => setTimeout(socket, 1500);
}

/* ---------- charts ---------- */
const NS = 'http://www.w3.org/2000/svg';
const sv = (tag, a = {}, text) => { const e = document.createElementNS(NS, tag); for (const k in a) e.setAttribute(k, a[k]); if (text != null) e.textContent = text; return e; };
function tip(e, text) { const t = $('tip'); if (!text) { t.style.opacity = 0; return; } t.textContent = text; t.style.opacity = 1; const r = e.currentTarget.getBoundingClientRect(), x = e.clientX || r.left + r.width / 2, y = e.clientY || r.top; t.style.left = Math.min(x + 14, innerWidth - t.offsetWidth - 8) + 'px'; t.style.top = Math.max(y - 40, 8) + 'px'; }

function timeChart(box, d) {
  const W = Math.max(box.clientWidth, 300), H = 190, l = 38, r = 40, t = 12, b = 26;
  const kept = d.findings.filter(f => f.status !== 'rejected').map(f => f.t).sort((a, b) => a - b), end = Math.max(d.stats.seconds, 1);
  const secs = Array.from({ length: Math.floor(end) + 1 }, (_, i) => i); if (secs.at(-1) < end) secs.push(end);
  let k = 0; const pts = secs.map(s => { while (k < kept.length && kept[k] <= s) k++; return [s, k]; });
  const raw = Math.max(kept.length, 4) / 4, p = 10 ** Math.floor(Math.log10(raw)), step = Math.max(1, [1, 2, 5, 10].find(m => m * p >= raw) * p), top = step * Math.ceil(Math.max(kept.length, 1) / step);
  const X = s => l + (W - l - r) * s / end, Y = v => H - b - (H - t - b) * v / top;
  const s = sv('svg', { width: W, height: H, role: 'img', tabindex: 0, 'aria-label': `${kept.length} unique pieces found in ${Math.round(end)} seconds` });
  for (let v = 0; v <= top; v += step) s.append(sv('line', { x1: l, x2: W - r, y1: Y(v), y2: Y(v), stroke: '#d9dfd8' }), sv('text', { x: l - 8, y: Y(v) + 4, 'text-anchor': 'end' }, v));
  const xs = [5, 10, 15, 30, 60, 120, 300, 600].find(q => end / q <= 7) || 1200;
  for (let v = 0; v <= end; v += xs) s.append(sv('text', { x: X(v), y: H - 6, 'text-anchor': 'middle' }, clock(v)));
  const line = pts.map((q, i) => `${i ? 'L' : 'M'}${X(q[0]).toFixed(1)} ${Y(q[1]).toFixed(1)}`).join('');
  s.append(sv('path', { d: `${line}L${X(end)} ${Y(0)}L${l} ${Y(0)}Z`, fill: LITTER, opacity: .1 }), sv('path', { d: line, fill: 'none', stroke: LITTER, 'stroke-width': 2, 'stroke-linejoin': 'round' }),
    sv('circle', { cx: X(end), cy: Y(kept.length), r: 4.5, fill: LITTER, stroke: '#eef1ec', 'stroke-width': 2 }), sv('text', { x: X(end) + 9, y: Y(kept.length) + 4, class: 'v' }, kept.length));
  const hair = sv('line', { y1: t, y2: H - b, stroke: '#53635a', visibility: 'hidden' }); s.append(hair);
  let at = pts.length - 1;
  const show = (e, i) => { at = Math.min(Math.max(i, 0), pts.length - 1); const x = X(pts[at][0]); hair.setAttribute('x1', x); hair.setAttribute('x2', x); hair.setAttribute('visibility', 'visible'); tip(e, `${pts[at][1]} pieces after ${clock(pts[at][0])}`); };
  s.onpointermove = e => show(e, Math.round((e.clientX - s.getBoundingClientRect().left - l) / (W - l - r) * end));
  s.onkeydown = e => { if (e.key === 'ArrowLeft') show(e, at - 1); if (e.key === 'ArrowRight') show(e, at + 1); };
  s.onpointerleave = s.onblur = e => { hair.setAttribute('visibility', 'hidden'); tip(e); };
  box.replaceChildren(s);
}
function bars(box, rows, click) {
  if (!rows.length) return box.replaceChildren(el('p', { className: 'note', textContent: 'No litter found.' }));
  const W = Math.max(box.clientWidth, 300), rh = 32, l = 104, max = Math.max(...rows.map(r => r[1]), 1), s = sv('svg', { width: W, height: rows.length * rh });
  rows.forEach(([name, v, note], i) => {
    const y = i * rh + 7, w = (W - l - 50) * v / max, q = Math.min(4, w);
    const hit = sv('rect', { x: 0, y: i * rh, width: W, height: rh, fill: 'transparent', class: 'hit', tabindex: 0, 'aria-label': `${name}: ${v}` });
    if (click) { hit.style.cursor = 'pointer'; hit.onclick = () => click(i); hit.onkeydown = e => e.key === 'Enter' && click(i); }
    hit.onpointermove = hit.onfocus = e => tip(e, `${v} pieces, ${note}`); hit.onpointerleave = hit.onblur = e => tip(e);
    s.append(sv('text', { x: 0, y: y + 13 }, name), hit, sv('path', { class: 'bar', 'pointer-events': 'none', fill: LITTER, d: `M${l} ${y}h${w - q}q${q} 0 ${q} ${q}v${18 - 2 * q}q0 ${q} ${-q} ${q}h${q - w}Z` }), sv('text', { x: l + w + 8, y: y + 13, class: 'v', 'pointer-events': 'none' }, v));
  });
  box.replaceChildren(s);
}

/* ---------- dashboard ---------- */
let map2, cur = null, limit = 48;
const kept = () => cur.findings.filter(f => f.status !== 'rejected');
const toLatLng = (e, n) => { const o = cur.origin; return [o.lat + n / 111320, o.lon + e / (111320 * Math.cos(o.lat * Math.PI / 180))]; };

async function loadList(sel) {
  const list = await api('/api/sessions');
  const kind = { live: 'Flight', video: 'Video', photo: 'Photo' };
  $('pick').replaceChildren(...list.map(s => el('option', { value: s.id, textContent: `${kind[s.kind]} ${s.name}, ${new Date(s.created).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })}: ${s.total} pieces` })));
  if (sel) $('pick').value = sel; else if (cur) $('pick').value = cur.id;
  return list;
}
async function openSurvey(id) {
  const list = await loadList(id);
  id = id || cur?.id || list[0]?.id;
  $('empty').hidden = !!list.length; $('surveyBody').hidden = !list.length; document.querySelector('.surveybar').hidden = !list.length;
  if (!id || !list.length) return;
  cur = await api(`/api/sessions/${id}`); $('pick').value = id; limit = 48;
  const photo = cur.kind === 'photo';
  $('about').textContent = `Model ${cur.model}, ${cur.height_m} m high` + (cur.live ? ', still flying' : '');
  $('csv').href = `/api/sessions/${id}/export.csv`; $('geo').href = `/api/sessions/${id}/export.geojson`; $('geo').hidden = photo;
  $('media').href = `/api/sessions/${id}/file/annotated.${photo ? 'jpg' : 'mp4'}`; $('media').textContent = photo ? 'Annotated photo' : 'Annotated video';
  $('media').download = `enviroscan-${id}.${photo ? 'jpg' : 'mp4'}`; $('media').hidden = cur.live; $('del').disabled = cur.live;
  $('mapcol').hidden = $('timeFig').hidden = $('hotFig').hidden = photo; $('photo').hidden = !photo;
  if (photo) $('photo').src = $('media').href;
  else {
    map2 ??= new SurveyMap('map2');
    map2.map.invalidateSize(); map2.reset(cur.origin);
    map2.setGround(`/api/sessions/${id}/file/mosaic.png?v=${Date.now()}`, cur.mosaic_bounds, $('lGround').checked);
    map2.path.setLatLngs(cur.path.map(p => [p[0], p[1]]));
    if (cur.mosaic_bounds) map2.map.fitBounds(map2.path.getLatLngs().length > 1 ? map2.path.getBounds().pad(.15) : cur.mosaic_bounds);
    cur.findings.forEach(f => map2.add(id, f, pickFind));
  }
  draw();
}
function draw() {
  figures($('figures'), cur.stats, cur.kind === 'photo');
  bars($('chartSize'), Object.entries(cur.stats.sizes).map(([k, v]) => [k, v, k.toLowerCase()]));
  if (cur.kind !== 'photo') {
    timeChart($('chartTime'), cur);
    const top = cur.stats.hotspots.slice(0, 5);
    bars($('chartHot'), top.map((h, i) => [`Spot ${i + 1}`, h.count, 'select to see it on the map']), i => { const h = top[i]; $('lHot').checked = true; layers(); map2.map.flyTo(toLatLng(h.east + 1, h.north + 1), 22, { duration: .6 }); });
    for (const f of cur.findings) { const m = map2.marks.get(f.id); f.status === 'rejected' ? m.remove() : map2.dots.addLayer(m); }
    layers();
  }
  gallery();
}
function layers() {
  const on = (box, layer) => $(box).checked ? layer.addTo(map2.map) : layer.remove();
  if (map2.ground) on('lGround', map2.ground);
  map2.hot.clearLayers(); map2.route.clearLayers(); $('routeText').textContent = '';
  const hs = cur.stats.hotspots, max = hs[0]?.count || 1;
  hs.forEach(h => L.rectangle([toLatLng(h.east, h.north), toLatLng(h.east + h.size, h.north + h.size)], { stroke: false, fillColor: '#a83208', fillOpacity: .12 + .6 * h.count / max, interactive: false }).addTo(map2.hot));
  on('lHot', map2.hot);
  if ($('lRoute').checked && kept().length) {   // always walk to the nearest piece that is left
    const left = kept().slice(), way = [left.shift()]; let len = 0;
    while (left.length) { const p = way.at(-1); let bi = 0, bd = Infinity; left.forEach((f, i) => { const d = Math.hypot(f.east_m - p.east_m, f.north_m - p.north_m); if (d < bd) { bd = d; bi = i; } }); len += bd; way.push(left.splice(bi, 1)[0]); }
    L.polyline(way.map(f => [f.lat, f.lon]), { color: '#1d4f9c', weight: 3, dashArray: '6 5', interactive: false }).addTo(map2.route);
    $('routeText').textContent = `${fmt(len)} m to walk past every piece`;
  }
  on('lRoute', map2.route);
}
function gallery() {
  let fs = cur.findings.filter(f => $('filter').value === 'all' || f.status === $('filter').value);
  const by = { id: (a, b) => a.id - b.id, conf: (a, b) => a.conf - b.conf, size: (a, b) => b.size_cm - a.size_cm }[$('sort').value];
  fs = fs.slice().sort(by);
  $('gallery').replaceChildren(...(fs.length ? fs.slice(0, limit).map(f => card(cur.id, f, showOnMap, reviewFind)) : [el('p', { className: 'note', textContent: 'Nothing to show here.' })]));
  $('more').hidden = fs.length <= limit;
}
function showOnMap(id) {
  if (cur.kind === 'photo') return;
  const m = map2.marks.get(id); if (!map2.dots.hasLayer(m)) return;
  $('mapcol').scrollIntoView({ behavior: 'smooth', block: 'center' }); map2.map.setView(m.getLatLng(), 22); m.openPopup();
}
function pickFind(id) {
  document.querySelectorAll('.find.sel').forEach(x => x.classList.remove('sel'));
  $('gallery').querySelector(`[data-id="${id}"]`)?.classList.add('sel');
}
async function reviewFind(f, status) {
  try {
    cur.stats = await api(`/api/sessions/${cur.id}/findings/${f.id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ status }) });
    f.status = status; draw();
  } catch (e) { alert(e.message); }
}

/* ---------- upload ---------- */
async function sendFile(ev) {
  ev.preventDefault();
  const file = $('file').files[0]; if (!file) return;
  const fd = new FormData(); fd.append('file', file); fd.append('model', $('model').value); fd.append('height_m', $('height').value);
  if ($('lens').value === 'custom') fd.append('cm_px', $('cm').value); else fd.append('lens', $('lens').value);
  $('uploadError').textContent = ''; $('send').disabled = true; $('job').hidden = false; $('jobBar').style.width = 0; $('jobText').textContent = 'Uploading';
  try {
    const { job } = await api('/api/upload', { method: 'POST', body: fd });
    for (;;) {
      const j = await api(`/api/jobs/${job}`);
      $('jobBar').style.width = 100 * j.progress + '%';
      $('jobText').textContent = { waiting: 'Waiting for the previous file', preparing: 'Preparing the file and loading the model', analysing: `Finding litter: ${Math.round(100 * j.progress)}%`, done: 'Done' }[j.state] || '';
      if (j.state === 'failed') throw new Error(j.error);
      if (j.state === 'done') { if (j.warning) alert(j.warning); location.hash = `survey/${j.session}`; break; }
      await new Promise(r => setTimeout(r, 500));
    }
  } catch (e) { $('uploadError').textContent = e.message; }
  $('send').disabled = false; $('job').hidden = true;
}

/* ---------- pages ---------- */
function route() {
  const [name, id] = location.hash.slice(1).split('/'), page = ['live', 'upload', 'survey', 'phone'].includes(name) ? name : 'live';
  document.querySelectorAll('.view').forEach(v => v.classList.toggle('on', v.id === page));
  document.querySelectorAll('nav a').forEach(a => a.getAttribute('href') === '#' + page ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'));
  scrollTo(0, 0);
  if (page === 'live') liveMap.map.invalidateSize();
  if (page === 'survey') openSurvey(id).catch(e => { $('about').textContent = e.message; });
}
async function init() {
  conf = await api('/api/state');
  $('model').replaceChildren(...conf.models.map(m => el('option', { value: m.id, disabled: !m.available, textContent: m.name + (m.available ? '' : ' (no weights yet)') })));
  const def = conf.models.find(m => m.id === conf.default_model && m.available) || conf.models.find(m => m.available); if (def) $('model').value = def.id;
  $('lat').value = conf.start.lat; $('lon').value = conf.start.lon; $('heading').value = conf.start.heading; $('height').value = conf.height_m;
  liveMap = new SurveyMap('map'); liveMap.reset(conf.start);
  startMark = L.circleMarker([conf.start.lat, conf.start.lon], { radius: 9, color: '#fff', weight: 3, fillColor: GREEN, fillOpacity: 1 }).addTo(liveMap.map).bindTooltip('Start point');
  liveMap.map.on('click', e => { if ($('connect').hidden) return; $('lat').value = e.latlng.lat.toFixed(6); $('lon').value = e.latlng.lng.toFixed(6); markStart(); });
  $('lat').onchange = $('lon').onchange = markStart;
  $('flightPick').replaceChildren(...conf.flights.map(f => el('option', { value: f, textContent: f }))); $('flightWrap').hidden = conf.flights.length < 2;
  $('goLocal').onclick = connectLocal; $('go').onclick = connect; $('stop').onclick = () => post('/api/live/command', { cmd: 'stop' });
  $('pause').onclick = async () => { const p = $('pause').textContent === 'Pause'; await post('/api/live/command', { cmd: p ? 'pause' : 'resume' }); $('pause').textContent = p ? 'Resume' : 'Pause'; };
  $('again').onclick = () => { $('connect').hidden = false; $('controls').hidden = true; $('pause').textContent = 'Pause'; ctx.clearRect(0, 0, 9999, 9999); startMark.addTo(liveMap.map); };
  $('pick').onchange = () => location.hash = `survey/${$('pick').value}`;
  $('filter').onchange = $('sort').onchange = () => { limit = 48; gallery(); }; $('more').onclick = () => { limit += 96; gallery(); };
  $('lGround').onchange = $('lHot').onchange = $('lRoute').onchange = layers; $('print').onclick = () => { limit = 1e6; gallery(); print(); };
  $('del').onclick = async () => { if (!confirm('Delete this survey and its files? This cannot be undone.')) return; try { await api(`/api/sessions/${cur.id}`, { method: 'DELETE' }); cur = null; location.hash = 'survey'; await openSurvey(); } catch (e) { alert(e.message); } };
  $('uploadForm').onsubmit = sendFile; $('file').onchange = () => $('fileName').textContent = $('file').files[0]?.name || 'Choose a file or drop it here';
  $('lens').onchange = () => { const c = $('lens').value === 'custom'; $('cmWrap').hidden = !c; $('cm').required = c; };
  for (const e of ['dragenter', 'dragover']) $('drop').addEventListener(e, () => $('drop').classList.add('over'));
  for (const e of ['dragleave', 'drop']) $('drop').addEventListener(e, () => $('drop').classList.remove('over'));
  addEventListener('hashchange', route); addEventListener('resize', () => cur && $('survey').classList.contains('on') && draw());
  route(); socket(); pollDrones(); setInterval(pollDrones, 2000);
}
init().catch(e => { document.querySelector('main').textContent = e.message; });
