// Tab Tổng quan: bảng tín hiệu tài khoản, số liệu, biểu đồ, bảng theo model và request gần đây.
// Các file admin/*.js là script thường (không phải ES module) dùng chung một phạm vi toàn cục, nạp theo thứ tự
// trong admin.html: core.js trước, admin.js cuối. Hàm được gọi từ onclick trong HTML gắn vào window.
"use strict";
// ---------------------------------------------------------------- overview
$$("#hoursSeg button").forEach(b => b.addEventListener("click", () => {
  $$("#hoursSeg button").forEach(x => x.setAttribute("aria-pressed", String(x === b))); loadOverview();
}));
const hours = () => +($("#hoursSeg [aria-pressed=true]")?.dataset.h || 24);
const allConns = () => providers.flatMap(p => p.connections.map(c => ({ ...c, p })));

function fixButtons(c) {
  const p = c.p, b = [];
  if (p.type === "gemini_web") b.push(`<button class="btn sm primary" onclick="geminiCookie('${p.id}','${c.id}')">Dán cookie mới</button>`);
  if (p.type === "copilot" && /token|refresh|401|403|invalid_grant|đăng nhập|captcha|xác minh/i.test(c.last_error || ""))
    b.push(`<button class="btn sm primary" onclick="copilotToken('${p.id}','${c.id}')">Dán token mới</button>`);
  if (p.type === "codex" && /token|refresh|đăng nhập|401|invalid_grant|reused|revoked/i.test(c.last_error || ""))
    b.push(`<button class="btn sm primary" onclick="codexLogin('${p.id}')">Đăng nhập lại</button>`);
  b.push(`<button class="btn sm" onclick="testConn('${c.id}')">Gọi thử</button>`);
  if (c.health !== "ok") b.push(`<button class="btn sm ghost" onclick="resetConn('${c.id}')">Mở khóa</button>`);
  return b.join("");
}

