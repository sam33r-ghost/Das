// The parts of Das's demo films that every film shares: icons, the desktop,
// the Das and browser windows, the chat pieces, and the animation engine with
// its frame-steppable clock (?render). Loaded by das-in-motion.html and das-promo.html.

"use strict";
// =====================================================================
// ICONS
// =====================================================================
const S = (d, extra = "") =>
  `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" ${extra}>${d}</svg>`;
const SPARK = `<svg viewBox="0 0 24 24"><path fill="#fff" d="M12 2c.7 4.8 3 7.4 10 10-7 2.6-9.3 5.2-10 10-.7-4.8-3-7.4-10-10 7-2.6 9.3-5.2 10-10z"/></svg>`;
const I = {
  chat: S('<path d="M4.5 12a7.5 7.5 0 1 1 3.2 6.1L4 19.5l1.3-3.6A7.5 7.5 0 0 1 4.5 12z"/><path d="M9 11h6M9 14h3.5"/>'),
  skills: S('<path d="M9 4h4v2.2a1.6 1.6 0 0 0 3.2 0V4H20v5.8h-2.2a1.6 1.6 0 0 0 0 3.2H20V20h-6v-2.2a1.6 1.6 0 0 0-3.2 0V20H4v-7h2.2a1.6 1.6 0 0 0 0-3.2H4V4z"/>'),
  community: S('<circle cx="9" cy="8" r="3"/><path d="M3.5 19a5.5 5.5 0 0 1 11 0"/><circle cx="17" cy="9" r="2.4"/><path d="M15.5 14.2A4.5 4.5 0 0 1 21 18.5"/>'),
  teach: S('<path d="M2.5 9.5 12 5l9.5 4.5L12 14z"/><path d="M6.5 11.5v4.3c3 2.3 8 2.3 11 0v-4.3"/>'),
  models: S('<rect x="7" y="7" width="10" height="10" rx="2"/><path d="M10 3.5V7M14 3.5V7M10 17v3.5M14 17v3.5M3.5 10H7M3.5 14H7M17 10h3.5M17 14h3.5"/>'),
  settings: S('<circle cx="12" cy="12" r="3"/><path d="M12 3v2.5M12 18.5V21M3 12h2.5M18.5 12H21M5.6 5.6l1.8 1.8M16.6 16.6l1.8 1.8M5.6 18.4l1.8-1.8M16.6 7.4l1.8-1.8"/>'),
  speaker: S('<path d="M4 9.5h3.5L12 6v12l-4.5-3.5H4z"/><path d="M15.5 9.5a3.5 3.5 0 0 1 0 5M18 7a7 7 0 0 1 0 10"/>'),
  speakerLow: S('<path d="M4 9.5h3.5L12 6v12l-4.5-3.5H4z"/><path d="M15.5 9.5a3.5 3.5 0 0 1 0 5"/>'),
  plus: S('<path d="M12 5v14M5 12h14"/>'),
  mic: S('<rect x="9" y="3.5" width="6" height="11" rx="3"/><path d="M6 11.5a6 6 0 0 0 12 0M12 17.5V21"/>'),
  send: `<svg viewBox="0 0 24 24"><path fill="#fff" d="M3.6 11.2 19.5 4.1c.8-.3 1.5.4 1.2 1.2l-7.1 15.9c-.4.8-1.5.7-1.7-.1l-1.6-6.3-6.3-1.6c-.8-.2-.9-1.3-.1-1.7z"/></svg>`,
  screen: S('<rect x="3" y="4.5" width="18" height="12" rx="2"/><path d="M8.5 20h7M12 16.5V20"/>'),
  check: S('<path d="M5 12.5l4.5 4.5L19 7.5"/>', 'stroke-width="2"'),
  down: S('<path d="M6 9l6 6 6-6"/>'),
  right: S('<path d="M9 6l6 6-6 6"/>'),
  flow: S('<path d="M9 6a3 3 0 1 0-3 3h12a3 3 0 1 0-3-3v12a3 3 0 1 0 3-3H6a3 3 0 1 0 3 3z"/>'),
  save: S('<path d="M5 4h11l3 3v13H5z"/><path d="M8 4v5h7V4M8 20v-6h8v6"/>'),
  steps: S('<path d="M4 7h16M4 12h10M4 17h13"/>'),
  copy: S('<rect x="8.5" y="8.5" width="11.5" height="11.5" rx="2"/><path d="M15.5 8.5V5.5a1.5 1.5 0 0 0-1.5-1.5H5.5A1.5 1.5 0 0 0 4 5.5V14a1.5 1.5 0 0 0 1.5 1.5h3"/>'),
  bolt: S('<path d="M13 3 5.5 13.5H12L11 21l7.5-10.5H12z"/>'),
  bot: S('<rect x="5.5" y="8" width="13" height="10" rx="3"/><path d="M12 4.5V8M9.5 12.5v1M14.5 12.5v1"/>'),
  min: S('<path d="M5 12h14"/>'), max: S('<rect x="5" y="5" width="14" height="14" rx="1"/>'), close: S('<path d="M6 6l12 12M18 6 6 18"/>'),
  back: S('<path d="M15 6l-6 6 6 6"/>'), fwd: S('<path d="M9 6l6 6-6 6"/>'),
  reload: S('<path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3M19.5 4.5v4h-4"/>'),
  lock: S('<rect x="6" y="11" width="12" height="9" rx="2"/><path d="M9 11V8a3 3 0 0 1 6 0v3"/>'),
  search: S('<circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.3-4.3"/>'),
  menu: S('<path d="M4 7h16M4 12h16M4 17h16"/>'),
  bell: S('<path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15z"/><path d="M10 20.5a2 2 0 0 0 4 0"/>'),
  thumb: S('<path d="M7.5 11v9h-3v-9zM7.5 11l3.8-6.6a1.9 1.9 0 0 1 3.4 1.5l-.9 3.6h5.4a2 2 0 0 1 2 2.4l-1.3 6.3a2.2 2.2 0 0 1-2.1 1.8H7.5"/>'),
  share: S('<path d="M14 5l6 6-6 6M20 11H10a6 6 0 0 0-6 6"/>'),
  book: S('<path d="M5 4.5h11a2 2 0 0 1 2 2v13H7a2 2 0 0 1-2-2z"/><path d="M5 17.5a2 2 0 0 1 2-2h11"/>'),
  folderS: S('<path d="M3.5 7a1.5 1.5 0 0 1 1.5-1.5h4.5l2 2H19a1.5 1.5 0 0 1 1.5 1.5v8.5A1.5 1.5 0 0 1 19 19H5a1.5 1.5 0 0 1-1.5-1.5z"/>'),
  fileS: S('<path d="M6.5 3.5h8l4 4v13h-12z"/><path d="M14.5 3.5v4h4"/>'),
  tag: S('<path d="M3.5 12.5V4.5h8l9 9-8 8z"/><circle cx="8" cy="8.5" r="1.4"/>'),
  eye: S('<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/>'),
  fork: S('<circle cx="6.5" cy="5" r="2"/><circle cx="17.5" cy="5" r="2"/><circle cx="12" cy="19" r="2"/><path d="M6.5 7v1.5a3 3 0 0 0 3 3h5a3 3 0 0 0 3-3V7M12 11.5V17"/>'),
  star: S('<path d="M12 3.5l2.6 5.4 5.9.8-4.3 4.1 1 5.8-5.2-2.8-5.2 2.8 1-5.8-4.3-4.1 5.9-.8z"/>'),
  link: S('<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>'),
  clock: S('<circle cx="12" cy="12" r="8"/><path d="M12 7.5V12l3 2"/>'),
  play: `<svg viewBox="0 0 24 24"><path fill="#fff" d="M8 5.5v13l10.5-6.5z"/></svg>`,
  pause: `<svg viewBox="0 0 24 24"><path fill="#fff" d="M7 5h3.5v14H7zM13.5 5H17v14h-3.5z"/></svg>`,
  next: `<svg viewBox="0 0 24 24"><path fill="#fff" d="M6 6v12l8.5-6zM16 6h2v12h-2z"/></svg>`,
  wifi: S('<path d="M2.5 9a14 14 0 0 1 19 0M5.5 12.5a9.5 9.5 0 0 1 13 0M8.5 16a5 5 0 0 1 7 0"/><circle cx="12" cy="19" r=".6" fill="currentColor"/>'),
  battery: S('<rect x="2.5" y="7.5" width="17" height="9" rx="2"/><rect x="4.5" y="9.5" width="11" height="5" rx="1" fill="currentColor" stroke="none"/><path d="M21.5 10.5v3"/>'),
  up: S('<path d="M6 15l6-6 6 6"/>'),
};
const PENDING = '<span class="pend"></span>';

