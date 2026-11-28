// Tab Thử nghiệm: chat, tạo ảnh, embedding qua đúng đường client đi.
// Các file admin/*.js là script thường (không phải ES module) dùng chung một phạm vi toàn cục, nạp theo thứ tự
// trong admin.html: core.js trước, admin.js cuối. Hàm được gọi từ onclick trong HTML gắn vào window.
"use strict";
// ---------------------------------------------------------------- playground
let pgMode = "chat";
const PG = { chat: ["Tin nhắn", "Xin chào! Bạn là model nào?", "Gửi"], image: ["Mô tả ảnh", "Một ly trà đào cam sả trên bàn gỗ, nắng sớm, ảnh chụp sản phẩm", "Tạo ảnh"],
  embed: ["Văn bản", "UniRouter là cổng AI tự host.", "Tạo vector"] };
$("#pgMsg").addEventListener("keydown", e => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) $("#pgSend").click(); });
$$("#pgMode button").forEach(b => b.addEventListener("click", () => {
  const prev = pgMode; pgMode = b.dataset.m;
  $$("#pgMode button").forEach(x => x.setAttribute("aria-pressed", String(x === b)));
  $$(".pg-chat").forEach(e => e.classList.toggle("hide", pgMode !== "chat"));
  $$(".pg-image").forEach(e => e.classList.toggle("hide", pgMode !== "image"));
  $("#pgMsgLbl").textContent = PG[pgMode][0];
  if (!$("#pgMsg").value.trim() || $("#pgMsg").value === PG[prev][1]) $("#pgMsg").value = PG[pgMode][1];
  $("#pgSend span").textContent = PG[pgMode][2]; $("#pgOut").classList.add("hide");
}));
const triesOf = r => { const t = (r.attempts || []).map(a => `<li><span class="mono">${esc(a.target)}</span>${a.account ? " (" + esc(a.account) + ")" : ""}: <span class="bad">${esc(a.error)}</span></li>`).join("");
  return t ? `<details style="margin-top:14px"><summary>Đã chuyển nguồn ${(r.attempts || []).length} lần trước khi thành công</summary><ul style="margin:8px 0 0;padding-left:18px;font-size:13px">${t}</ul></details>` : ""; };
const okHead = (r, extra) => `<div class="panel-h"><div class="row">${tag("ok", "Thành công")}<span class="tag line mono">${esc(r.target)}</span><span class="tag line">${esc(r.account)}</span></div>
  <div class="row muted" style="font-size:12.5px;gap:14px">${extra}</div></div>`;
const errBox = r => `<div class="panel-h"><div class="row">${tag("error", "Lỗi " + (r.status || ""))}${r.target ? `<span class="tag line mono">${esc(r.target)}</span>` : ""}</div></div><div class="panel-b"><div class="bad">${esc(r.error)}</div>${triesOf(r)}</div>`;
$("#pgSend").onclick = run(async () => {
  const b = $("#pgSend"), out = $("#pgOut"), model = $("#pgModel").value;
  out.classList.remove("hide");
  out.innerHTML = `<div class="panel-b muted">${pgMode === "image" ? "Đang tạo ảnh, thường mất 10 đến 60 giây…" : "Đang chờ phản hồi…"}</div>`;
  await busy(b, pgMode === "image" ? "Đang tạo…" : "Đang gửi…", async () => {
    if (pgMode === "image") {
      const r = await api("/admin/api/playground/image", { body: { model, prompt: $("#pgMsg").value, size: $("#pgSize").value } });
      const safe = u => /^(https?:\/\/|\/)/i.test(u || "");
      out.innerHTML = r.ok ? okHead(r, `<span>${fmt(r.total_ms)} ms</span>`) + `<div class="panel-b"><div class="gen">${r.images.filter(i => safe(i.url)).map(i =>
        `<a href="${esc(i.url)}" target="_blank" rel="noopener"><img src="${esc(i.url)}" alt="${esc(i.revised_prompt || "Ảnh đã tạo")}"></a>`).join("")}</div>
        ${r.images[0]?.revised_prompt ? `<p class="hint">${esc(r.images[0].revised_prompt)}</p>` : ""}${triesOf(r)}</div>` : errBox(r);
      return;
    }
    if (pgMode === "embed") {
      const r = await api("/admin/api/playground/embed", { body: { model, input: $("#pgMsg").value } });
      out.innerHTML = r.ok ? okHead(r, `<span>${fmt(r.dims)} chiều</span><span>${fmt(r.total_ms)} ms</span>`) +
        `<div class="panel-b"><div class="vec">[${Array.isArray(r.preview) ? r.preview.map(v => Number(v).toFixed(5)).join(", ") : esc(r.preview)}${r.dims > 8 ? ", …" : ""}]</div>${triesOf(r)}</div>` : errBox(r);
      return;
    }
    const r = await api("/admin/api/playground", { body: { model, system: $("#pgSystem").value, message: $("#pgMsg").value } });
    out.innerHTML = r.ok ? okHead(r, `<span>Byte đầu ${fmt(r.ttfb_ms)} ms</span><span>Tổng ${fmt(r.total_ms)} ms</span>${r.usage ? `<span>${fmt(r.usage.prompt_tokens)} → ${fmt(r.usage.completion_tokens)} token</span>` : ""}`) +
      `<div class="panel-b">${r.reasoning ? `<details style="margin-bottom:12px"><summary>Suy luận của model</summary><div class="code" style="margin-top:8px">${esc(r.reasoning)}</div></details>` : ""}
       <div class="reply">${esc(r.reply)}</div>${triesOf(r)}</div>` : errBox(r);
  });
});