const loadOverview = loader("#board", async () => {
  const [d, pv] = await Promise.all([api("/admin/api/overview?hours=" + hours()), api("/admin/api/providers")]);
  providers = pv.data;
  $("#ver").textContent = "Phiên bản " + d.version + (d.storage === "postgres" ? " · Postgres" : "");
  const active = providers.filter(p => p.connections.length);
  const conns = allConns().filter(c => c.health !== "disabled");
  const healthy = conns.filter(c => c.health === "ok").length;
  const broken = conns.filter(c => c.health === "error" || c.health === "cooldown");
  setCount("providers", broken.length);

  // bước khởi đầu khi chưa có gì
  const c0 = d.counts;
  $("#ovStart").innerHTML = (c0.connections && c0.keys) ? "" : `<div class="alert info" style="margin-bottom:16px">${icon("info")}<div>
    <b>Bắt đầu:</b> ${c0.connections ? "đã có nguồn AI." : `thêm một nguồn AI ở <a href="#" onclick="openTab('providers');return false">Nguồn AI</a> (dán API key, đăng nhập ChatGPT, dán cookie Gemini hoặc dán token Copilot).`}
    ${c0.keys ? "" : ` Sau đó <a href="#" onclick="keyForm(null);return false">tạo API key</a> cho bot và gọi model <span class="mono">auto</span>.`}</div></div>`;

  // bảng tín hiệu
  const board = $("#board");
  if (!active.length) {
    board.innerHTML = empty(`Chưa có tài khoản nào. <a href="#" onclick="openTab('providers');return false">Thêm nguồn AI</a> để bắt đầu.`, "plug");
  } else {
    board.innerHTML = `<div class="board-top"><div class="board-sum"><b>${healthy}/${conns.length}</b> tài khoản đang khỏe</div>
      <span class="muted" style="font-size:13px">${active.length} nguồn · cập nhật ${new Date().toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit" })}</span></div>
      <div class="siglines">${active.map(p => `<div class="sigline"><div class="line-name"><span title="${esc(p.name)}">${esc(p.name)}</span></div>
        <div class="cells">${p.connections.map(c => `<button class="cell ${c.health}" title="${esc(c.label)}: ${HEALTH[c.health]}${c.health === "cooldown" ? " " + dur(c.blocked_for) : ""}" aria-label="${esc(c.label)}: ${HEALTH[c.health]}" onclick="gotoProvider('${p.id}')"></button>`).join("")}</div></div>`).join("")}</div>
      <div class="board-legend"><span><i style="background:var(--ok)"></i>Khỏe</span><span><i style="background:var(--warn)"></i>Tạm khóa, tự mở lại</span><span><i style="background:var(--bad)"></i>Lỗi, cần xử lý</span><span><i style="border:1.5px dashed var(--off)"></i>Đã tắt</span></div>
      ${broken.length ? `<div class="fix-list">${broken.map(c => `<div class="fix"><span class="lamp ${c.health}" style="margin-top:7px"></span>
        <div class="grow"><div><b>${esc(c.label)}</b> <span class="muted">· ${esc(c.p.name)}${c.health === "cooldown" ? " · mở lại sau " + dur(c.blocked_for) : ""}</span></div>
        <div>${esc(c.block_reason || c.last_error || "")}${c.session?.died ? (lifeOf(c.session) ? ` Cookie sống được ${lifeOf(c.session).text}, chết lúc ${when(c.session.died)}.` : ` Cookie chết lúc ${when(c.session.died)}.`) : ""}</div></div><div class="acct-acts">${fixButtons(c)}</div></div>`).join("")}</div>` : ""}`;
  }

  const t = d.stats.total, okp = t.n ? Math.round(100 * (t.ok || 0) / t.n) : null;
  const span = { 1: "1 giờ", 24: "24 giờ", 168: "7 ngày" }[hours()];
  $("#figures").innerHTML = [
    ["Request trong " + span, compact(t.n), t.n ? `${fmt(t.n - (t.ok || 0))} lỗi` : ""],
    ["Thành công", okp == null ? "–" : okp + "<em>%</em>", ""],
    ["Token vào / ra", `${compact(t.inp)}<em>/</em> ${compact(t.outp)}`, ""],
    ["Độ trễ trung bình", t.lat ? fmt(Math.round(t.lat)) + "<em>ms</em>" : "–", ""]]
    .map(([l, v, s]) => `<div class="fig"><small>${l}</small><b>${v}</b>${s ? `<small>${s}</small>` : ""}</div>`).join("");

  $("#ovWarns").innerHTML = d.warnings.filter(w => !/Chưa có API key|Chưa kết nối provider/.test(w))
    .map(w => `<div class="alert">${icon("alert")}<div>${esc(w)}</div></div>`).join("");

  drawChart(d.stats);

  const bm = d.stats.by_model;
  $("#byModel").innerHTML = bm.length ? `<thead><tr><th scope="col">Đích</th><th class="num" scope="col">Request</th><th scope="col">Thành công</th><th class="num" scope="col">Token vào / ra</th><th class="num" scope="col">Chờ byte đầu</th></tr></thead><tbody>` +
    bm.map(r => { const p = Math.round(100 * r.ok / r.n), col = p >= 95 ? "var(--ok)" : p >= 80 ? "var(--warn)" : "var(--bad)";
      return `<tr><td class="mono">${esc(r.provider)}/${esc(r.model)}</td><td class="num">${fmt(r.n)}</td>
        <td style="white-space:nowrap"><span class="bar"><i style="width:${p}%;background:${col}"></i></span>${p}%</td>
        <td class="num">${compact(r.inp)} / ${compact(r.outp)}</td><td class="num">${r.ttfb ? fmt(Math.round(r.ttfb)) + " ms" : "–"}</td></tr>`; }).join("") + "</tbody>"
    : `<tbody><tr><td>${empty("Chưa có request trong khoảng thời gian này.")}</td></tr></tbody>`;

  const rc = d.stats.recent;
  $("#recent").innerHTML = rc.length ? `<thead><tr><th scope="col">Lúc</th><th scope="col">Key</th><th scope="col">Model gọi</th><th scope="col">Đích thực tế</th><th scope="col">Kết quả</th><th class="num" scope="col">Thời gian</th><th class="num" scope="col">Token</th></tr></thead><tbody>` +
    rc.map(r => `<tr><td class="muted" style="white-space:nowrap">${ago(r.ts)}</td><td>${esc(r.key_name)}<div class="muted" style="font-size:12px">${esc(r.endpoint)}</div></td>
      <td class="mono">${esc(r.requested_model)}</td>
      <td class="mono">${r.provider ? esc(r.provider + "/" + r.model) : "–"}${r.attempts > 1 ? ` <span class="tag line" title="Số lần thử">${r.attempts} lần</span>` : ""}</td>
      <td>${tag(r.status < 400 ? "ok" : r.status === 429 ? "cooldown" : "error", r.status, r.error)}</td>
      <td class="num">${r.latency_ms != null ? fmt(r.latency_ms) + " ms" : "–"}</td><td class="num" style="white-space:nowrap">${compact(r.input_tokens)} / ${compact(r.output_tokens)}</td></tr>`).join("") + "</tbody>"
    : `<tbody><tr><td>${empty(`Chưa có request nào. Gửi thử ở <a href="#" onclick="openTab('playground');return false">Thử nghiệm</a>.`)}</td></tr></tbody>`;
});