// =====================================================================
// DESKTOP ICONS
// =====================================================================
const PAGE = 'M11 4h17l10 10v29a2 2 0 0 1-2 2H11a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z';
function band(color, text){
  return `<rect x="5" y="25" width="25" height="12" rx="2" fill="${color}"/>
    <text x="17.5" y="34" text-anchor="middle" font-family="Segoe UI,Arial" font-size="7.5" font-weight="700" fill="#fff">${text}</text>`;
}
function fileIcon(kind){
  const base = `<path d="${PAGE}" fill="#F4F5F8"/><path d="M28 4v8a2 2 0 0 0 2 2h8" fill="#D5D9E2"/>`;
  const lines = `<path d="M14 20h18M14 24h18M14 28h12" stroke="#C3C8D3" stroke-width="1.6" stroke-linecap="round"/>`;
  const glyph = {
    img: `<rect x="12" y="17" width="23" height="20" rx="2" fill="url(#gSky)"/><path d="M12 33l7-8 5 5 3-3 8 9v1a2 2 0 0 1-2 2H14a2 2 0 0 1-2-2z" fill="#3C9A5F"/><circle cx="29" cy="22" r="2.3" fill="#FFE07A"/>`,
    pdf: lines + band("#E5484D", "PDF"),
    doc: lines + band("#2F6FE4", "DOCX"),
    xls: lines + band("#1E9E57", "XLSX"),
    ppt: lines + band("#E2672A", "PPTX"),
    txt: `<path d="M14 18h18M14 22h18M14 26h18M14 30h14M14 34h16" stroke="#B6BCC8" stroke-width="1.6" stroke-linecap="round"/>`,
    vid: `<rect x="12" y="18" width="23" height="18" rx="3" fill="#2B2F3D"/><path d="M21 22.5v9l7.5-4.5z" fill="#B9A9FF"/>`,
    aud: `<path d="M27 17v13.2a3.6 3.6 0 1 1-2-3.2V20l-7 1.6v10.6a3.6 3.6 0 1 1-2-3.2V19z" fill="#EE5B8A"/>`,
    zip: `<path d="M22 4h4v4h-4zM18 8h4v4h-4zM22 12h4v4h-4zM18 16h4v4h-4z" fill="#C49A2C"/><rect x="17" y="21" width="10" height="9" rx="2" fill="#C49A2C"/><rect x="20" y="24" width="4" height="3" rx="1" fill="#F4F5F8"/>`,
  }[kind];
  return `<svg viewBox="0 0 48 48">${base}${glyph}</svg>`;
}
function folderIcon(){
  return `<svg viewBox="0 0 48 48"><path d="M4 12a3 3 0 0 1 3-3h11l4 4h19a3 3 0 0 1 3 3v22a3 3 0 0 1-3 3H7a3 3 0 0 1-3-3z" fill="#E3A23A"/>
    <path d="M4 18.5a3 3 0 0 1 3-3h34a3 3 0 0 1 3 3V38a3 3 0 0 1-3 3H7a3 3 0 0 1-3-3z" fill="url(#gFolder)"/></svg>`;
}
const ARROW = `<rect x="4" y="30" width="14" height="14" rx="2.5" fill="#fff"/><path d="M8 40l6-6M10 34h4v4" stroke="#2F6FE4" stroke-width="1.8" fill="none" stroke-linecap="round" stroke-linejoin="round"/>`;
function appIcon(kind){
  const t = {
    brave: `<rect x="7" y="5" width="34" height="34" rx="9" fill="#F25A2C"/><path d="M24 11l9 3-1.5 13L24 34l-7.5-7L15 14z" fill="#fff" opacity=".95"/>`,
    spotify: `<rect x="7" y="5" width="34" height="34" rx="9" fill="#1DB954"/><path d="M28 13v13.5a3.6 3.6 0 1 1-2.2-3.3V16.5l-7 1.6v10.6a3.6 3.6 0 1 1-2.2-3.3V15.5z" fill="#0B1F12"/>`,
    discord: `<rect x="7" y="5" width="34" height="34" rx="9" fill="#5865F2"/><path d="M15 15.5c5.5-2.5 12.5-2.5 18 0 1.5 4 2 8.5 1.5 12.5-2 1.8-4.5 3-6.5 3l-1.5-2.5h-5L20 31c-2 0-4.5-1.2-6.5-3-.5-4 0-8.5 1.5-12.5z" fill="#fff"/><circle cx="20" cy="23" r="1.9" fill="#5865F2"/><circle cx="28" cy="23" r="1.9" fill="#5865F2"/>`,
    pycharm: `<rect x="7" y="5" width="34" height="34" rx="9" fill="#21D789"/><rect x="13" y="11" width="22" height="22" rx="2" fill="#0B0D11"/><text x="16" y="25" font-family="Segoe UI,Arial" font-size="9" font-weight="800" fill="#fff">PC</text><path d="M16 29h7" stroke="#fff" stroke-width="1.6"/>`,
    bin: `<path d="M15 13h18l-2 25a2 2 0 0 1-2 2H19a2 2 0 0 1-2-2z" fill="rgba(220,235,255,.55)" stroke="rgba(255,255,255,.85)" stroke-width="1.3"/><path d="M13 13h22" stroke="#fff" stroke-width="1.6" stroke-linecap="round"/><path d="M20 18v17M24 18v17M28 18v17" stroke="rgba(255,255,255,.7)" stroke-width="1.2"/>`,
  }[kind];
  return `<svg viewBox="0 0 48 48">${t}${kind === "bin" ? "" : ARROW}</svg>`;
}

