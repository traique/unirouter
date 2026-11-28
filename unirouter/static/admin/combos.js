// Tab Combo.
// Các file admin/*.js là script thường (không phải ES module) dùng chung một phạm vi toàn cục, nạp theo thứ tự
// trong admin.html: core.js trước, admin.js cuối. Hàm được gọi từ onclick trong HTML gắn vào window.
"use strict";
// ---------------------------------------------------------------- combos
const STRAT = { priority: "Lần lượt khi lỗi", round_robin: "Xoay vòng", least_latency: "Nhanh nhất", random: "Ngẫu nhiên" };
const loadCombos = loader("#comboList", async () => {
  combos = (await api("/admin/api/combos")).data;
  refreshModelOptions();
  $("#comboList").innerHTML = combos.length ? `<div class="panel">${combos.map((c, i) => `<div class="prov"><div class="panel-b">
    <div class="row between"><div class="row"><h3 class="mono" style="font-size:14.5px">${esc(c.name)}</h3>${tag("accent", STRAT[c.strategy])}${c.enabled ? "" : tag("", "Đang tắt")}</div>
      <div class="row"><button class="btn sm" onclick="editCombo(${i})">Sửa</button><button class="btn sm ghost danger" onclick="delCombo(${i})">Xóa</button></div></div>
    ${c.note ? `<div class="prov-note">${esc(c.note)}</div>` : ""}
    <div class="flow">${c.resolved.map((r, j) => `${j ? `<span class="arrow">${c.strategy === "priority" ? "→" : "·"}</span>` : ""}<span class="chip dashed ${r.ok ? "" : "badref"}" title="${esc(r.ok ? r.targets.join(", ") : r.error)}">${esc(r.spec)}${r.ok && (r.targets.length > 1 || r.targets[0] !== r.spec) ? `&nbsp;<span class="muted">(${r.targets.length})</span>` : ""}</span>`).join("")}</div>
  </div></div>`).join("")}</div>`
    : `<div class="panel">${empty(`Chưa có combo. Ví dụ: combo tên <span class="mono">gpt-4o</span> trỏ tới <span class="mono">cx/gpt-5.6-sol</span> rồi <span class="mono">gmw/gemini-flash</span>, để bot cũ gọi “gpt-4o” vẫn chạy.`, "route")}</div>`;
});
function comboForm(c) {
  const isNew = !c;
  c = c || { name: "", strategy: "priority", targets: [], enabled: true, note: "" };
  modal(`${mHead(isNew ? "Tạo combo" : "Sửa combo", "Đích ở trên được thử trước. Đích có thể là tiền_tố/model hoặc tên combo khác.")}
    <div class="form-grid">
      <label class="f"><span>Tên combo</span><input type="text" id="cbName" value="${esc(c.name)}" placeholder="vd: gpt-4o, nhanh, thông-minh"></label>
      <label class="f"><span>Cách chọn đích</span><select id="cbStrat">${Object.entries(STRAT).map(([k, v]) => `<option value="${k}" ${k === c.strategy ? "selected" : ""}>${v}</option>`).join("")}</select></label>
    </div>
    <label class="f"><span>Đích (mỗi dòng một đích)</span><textarea id="cbTargets" style="min-height:110px">${esc(c.targets.join("\n"))}</textarea></label>
    <div class="row" style="margin:-6px 0 14px;flex-wrap:nowrap"><input type="text" id="cbPick" list="modelOptions" placeholder="Chọn model để thêm…"><button class="btn" id="cbAdd">${icon("plus")}Thêm</button></div>
    <label class="f"><span>Ghi chú</span><input type="text" id="cbNote" value="${esc(c.note)}"></label>
    <label class="switch"><input type="checkbox" id="cbEn" ${c.enabled ? "checked" : ""}><span>Bật combo</span></label>
    <div class="foot"><button class="btn" onclick="closeModal()">Hủy</button><button class="btn primary" id="cbSave">${isNew ? "Tạo combo" : "Lưu thay đổi"}</button></div>`, m => {
    m.querySelector("#cbAdd").onclick = () => { const v = $("#cbPick").value.trim(); if (!v) return;
      const ta = $("#cbTargets"); ta.value = (ta.value.trim() ? ta.value.trim() + "\n" : "") + v; $("#cbPick").value = ""; };
    m.querySelector("#cbSave").onclick = run(async () => {
      await api("/admin/api/combos", { body: { old_name: isNew ? null : c.name, name: $("#cbName").value, strategy: $("#cbStrat").value,
        targets: $("#cbTargets").value, note: $("#cbNote").value, enabled: $("#cbEn").checked } });
      closeModal(); toast(isNew ? "Đã tạo combo" : "Đã lưu combo"); loadCombos();
    });
  });
}
$("#addCombo").onclick = () => comboForm(null);
window.editCombo = i => comboForm(combos[i]);
window.delCombo = run(async i => { const name = combos[i].name; if (!confirm(`Xóa combo ${name}?`)) return;
  await api(`/admin/api/combos/${encodeURIComponent(name)}`, { method: "DELETE" }); toast("Đã xóa combo"); loadCombos(); });
