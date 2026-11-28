// Phần dùng chung của trang quản trị: helper, gọi API, hộp thoại, đăng nhập, điều hướng, giao diện sáng/tối.
// Các file admin/*.js là script thường (không phải ES module) dùng chung một phạm vi toàn cục, nạp theo thứ tự
// trong admin.html: core.js trước, admin.js cuối. Hàm được gọi từ onclick trong HTML gắn vào window.
"use strict";
// ---------------------------------------------------------------- helpers
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = n => n == null ? "–" : Number(n).toLocaleString("vi-VN");
const compact = n => n == null ? "–" : n >= 1e6 ? (n / 1e6).toFixed(n >= 1e7 ? 0 : 1).replace(".", ",") + "M" : n >= 1e4 ? Math.round(n / 1e3) + "K" : fmt(n);
const ago = ms => { if (!ms) return "chưa dùng"; const s = (Date.now() - ms) / 1000;
  if (s < 60) return "vừa xong"; if (s < 3600) return Math.floor(s / 60) + " phút trước";
  if (s < 86400) return Math.floor(s / 3600) + " giờ trước"; return Math.floor(s / 86400) + " ngày trước"; };
const dur = s => s < 60 ? s + " giây" : s < 3600 ? Math.ceil(s / 60) + " phút" : (s / 3600).toFixed(1).replace(".", ",") + " giờ";
// Khoảng thời gian dài (tuổi thọ cookie): "3 ngày 4 giờ", "5 giờ 20 phút", "12 phút"
const span = ms => { if (ms == null || ms < 0) return "–"; const m = Math.round(ms / 60000);
  if (m < 60) return Math.max(m, 1) + " phút"; const h = Math.floor(m / 60);
  if (h < 24) return h + " giờ" + (m % 60 ? " " + (m % 60) + " phút" : "");
  return Math.floor(h / 24) + " ngày" + (h % 24 ? " " + (h % 24) + " giờ" : ""); };
const DEATH = { signed_out: "Google đăng xuất phiên", verify: "Google bắt xác minh vì IP" };
// Tuổi thọ một phiên cookie: chết thì đo tới lúc phát hiện chết, còn sống thì đo tới bây giờ.
function lifeOf(sess) {
  if (!sess || !sess.started) return null;
  const end = sess.died || sess.ended || (sess.end === "replaced" ? sess.last_ok : null) || Date.now();
  const min = sess.approx || (sess.end === "replaced" && !sess.ended) ? "ít nhất " : "";
  return { ms: end - sess.started, text: min + span(end - sess.started),
    gap: sess.died && sess.last_ok ? sess.died - sess.last_ok : null };
}
const pad2 = n => String(n).padStart(2, "0");
const when = ms => { const d = new Date(ms); return `${pad2(d.getDate())}/${pad2(d.getMonth() + 1)} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`; };
const icon = id => `<svg class="i"><use href="#i-${id}"/></svg>`;
const empty = (msg, ic = "inbox") => `<div class="empty">${icon(ic)}<div>${msg}</div></div>`;
const initials = n => String(n).replace(/[^A-Za-z0-9 ]/g, " ").trim().split(/\s+/).map(w => w[0]).join("").slice(0, 2).toUpperCase() || "?";
const HEALTH = { ok: "Khỏe", error: "Lỗi", cooldown: "Tạm khóa", disabled: "Đã tắt" };
const tag = (cls, text, title) => `<span class="tag ${cls}"${title ? ` title="${esc(title)}"` : ""}>${text}</span>`;
let providers = [], combos = [], keys = [], current = "overview";

function toast(msg, bad) {
  const t = $("#toast"); t.textContent = msg; t.classList.toggle("bad", !!bad); t.style.display = "block";
  clearTimeout(t._h); t._h = setTimeout(() => t.style.display = "none", bad ? 6000 : 3500);
}
async function api(path, opts = {}) {
  const o = { method: opts.method || (opts.body !== undefined ? "POST" : "GET"), headers: { "X-Requested-With": "unirouter" } };
  if (opts.body !== undefined) { o.headers["Content-Type"] = "application/json"; o.body = JSON.stringify(opts.body); }
  const r = await fetch(path, o);
  let data = null; try { data = await r.json(); } catch (e) { /* không phải JSON */ }
  if (r.status === 401 && path !== "/admin/api/login") { showLogin(); throw new Error("Phiên đăng nhập đã hết, hãy đăng nhập lại"); }
  if (!r.ok) throw new Error((data && (data.detail || data.error?.message)) || ("Lỗi HTTP " + r.status));
  return data;
}
const run = fn => async (...a) => { try { await fn(...a); } catch (e) { toast(e.message, true); } };
const skeleton = () => `<div class="panel skel" aria-busy="true" aria-label="Đang tải"><i></i><i></i><i></i></div>`;
// Tải một trang: hiện khung chờ khi chưa có dữ liệu, hiện lỗi kèm nút thử lại nếu tải hỏng.
const loader = (sel, fn) => async (...a) => {
  const el = $(sel);
  if (el && !el.innerHTML.trim()) el.innerHTML = skeleton();
  try { await fn(...a); }
  catch (e) {
    if (el) el.innerHTML = `<div class="panel err-state" role="alert">${icon("alert")}<div><b>Không tải được dữ liệu.</b><div class="muted" style="margin-top:4px">${esc(e.message)}</div></div><button class="btn" onclick="openTab(current)">Thử lại</button></div>`;
    else toast(e.message, true);
  }
};
// Nút đang chạy: khóa + đổi chữ, trả lại khi xong
async function busy(btn, text, fn) {
  const old = btn.innerHTML; btn.disabled = true; btn.textContent = text;
  try { return await fn(); } finally { btn.disabled = false; btn.innerHTML = old; }
}
window.copyText = (txt, msg) => navigator.clipboard.writeText(txt).then(() => toast(msg || "Đã copy"), () => toast("Trình duyệt không cho copy, hãy chọn và copy thủ công", true));