// What is on the desktop. `cat` is the folder organise_folder moves it into
// (plugins/files/plugin.py _CATEGORIES); shortcuts match no category.
const ITEMS = [
  {n:"Recycle Bin", k:"app:bin", x:8, y:8},
  {n:"Brave", k:"app:brave", x:142, y:24},
  {n:"beat-idea.mp3", k:"aud", x:262, y:14, cat:"Audio"},
  {n:"IMG_4471.jpg", k:"img", x:386, y:58, cat:"Images"},
  {n:"Resume_2026.pdf", k:"pdf", x:516, y:16, cat:"Documents"},
  {n:"drivers.rar", k:"zip", x:620, y:118, cat:"Archives"},
  {n:"Discord", k:"app:discord", x:770, y:8},
  {n:"invoice_0932.pdf", k:"pdf", x:920, y:16, cat:"Documents"},
  {n:"logo-final-v3.png", k:"img", x:1068, y:6, cat:"Images"},
  {n:"Screenshot 2026-10-02 214455.png", k:"img", x:1222, y:14, cat:"Images"},
  {n:"holiday-goa.jpg", k:"img", x:150, y:470, cat:"Images"},
  {n:"notes.txt", k:"txt", x:176, y:196, cat:"Documents"},
  {n:"trip-video.mp4", k:"vid", x:330, y:232, cat:"Video"},
  {n:"budget.xlsx", k:"xls", x:492, y:206, cat:"Documents"},
  {n:"Spotify", k:"app:spotify", x:96, y:344},
  {n:"slides-final (2).pptx", k:"ppt", x:254, y:388, cat:"Documents"},
  {n:"project-backup.zip", k:"zip", x:430, y:356, cat:"Archives"},
  {n:"voice memo.m4a", k:"aud", x:592, y:420, cat:"Audio"},
  {n:"Assignment 4.docx", k:"doc", x:52, y:640, cat:"Documents"},
  {n:"screen-recording.mov", k:"vid", x:880, y:704, cat:"Video"},
  {n:"PyCharm", k:"app:pycharm", x:1250, y:694},
];
const FOLDERS = ["Archives", "Audio", "Documents", "Images", "Video"];
// Sorted by name the way Windows lays a desktop out: Recycle Bin, folders, then the rest.
const TIDY = ["Recycle Bin", ...FOLDERS, "Brave", "Discord", "PyCharm", "Spotify"];
const cell = i => ({x: 8 + Math.floor(i / 8) * 84, y: 8 + (i % 8) * 96});