function drawChart(st) {
  const bms = st.bucket_ms, nb = Math.min(168, Math.ceil(st.hours * 3600000 / bms));
  const endB = Math.floor(Date.now() / bms) * bms, byB = Object.fromEntries(st.series.map(s => [s.b, s]));
  const series = Array.from({ length: nb }, (_, i) => { const b = endB - (nb - 1 - i) * bms; return byB[b] || { b, n: 0, err: 0 }; });
  const max = Math.max(1, ...series.map(s => s.n));
  const tf = b => new Date(b).toLocaleString("vi-VN", st.hours > 24 ? { day: "2-digit", month: "2-digit", hour: "2-digit" } : { hour: "2-digit", minute: "2-digit" });
  $("#chartInfo").textContent = `mỗi cột ${bms >= 3600000 ? "1 giờ" : "5 phút"}`;
  if (!st.series.length) { $("#chart").innerHTML = `<div style="margin:auto">${empty("Chưa có request")}</div>`; $("#axis").innerHTML = ""; return; }
  $("#chart").innerHTML = `<div class="gl" style="top:0"><span>${fmt(max)}</span></div><div class="gl" style="top:50%"><span>${fmt(Math.round(max / 2))}</span></div>` +
    series.map((s, i) => { const err = s.err || 0, ok = Math.max(0, s.n - err);
      return `<div class="col" data-i="${i}">${ok ? `<div class="ok" style="height:${100 * ok / max}%"></div>` : ""}${err ? `<div class="err" style="height:${Math.max(3, 100 * err / max)}%"></div>` : ""}</div>`; }).join("");
  $("#axis").innerHTML = `<span>${tf(series[0].b)}</span><span>${tf(series[Math.floor(nb / 2)].b)}</span><span>bây giờ</span>`;
  const tip = $("#tip");
  $$("#chart .col").forEach(el => {
    el.onmousemove = e => { const s = series[+el.dataset.i], err = s.err || 0;
      tip.innerHTML = `<b>${tf(s.b)}</b><br>${fmt(s.n - err)} thành công · ${fmt(err)} lỗi`;
      tip.classList.remove("hide"); tip.style.left = Math.min(e.clientX + 12, innerWidth - tip.offsetWidth - 8) + "px"; tip.style.top = (e.clientY - 48) + "px"; };
    el.onmouseleave = () => tip.classList.add("hide");
  });
}
window.gotoProvider = pid => { openTab("providers"); setTimeout(() => document.getElementById("prov-" + pid)?.scrollIntoView({ block: "start", behavior: "smooth" }), 250); };