let _opener = null;
function modal(html, onMount, wide) {
  const root = $("#modalRoot");
  _opener = document.activeElement;
  root.innerHTML = `<div class="modal-bg"><div class="modal${wide ? " wide" : ""}" role="dialog" aria-modal="true" aria-labelledby="modalTitle" tabindex="-1">
    <button class="btn ghost icon modal-x" aria-label="Đóng hộp thoại" onclick="closeModal()">${icon("x")}</button>${html}</div></div>`;
  const bg = root.firstChild, box = bg.firstChild;
  bg.addEventListener("mousedown", e => { if (e.target === bg) closeModal(); });
  box.addEventListener("keydown", e => {  // giữ phím Tab trong hộp thoại
    if (e.key !== "Tab") return;
    const f = [...box.querySelectorAll("a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex='0']")];
    if (!f.length) return;
    const first = f[0], last = f[f.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  });
  const first = box.querySelector("input:not([type=checkbox]),textarea,select"); setTimeout(() => (first || box).focus(), 30);
  if (onMount) onMount(box);
}
function closeModal() {
  $("#modalRoot").innerHTML = "";
  if (window._poll) { clearTimeout(window._poll); window._poll = null; }
  if (_opener && document.body.contains(_opener)) _opener.focus();
  _opener = null;
}
window.closeModal = closeModal;
document.addEventListener("keydown", e => { if (e.key === "Escape" && $("#modalRoot").innerHTML) closeModal(); });
const mHead = (title, sub) => `<div class="modal-h"><h2 id="modalTitle">${title}</h2>${sub ? `<p>${sub}</p>` : ""}</div>`;
// ---------------------------------------------------------------- auth
function showLogin(msg) {
  $("#app").classList.add("hide"); $("#login").classList.remove("hide");
  $("#loginMsg").classList.toggle("hide", !msg); if (msg) $("#loginMsg").textContent = msg;
}
$("#loginForm").addEventListener("submit", run(async e => {
  e.preventDefault();
  await api("/admin/api/login", { body: { username: $("#lu").value, password: $("#lp").value } });
  $("#lp").value = ""; start();
}));
const logout = run(async () => { await api("/admin/api/logout", { body: {} }); showLogin(); });
$$(".logoutBtn").forEach(b => b.addEventListener("click", logout));
// ---------------------------------------------------------------- navigation
const TABS = [
  ["overview", "Tổng quan", "home"], ["providers", "Nguồn AI", "plug"], ["combos", "Combo", "route"],
  ["keys", "API key", "key"], ["playground", "Thử nghiệm", "chat"], ["settings", "Cài đặt", "gear"]];
const SHORT = { overview: "Tổng quan", providers: "Nguồn", combos: "Combo", keys: "Key", playground: "Thử", settings: "Cài đặt" };
$("#railNav").innerHTML = TABS.map(([id, label, ic]) => `<button class="nav-btn" data-tab="${id}">${icon(ic)}<span>${label}</span><span class="count" data-count="${id}"></span></button>`).join("");
$("#tabBar").innerHTML = TABS.map(([id, , ic]) => `<button data-tab="${id}">${icon(ic)}<span>${SHORT[id]}</span><span class="count hide" data-count="${id}"></span></button>`).join("");
$$("[data-tab]").forEach(b => b.addEventListener("click", () => openTab(b.dataset.tab)));
function setCount(tab, n) {
  $$(`[data-count="${tab}"]`).forEach(el => { el.textContent = n || ""; el.classList.toggle("hide", !n); });
}
function openTab(name) {
  if (!document.getElementById("tab-" + name)) name = "overview";
  current = name;
  $$("[data-tab]").forEach(b => { if (b.dataset.tab === name) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current"); });
  $$("section[id^=tab-]").forEach(s => s.classList.toggle("hide", s.id !== "tab-" + name));
  try { localStorage.setItem("uni-tab", name); } catch (e) { /* bỏ qua */ }
  window.scrollTo(0, 0);
  ({ overview: loadOverview, providers: loadProviders, combos: loadCombos, keys: loadKeys, settings: loadSettings,
     playground: refreshModelOptions })[name]?.();
}
window.openTab = openTab;
// ---------------------------------------------------------------- theme
const THEMES = ["auto", "light", "dark"], THEME_LBL = { auto: "theo hệ thống", light: "sáng", dark: "tối" };
function applyTheme(t) {
  if (t === "auto") delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = t;
  $$(".themeBtn").forEach(b => { b.title = "Giao diện: " + THEME_LBL[t]; b.querySelector("use").setAttribute("href", "#i-" + (t === "auto" ? "auto" : t === "light" ? "sun" : "moon")); });
}
let theme = "auto"; try { theme = localStorage.getItem("uni-theme") || "auto"; } catch (e) { /* bỏ qua */ }
if (!THEMES.includes(theme)) theme = "auto";
applyTheme(theme);
$$(".themeBtn").forEach(b => b.addEventListener("click", () => {
  theme = THEMES[(THEMES.indexOf(theme) + 1) % 3]; applyTheme(theme);
  try { localStorage.setItem("uni-theme", theme); } catch (e) { /* bỏ qua */ }
  toast("Giao diện: " + THEME_LBL[theme]);
}));