function iconSVG(k){
  if (k === "folder") return folderIcon();
  if (k.startsWith("app:")) return appIcon(k.slice(4));
  return fileIcon(k);
}

// =====================================================================
// ENGINE
// =====================================================================
const Q = new URLSearchParams(location.search);
const SPEED = Math.max(0.1, Number(Q.get("speed")) || 1);
const RM = matchMedia("(prefers-reduced-motion: reduce)").matches;
const E = {
  out: "cubic-bezier(.22,1,.36,1)",
  inOut: "cubic-bezier(.65,0,.35,1)",
  gentle: "cubic-bezier(.45,0,.2,1)",
  in: "cubic-bezier(.55,0,1,.45)",
  spring: "cubic-bezier(.34,1.36,.64,1)",
};
const stage = document.getElementById("stage");
const camera = document.getElementById("camera");
const live = new Set();
let RUN = 0;
class Cancelled extends Error {}

function h(html){ const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; }
const T = p => `translate(${p.x}px,${p.y}px) scale(${p.s})`;

// In render mode nothing moves on its own: every animation is paused and
// window.__advance(ms) steps one clock for timers, animations and CSS loops alike.
const RENDER = Q.has("render");
const clock = {now: 0, timers: [], anims: new Set()};
function later(ms, fn){
  if (!RENDER) return setTimeout(fn, ms);
  clock.timers.push({at: clock.now + ms, fn});
}
function syncClock(){
  for (const x of clock.anims) x.a.currentTime = Math.min(clock.now - x.start, x.end - x.start);
  for (const a of document.getAnimations()) if (a instanceof CSSAnimation){ a.pause(); a.currentTime = clock.now; }
}
window.__advance = async ms => {
  const target = clock.now + ms;
  for (let guard = 0; guard < 5000; guard++){
    let next = Infinity, item = null;
    for (const t of clock.timers) if (t.at < next){ next = t.at; item = t; }
    for (const x of clock.anims) if (x.end < next){ next = x.end; item = x; }
    if (next > target) break;
    clock.now = Math.max(clock.now, next);
    syncClock();
    if (item.fn){ clock.timers.splice(clock.timers.indexOf(item), 1); item.fn(); }
    else { clock.anims.delete(item); item.done(); }
    await new Promise(res => setTimeout(res, 0));
  }
  clock.now = target;
  syncClock();
};

function anim(el, frames, dur, ease = E.out, delay = 0){
  const d = RM ? 0 : dur / SPEED, dl = RM ? 0 : delay / SPEED;
  const a = el.animate(frames, {duration: d, delay: dl, easing: ease, fill: "both"});
  live.add(a);
  const commit = () => {
    const last = frames[frames.length - 1];
    for (const k in last) if (k !== "offset" && k !== "easing") el.style[k] = last[k];
    a.cancel(); live.delete(a);
  };
  if (RENDER){
    a.pause(); a.currentTime = 0;
    return new Promise(res => clock.anims.add({a, start: clock.now, end: clock.now + d + dl, done: () => { commit(); res(); }}));
  }
  return a.finished.then(commit).catch(() => {});
}
const fadeIn = (el, dur = 420, delay = 0, dy = 8) =>
  anim(el, [{opacity: 0, transform: `translateY(${dy}px) scale(.985)`}, {opacity: 1, transform: "none"}], dur, E.out, delay);
const fadeOut = (el, dur = 260) => anim(el, [{opacity: 1}, {opacity: 0}], dur, E.in);

let cam = {x: 0, y: 0, s: 1};
function setCam(p){ cam = {...p}; camera.style.transform = T(cam); }
function camTo(p, dur, ease = E.inOut){
  const from = T(cam); cam = clamp(p);
  return anim(camera, [{transform: from}, {transform: T(cam)}], dur, ease);
}
function clamp(p){
  const minX = 1600 - 1600 * p.s, minY = 900 - 900 * p.s;
  return {s: p.s, x: Math.min(0, Math.max(minX, p.x)), y: Math.min(0, Math.max(minY, p.y))};
}
// Where an element sits in the world, measured while the camera is still.
function worldRect(el){
  const r = el.getBoundingClientRect(), c = camera.getBoundingClientRect();
  const k = c.width / 1600;
  return {x: (r.left - c.left) / k, y: (r.top - c.top) / k, w: r.width / k, h: r.height / k};
}
function localRect(el, box){
  const r = el.getBoundingClientRect(), b = box.getBoundingClientRect();
  const k = b.width / box.offsetWidth;
  return {x: (r.left - b.left) / k, y: (r.top - b.top) / k, w: r.width / k, h: r.height / k};
}
function focusOn(el, s, dur, ease = E.inOut, nudge = {x: 0, y: 0}){
  const r = worldRect(el);
  return camTo({s, x: 800 - (r.x + r.w / 2 + nudge.x) * s, y: 450 - (r.y + r.h / 2 + nudge.y) * s}, dur, ease);
}
const home = (dur = 1300) => camTo({x: 0, y: 0, s: 1}, dur);

function ctxFor(id){
  return {
    wait: ms => new Promise((res, rej) =>
      later((RM ? ms * 0.6 : ms) / SPEED, () => id === RUN ? res() : rej(new Cancelled()))),
  };
}

// =====================================================================
// THE WORLD: desktop, windows
// =====================================================================
function buildDesktop(tidy){
  const d = h(`<div class="desktop"><div class="icons"></div>
    <div class="taskbar">
      <div class="tb-mid">
        <div class="tb-i"><svg viewBox="0 0 24 24"><rect x="3" y="3" width="8.4" height="8.4" rx="1.4" fill="url(#gStart)"/><rect x="12.6" y="3" width="8.4" height="8.4" rx="1.4" fill="url(#gStart)"/><rect x="3" y="12.6" width="8.4" height="8.4" rx="1.4" fill="url(#gStart)"/><rect x="12.6" y="12.6" width="8.4" height="8.4" rx="1.4" fill="url(#gStart)"/></svg></div>
        <div class="tb-i" style="color:#E8EAF0">${I.search}</div>
        <div class="tb-i"><svg viewBox="0 0 48 48">${folderIcon().replace(/<\/?svg[^>]*>/g, "")}</svg></div>
        <div class="tb-i run" data-app="browser"><svg viewBox="0 0 48 48"><rect x="6" y="6" width="36" height="36" rx="10" fill="#F25A2C"/><path d="M24 12l9 3-1.5 13L24 35l-7.5-7L15 15z" fill="#fff"/></svg></div>
        <div class="tb-i run" data-app="das"><svg viewBox="0 0 48 48"><rect x="6" y="6" width="36" height="36" rx="10" fill="url(#gDas)"/><path fill="#fff" d="M24 12c.8 5.6 3.4 8.6 11.5 12-8.1 3.4-10.7 6.4-11.5 12-.8-5.6-3.4-8.6-11.5-12 8.1-3.4 10.7-6.4 11.5-12z"/></svg></div>
        <div class="tb-i run" data-app="spotify"><svg viewBox="0 0 48 48"><rect x="6" y="6" width="36" height="36" rx="10" fill="#1DB954"/><path d="M28 14v13.5a3.6 3.6 0 1 1-2.2-3.3V17.5l-7 1.6v10.6a3.6 3.6 0 1 1-2.2-3.3V16.5z" fill="#0B1F12"/></svg></div>
      </div>
      <div class="tray"><span>${I.up}</span>${I.wifi}<span class="tray-vol">${I.speaker}</span>${I.battery}
        <div class="clock">8:14 PM<br>12-10-2026</div></div>
    </div></div>`);
  const layer = d.querySelector(".icons");
  const icons = {};
  const add = (name, kind, x, y, extra = {}) => {
    const el = h(`<div class="dicon">${iconSVG(kind)}<span>${name}</span></div>`);
    el.style.left = x + "px"; el.style.top = y + "px";
    layer.append(el);
    icons[name] = {el, x, y, ...extra};
    return icons[name];
  };
  if (tidy){
    TIDY.forEach((name, i) => {
      const item = ITEMS.find(it => it.n === name);
      const p = cell(i);
      add(name, item ? item.k : "folder", p.x, p.y);
    });
  } else {
    ITEMS.forEach(it => add(it.n, it.k, it.x, it.y, {cat: it.cat}));
  }
  // Nothing in the taskbar is running until a window opens.
  d.querySelectorAll(".tb-i.run").forEach(t => t.style.visibility = t.dataset.app === "spotify" ? "hidden" : "hidden");
  return {el: d, layer, icons, add};
}
function showRunning(desk, app, on = true){
  const t = desk.el.querySelector(`.tb-i[data-app="${app}"]`);
  if (!t) return;
  t.style.visibility = "visible";
  desk.el.querySelectorAll(".tb-i.run").forEach(x => x.classList.toggle("on", x === t && on));
  anim(t, [{opacity: 0, transform: "translateY(6px)"}, {opacity: 1, transform: "none"}], 380);
}

const DAS_AT = {x: 712, y: 118, s: 0.62};
const BROWSER_AT = {x: 188, y: 150, s: 0.5};

function buildDas(){
  const el = h(`<div class="win das"><div class="frame">
    <div class="tbar"><span class="mini-logo">${SPARK}</span><span>Das</span>
      <div class="caps"><i>${I.min}</i><i>${I.max}</i><i>${I.close}</i></div></div>
    <div class="app">
      <aside class="side">
        <div class="brand"><div class="logo">${SPARK}</div><div><b>Das</b><small>your PC, on command</small></div></div>
        <div class="nav">
          <a class="on">${I.chat}<span>Chat</span></a>
          <a>${I.skills}<span>Skills</span><em>1</em></a>
          <a>${I.community}<span>Community</span></a>
          <a>${I.teach}<span>Teach</span></a>
          <a>${I.models}<span>Models</span></a>
          <a>${I.settings}<span>Settings</span></a>
        </div>
        <div class="foot"><div><i class="dot"></i>Brain: Ollama · qwen3.5:9b</div><div>Voice: Kokoro (natural, on this P…</div><div>Hold CTRL+B to talk</div></div>
      </aside>
      <div class="main">
        <div class="head"><b>Chat</b><div class="pill">${I.bot}<span>Ollama · qwen3.5:9b</span><span class="dn">${I.down}</span></div>
          <div class="grow"></div><span class="badge success state">Ready</span><div class="sq">${I.speaker}</div><div class="plusb">${I.plus}</div></div>
        <div class="chat"><div class="col">
          <div class="empty">
            <div class="logo">${SPARK}</div>
            <h2>Good evening, Sameer</h2>
            <p>Ask me to do something on your PC, or to learn something new.</p>
            <div class="sugg">
              <div>${I.bolt}<b>Open and control apps</b><small>Open Notepad and type a shopping list</small></div>
              <div>${I.screen}<b>Look at my screen</b><small>What does this error mean?</small></div>
              <div>${I.speaker}<b>Play something</b><small>Play Loser by Tame Impala</small></div>
              <div>${I.teach}<b>Learn a new skill</b><small>Teach yourself to rename my screenshots</small></div>
            </div>
          </div>
          <div class="msgs"></div>
        </div></div>
        <div class="composer">
          <div class="input"><span class="typed"></span><span class="caret"></span><span class="ph">Ask me to do something…</span></div>
          <div class="crow">${I.screen}<span>Enter to send · Shift+Enter for a new line · hold CTRL+B to talk</span><div class="grow"></div>${I.mic}<div class="send">${I.send}</div></div>
        </div>
      </div>
    </div></div></div>`);
  const q = s => el.querySelector(s);
  return {el, frame: q(".frame"), q};
}

function buildBrowser(){
  const el = h(`<div class="win browser"><div class="frame">
    <div class="btabs"><div class="btab"><i class="fav"></i><span class="bt">New tab</span><span class="x">×</span></div>
      <span class="bplus">${I.plus}</span><div class="caps"><i>${I.min}</i><i>${I.max}</i><i>${I.close}</i></div></div>
    <div class="bbar"><i>${I.back}</i><i>${I.fwd}</i><i>${I.reload}</i>
      <div class="url">${I.lock}<span class="ut"></span></div></div>
    <div class="bpage"><div class="lbar"></div></div>
  </div></div>`);
  const q = s => el.querySelector(s);
  return {el, frame: q(".frame"), page: q(".bpage"), q};
}

openWin.top = 1;
function place(win, p){ win.at = {...p}; win.el.style.transform = T(p); }
function openWin(win, dur = 560){
  win.el.style.zIndex = ++openWin.top;   // the window opened last is in front
  return anim(win.frame, [{opacity: 0, transform: "translateY(14px) scale(.965)"}, {opacity: 1, transform: "none"}], dur, E.out);
}

// =====================================================================
// DAS'S CHAT, PIECE BY PIECE
// =====================================================================
function setState(das, text, tone){
  const b = das.q(".state");
  b.className = `badge ${tone} state`;
  b.textContent = text;
}
async function typeInto(ctx, das, text, cps = 34){
  const typed = das.q(".typed"), ph = das.q(".ph");
  ph.style.display = "none";
  if (RM){ typed.textContent = text; return; }
  for (const ch of text){
    typed.textContent += ch;
    await ctx.wait((1000 / cps) * (ch === " " ? 0.7 : 0.75 + Math.random() * 0.55));
  }
}
async function send(ctx, das){
  const typed = das.q(".typed"), text = typed.textContent;
  const btn = das.q(".send");
  anim(btn, [{transform: "scale(1)"}, {transform: "scale(.9)"}, {transform: "scale(1)"}], 260, E.gentle);
  const empty = das.q(".empty");
  if (empty && empty.style.display !== "none"){
    await anim(empty, [{opacity: 1, transform: "none"}, {opacity: 0, transform: "translateY(-10px) scale(.99)"}], 280, E.in);
    empty.style.display = "none";
  }
  const bubble = h(`<div class="ub"></div>`);
  bubble.textContent = text;
  das.q(".msgs").append(bubble);
  // The sentence travels from the box it was typed in to the conversation.
  const from = localRect(das.q(".input"), das.frame), to = localRect(bubble, das.frame);
  typed.textContent = "";
  das.q(".ph").style.display = "";
  await anim(bubble, [
    {opacity: .2, transform: `translate(${from.x - to.x + 4}px,${from.y - to.y - 8}px)`},
    {opacity: 1, transform: "none"}], 620, E.out);
}
function botMessage(das, status){
  const m = h(`<div class="bm"><div class="logo av">${SPARK}</div><div class="bcol">
      <div class="bh"><b>Das</b><span class="meta"></span><span class="cp">${I.copy}</span></div>
      <div class="think"><span class="spin"></span><span class="st"></span></div>
      <div class="reply" style="display:none"></div></div></div>`);
  m.querySelector(".st").textContent = status;
  das.q(".msgs").append(m);
  fadeIn(m, 420);
  const q = s => m.querySelector(s);
  return {el: m, q,
    status: t => q(".st").textContent = t,
    insert: node => q(".bcol").insertBefore(node, q(".think")),
  };
}
async function finishMessage(msg, text, meta){
  await fadeOut(msg.q(".think"), 200);
  msg.q(".think").style.display = "none";
  msg.q(".meta").textContent = meta;
  fadeIn(msg.q(".meta"), 400, 0, 0);
  const r = msg.q(".reply");
  r.textContent = text; r.style.display = "";
  await fadeIn(r, 520, 80, 6);
}

function taskCard(goal){
  const c = h(`<div class="task">
    <div class="thead">${I.flow}<b>Multi-step task</b><span class="grow"></span><span class="badge accent">Planning</span></div>
    <div class="tgoal"></div><div class="tplan"></div><div class="tsteps"></div>
    <div class="tfoot"><span class="btn2" style="display:none">${I.save}Save as a skill</span></div></div>`);
  c.querySelector(".tgoal").textContent = goal;
  const q = s => c.querySelector(s);
  const rows = [];
  return {el: c, q, rows,
    badge(text, tone){ const b = q(".badge"); b.className = `badge ${tone}`; b.textContent = text;
      anim(b, [{transform: "scale(.92)", opacity: .4}, {transform: "none", opacity: 1}], 320, E.out); },
    async plan(by, steps){
      const p = q(".tplan"); p.textContent = by; fadeIn(p, 380, 0, 4);
      steps.forEach((goal, i) => {
        const r = h(`<div class="srow"><span class="sicon">${PENDING}</span><span class="snum">${i + 1}</span>
          <span class="sgoal"></span><span class="smeta"></span><span class="schev">${I.down}</span></div>`);
        r.querySelector(".sgoal").textContent = goal;
        q(".tsteps").append(r); rows.push(r);
        fadeIn(r, 420, 120 + i * 90, 6);
      });
    },
    run(i, tool){
      const r = rows[i];
      r.querySelector(".sicon").innerHTML = '<span class="spin"></span>';
      r.querySelector(".smeta").textContent = tool;
      fadeIn(r.querySelector(".smeta"), 300, 0, 0);
    },
    done(i, meta){
      const r = rows[i], icon = r.querySelector(".sicon");
      icon.innerHTML = I.check; icon.style.color = "var(--success)";
      anim(icon, [{transform: "scale(.5)", opacity: 0}, {transform: "none", opacity: 1}], 380, E.spring);
      r.querySelector(".smeta").textContent = meta;
    },
    showSave(){ const b = q(".btn2"); b.style.display = ""; fadeIn(b, 380, 0, 4); },
  };
}

// =====================================================================
// SCENES
// =====================================================================
async function titleCard(ctx, line, sub){
  const t = document.getElementById("title");
  t.innerHTML = `<div><div class="eyebrow"><span class="logo">${SPARK}</span>Das</div><h1></h1><p></p></div>`;
  t.querySelector("h1").textContent = line;
  t.querySelector("p").textContent = sub;
  t.style.display = "grid"; t.style.opacity = 1;
  const blurIn = [{opacity: 0, transform: "translateY(14px)", filter: "blur(10px)"}, {opacity: 1, transform: "none", filter: "blur(0px)"}];
  anim(t.querySelector(".eyebrow"), blurIn, 900, E.out);
  anim(t.querySelector("h1"), blurIn, 1000, E.out, 120);
  anim(t.querySelector("p"), blurIn, 1000, E.out, 260);
  await ctx.wait(2300);
  anim(t, [{opacity: 1}, {opacity: 0}], 800, E.inOut);
  await ctx.wait(500);
  later(900 / SPEED, () => { if (t.style.opacity === "0") t.style.display = "none"; });
}
async function caption(ctx, on){
  const c = document.getElementById("caption");
  if (on) await anim(c, [{opacity: 0, transform: "translateX(-50%) translateY(-8px)"}, {opacity: 1, transform: "translateX(-50%)"}], 700, E.out);
  else await anim(c, [{opacity: 1}, {opacity: 0}], 400, E.in);
}
function reset(){
  live.forEach(a => a.cancel()); live.clear();
  clock.timers = []; clock.anims.clear();
  camera.innerHTML = "";
  const c = document.getElementById("caption"); c.style.opacity = 0;
  setCam({x: 0, y: 0, s: 1});
}
function cursor(){
  const c = h(`<svg class="cursor" viewBox="0 0 24 24"><path d="M5 3l13.5 11.2-6.1.6 3.6 7-2.6 1.3-3.6-7.1L5 20.5z" fill="#fff" stroke="#111" stroke-width="1.2" stroke-linejoin="round"/></svg>`);
  camera.append(c);
  let at = {x: 0, y: 0};
  return {
    show(p){ at = p; c.style.transform = `translate(${p.x}px,${p.y}px)`; return anim(c, [{opacity: 0}, {opacity: 1}], 300); },
    to(p, dur = 800){ const from = at; at = p;
      return anim(c, [{transform: `translate(${from.x}px,${from.y}px)`}, {transform: `translate(${p.x}px,${p.y}px)`}], dur, E.inOut); },
    click(){ return anim(c, [{transform: `translate(${at.x}px,${at.y}px) scale(1)`}, {transform: `translate(${at.x}px,${at.y}px) scale(.82)`},
      {transform: `translate(${at.x}px,${at.y}px) scale(1)`}], 240, E.gentle); },
    hide(){ return anim(c, [{opacity: 1}, {opacity: 0}], 300); },
  };
}
const centre = el => { const r = worldRect(el); return {x: r.x + r.w / 2, y: r.y + r.h / 2}; };

async function loadPage(browser, url, title, html, ctx, fast = false){
  const bar = browser.q(".lbar");
  browser.q(".ut").textContent = url;
  bar.style.opacity = 1;
  await anim(bar, [{width: "0%"}, {width: "72%"}], fast ? 380 : 620, E.out);
  browser.q(".bt").textContent = title;
  browser.q(".fav").style.background = title.includes("Loser") ? "#E8463A" : "#E6EDF3";
  const old = browser.page.querySelector(".page");
  const page = h(html);
  browser.page.append(page);
  anim(bar, [{width: "72%"}, {width: "100%"}], 260, E.out).then(() => anim(bar, [{opacity: 1}, {opacity: 0}], 300));
  if (old) anim(old, [{opacity: 1}, {opacity: 0}], 260).then(() => old.remove());
  await anim(page, [{opacity: 0, transform: "translateY(10px)"}, {opacity: 1, transform: "none"}], 520, E.out);
  return page;
}

// ---------------------------------------------------------------------
// 1. A messy desktop, organised
// ---------------------------------------------------------------------
async function organise(ctx, desk, k = 1){
  // k scales its timing: 1 for the demo films, less for a faster cut.
  // The folders organise_folder creates appear where Windows sorts them.
  const slot = name => cell(TIDY.indexOf(name));
  const folders = {};
  FOLDERS.forEach((name, i) => {
    const p = slot(name);
    const f = desk.add(name, "folder", p.x, p.y);
    folders[name] = f;
    anim(f.el, [{opacity: 0, transform: "scale(.82)"}, {opacity: 1, transform: "none"}], 460 * k, E.spring, i * 80 * k);
  });
  await ctx.wait(650 * k);
  // Every file travels into its folder, a category at a time.
  const files = ITEMS.filter(it => it.cat).sort((a, b) => FOLDERS.indexOf(a.cat) - FOLDERS.indexOf(b.cat));
  files.forEach((it, i) => {
    const icon = desk.icons[it.n], f = folders[it.cat];
    const dx = f.x - icon.x, dy = f.y - icon.y;
    const lift = -Math.min(60, 20 + Math.hypot(dx, dy) * 0.05);
    const delay = i * 70 * k;
    icon.el.style.zIndex = 3;
    anim(icon.el.querySelector("span"), [{opacity: 1}, {opacity: 0}], 220 * k, E.in, delay);
    anim(icon.el, [
      {transform: "translate(0,0) scale(1)", opacity: 1},
      {transform: `translate(${dx * 0.5}px,${dy * 0.5 + lift}px) scale(.86)`, opacity: 1, offset: .5},
      {transform: `translate(${dx}px,${dy}px) scale(.42)`, opacity: 0}], 820 * k, E.gentle, delay)
      .then(() => {
        icon.el.remove();
        anim(f.el.querySelector("svg"), [{transform: "scale(1)"}, {transform: "scale(1.09)"}, {transform: "scale(1)"}], 300, E.gentle);
      });
  });
  await ctx.wait((files.length * 70 + 900) * k);
  // The shortcuts stay; Windows lays them out after the folders.
  ["Brave", "Discord", "PyCharm", "Spotify"].forEach((name, i) => {
    const icon = desk.icons[name], p = slot(name);
    const dx = p.x - icon.x, dy = p.y - icon.y;
    anim(icon.el, [{transform: "none"}, {transform: `translate(${dx}px,${dy}px)`}], 760 * k, E.inOut, i * 70 * k).then(() => {
      icon.el.style.left = p.x + "px"; icon.el.style.top = p.y + "px"; icon.el.style.transform = "none";
    });
  });
  await ctx.wait(1250 * k);
}

// ---------------------------------------------------------------------
// 2. Opening a page
// ---------------------------------------------------------------------
const VIDEO_PAGE = `<div class="page yt">
  <div class="top">${I.menu}<div class="ys"><div class="yi">tame impala loser</div><div class="yb">${I.search}</div><div class="mc">${I.mic}</div></div>
    <div class="ri">${I.bell}<i></i></div></div>
  <div class="grid">
    <div>
      <div class="player"><div class="art"><i class="o1"></i><i class="o2"></i><i class="o3"></i><div class="wm">Loser<small>Tame Impala</small></div></div>
        <div class="pctl"><div class="prog"><i></i></div><div class="pbtn">${I.pause}${I.next}${I.speaker.replace("<svg", '<svg style="color:#fff"')}<span class="tm">0:01 / 3:51</span></div></div></div>
      <h1>Tame Impala - Loser</h1>
      <div class="chan"><span class="cav"></span><span class="cn"><b>Tame Impala</b><small>Official artist channel</small></span><span class="sub">Subscribe</span>
        <div class="acts"><span>${I.thumb}Like</span><span>${I.share}Share</span></div></div>
      <div class="desc"><div class="bar" style="width:40%"></div><div class="bar" style="width:76%"></div></div>
    </div>
    <div class="next">
      <div class="ni"><span class="nt" style="background:linear-gradient(135deg,#3A2E6E,#C76B4A)"></span><span class="nl"><div class="bar" style="width:90%"></div><div class="bar" style="width:60%"></div></span></div>
      <div class="ni"><span class="nt" style="background:linear-gradient(135deg,#1F4E5F,#7AC4B0)"></span><span class="nl"><div class="bar" style="width:84%"></div><div class="bar" style="width:52%"></div></span></div>
      <div class="ni"><span class="nt" style="background:linear-gradient(135deg,#5A1F3D,#E79A6B)"></span><span class="nl"><div class="bar" style="width:92%"></div><div class="bar" style="width:44%"></div></span></div>
      <div class="ni"><span class="nt" style="background:linear-gradient(135deg,#232A55,#8A7BFF)"></span><span class="nl"><div class="bar" style="width:78%"></div><div class="bar" style="width:58%"></div></span></div>
    </div>
  </div></div>`;

