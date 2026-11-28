// Tab Nguồn AI: thẻ provider, tài khoản, đăng nhập ChatGPT, dán token Copilot, dán cookie Gemini, model, form sửa nguồn.
// Các file admin/*.js là script thường (không phải ES module) dùng chung một phạm vi toàn cục, nạp theo thứ tự
// trong admin.html: core.js trước, admin.js cuối. Hàm được gọi từ onclick trong HTML gắn vào window.
"use strict";
// ---------------------------------------------------------------- providers
const TYPE_LBL = { codex: "Đăng nhập ChatGPT", gemini_web: "Cookie", copilot: "Token Microsoft", openai: "API key" };
const provIcon = p => `<div class="prov-ic ${p.connections.length ? "on" : ""}">${esc(initials(p.name))}</div>`;
const typeTags = p => tag("line", TYPE_LBL[p.type] || "API key") + (p.free ? tag("ok", "Miễn phí") : "");

function provStatus(p) {
  if (!p.enabled) return tag("", "Đang tắt");
  const live = p.connections.filter(c => c.enabled), ok = live.filter(c => c.health === "ok").length;
  if (!live.length) return tag("", "Không có tài khoản bật");
  if (ok === live.length) return tag("ok", live.length > 1 ? `${ok} tài khoản khỏe` : "Hoạt động");
  if (ok) return tag("cooldown", `${ok}/${live.length} khỏe`);
  return live.some(c => c.health === "cooldown") ? tag("cooldown", "Tạm khóa") : tag("error", "Lỗi");
}
function addButtons(p, primary) {
  const cls = primary ? "btn sm primary" : "btn sm";
  if (p.type === "codex") return `<button class="${cls}" onclick="codexLogin('${p.id}')">${icon("plus")}Đăng nhập ChatGPT</button>`;
  if (p.type === "gemini_web") return `<button class="${cls}" onclick="geminiCookie('${p.id}')">${icon("plus")}Dán cookie</button>`;
  if (p.type === "copilot") return `<button class="${cls}" onclick="copilotToken('${p.id}')">${icon("plus")}Dán token</button>`;
  return `<button class="${cls}" onclick="addKey('${p.id}')">${icon("plus")}Thêm key</button>`;
}

function acctMeta(p, c) {
  const bits = [];
  if (c.meta?.email) bits.push(esc(c.meta.email) + (c.meta.plan ? ` (${esc(c.meta.plan)})` : ""));
  if (c.key_hint) bits.push(`key <span class="mono">${esc(c.key_hint)}</span>`);
  if (c.cookie_fp) bits.push(`cookie <span class="mono">${esc(c.cookie_fp)}</span>` + (c.last_error ? ", ngừng xoay vì phiên lỗi" : c.rotated_at ? `, xoay ${ago(c.rotated_at)}` : ", chưa xoay"));
  if (c.expires_at && (p.type === "codex" || p.type === "copilot")) bits.push(c.has_refresh ? `tự làm mới token (hạn ${when(c.expires_at)})` : `token hết hạn ${when(c.expires_at)}`);
  bits.push(c.last_used_at ? "dùng " + ago(c.last_used_at) : "chưa dùng");
  return bits.join(" · ");
}
function lifeLine(c) {
  const s = c.session, l = lifeOf(s);
  if (!l) return "";
  if (s.died) {
    const known = s.last_ok ? ` Lần cuối còn chạy: ${when(s.last_ok)}.` : "";
    return `<div class="life dead">${icon("alert")}<span>Cookie sống được <b>${l.text}</b>, phát hiện chết lúc ${when(s.died)} (${esc(DEATH[s.reason] || "lỗi")}).${known}</span></div>`;
  }
  return `<div class="life">${icon("check")}<span>Cookie đã sống <b>${l.text}</b>${s.last_ok ? `, kiểm tra còn chạy ${ago(s.last_ok)}` : ""}.</span></div>`;
}
// Dòng tình trạng token của tài khoản đăng nhập (ChatGPT, Copilot): làm mới lần cuối, hạn, có refresh token không.
function tokenLine(c) {
  if (!c.expires_at && !c.refreshed_at) return "";
  const left = c.expires_at - Date.now();
  if (left <= 0 && !c.has_refresh) return `<div class="life dead">${icon("alert")}<span>Token đã hết hạn ${when(c.expires_at)} và không có refresh token: cần đăng nhập/dán token lại.</span></div>`;
  const parts = [];
  if (c.refreshed_at) parts.push(`làm mới ${ago(c.refreshed_at)}`);
  if (c.expires_at) parts.push(left > 0 ? `còn hạn ${span(left)}` : `hết hạn ${when(c.expires_at)}, sẽ tự làm mới khi gọi`);
  return `<div class="life">${icon("check")}<span>Token ${parts.join(", ")}${c.has_refresh ? "" : " (không có refresh token)"}.</span></div>`;
}
function acctRow(p, c) {
  const lbl = c.health === "cooldown" ? `Tạm khóa ${dur(c.blocked_for)}` : HEALTH[c.health];
  const msg = c.block_reason || c.last_error;
  const scopes = (c.meta?.missing_scopes || []).length
    ? `<div class="acct-warn">Token thiếu quyền ${esc(c.meta.missing_scopes.join(", "))}. Nếu gọi bị lỗi, đăng nhập lại bằng cách “Dán callback”.</div>` : "";
  return `<div class="acct"><span class="lamp ${c.health}"></span>
    <div class="grow"><div class="row" style="gap:8px"><b>${esc(c.label)}</b>${tag(c.health, lbl)}</div>
      <div class="acct-meta">${acctMeta(p, c)}</div>${p.type === "gemini_web" ? lifeLine(c) : p.type === "codex" || p.type === "copilot" ? tokenLine(c) : ""}${msg ? `<div class="acct-err">${esc(msg)}</div>` : ""}${scopes}</div>
    <div class="acct-acts">
      <button class="btn sm" onclick="testConn('${c.id}')">Gọi thử</button>
      ${p.type === "codex" ? `<button class="btn sm" onclick="quota('${c.id}')">Hạn mức</button>` : ""}
      ${p.type === "gemini_web" ? `<button class="btn sm" onclick="geminiCookie('${p.id}','${c.id}')">Dán cookie mới</button>` : ""}
      ${p.type === "copilot" ? `<button class="btn sm" onclick="copilotToken('${p.id}','${c.id}')">Dán token mới</button>` : ""}
      ${p.type === "gemini_web" && (c.history || c.session) ? `<button class="btn sm" onclick="cookieHistory('${p.id}','${c.id}')">Lịch sử cookie</button>` : ""}
      ${c.health === "cooldown" || c.health === "error" ? `<button class="btn sm" onclick="resetConn('${c.id}')">Mở khóa</button>` : ""}
      <button class="btn sm ghost" onclick="toggleConn('${c.id}', ${!c.enabled})">${c.enabled ? "Tắt" : "Bật"}</button>
      <button class="btn sm ghost danger" onclick="delConn('${c.id}')">Xóa</button></div></div>`;
}
function modelChips(p, limit = 10) {
  const auto = p.kinds?.chat, hasConn = p.connections.some(c => c.enabled);
  const tools = `<button class="chip add" onclick="addModelBox('${p.id}', this)">+ model</button>` +
    (hasConn && p.type !== "gemini_web" && p.type !== "copilot" ? `<button class="chip add" title="Lấy danh sách model từ chính nguồn, ưu tiên model miễn phí" onclick="syncModels('${p.id}')">Lấy model</button>` : "");
  if (!p.models.length) return `<span class="muted" style="font-size:12.5px;line-height:26px">Chưa có model${p.connections.length ? "" : ", sẽ tự lấy khi thêm key"}</span>` + tools;
  let list = p.models.slice(0, limit);
  if (auto && !list.includes(auto) && p.models.includes(auto)) list = [auto, ...p.models.filter(m => m !== auto).slice(0, limit - 1)];
  return list.map(m => {
    const tip = [m === auto ? "Model dùng khi gọi auto" : "", p.latency[m] ? "chờ byte đầu ~" + p.latency[m] + " ms" : ""].filter(Boolean).join(", ");
    return `<button class="chip ${m === auto ? "auto" : ""}" title="${esc(tip || "Bấm để chọn thao tác")}" data-m="${esc(m)}" onclick="modelMenu('${p.id}', this.dataset.m)">${esc(m)}</button>`;
  }).join("") + (p.models.length > limit ? `<button class="chip add" onclick="editProvider('${p.id}')">+${p.models.length - limit} model khác</button>` : "")
    + (p.kinds?.embeddings ? `<span class="chip dashed" title="Model embedding">embedding: ${esc(p.kinds.embeddings)}</span>` : "")
    + (p.kinds?.images ? `<span class="chip dashed" title="Model tạo ảnh">ảnh: ${esc(p.kinds.images)}</span>` : "") + tools;
}
function providerBlock(p) {
  return `<div class="prov" id="prov-${esc(p.id)}"><div class="prov-h">${provIcon(p)}
    <div class="prov-t"><div class="row"><h3>${esc(p.name)}</h3>${provStatus(p)}<span class="tag line mono" title="Gọi model bằng ${esc(p.alias)}/tên-model">${esc(p.alias)}/</span>${typeTags(p)}</div>
      ${p.note ? `<div class="prov-note">${esc(p.note)}</div>` : ""}</div>
    <div class="row">${addButtons(p, false)}<button class="btn sm ghost" onclick="editProvider('${p.id}')">Sửa</button>
      <button class="btn sm ghost" onclick="toggleProvider('${p.id}', ${!p.enabled})">${p.enabled ? "Tắt nguồn" : "Bật nguồn"}</button></div></div>
    <div class="prov-models"><div class="chips">${modelChips(p)}</div></div>
    <div class="accts">${p.connections.map(c => acctRow(p, c)).join("")}</div></div>`;
}
function catalogItem(p) {
  return `<div class="cat">${provIcon(p)}<div class="grow"><div class="row" style="gap:6px"><h3>${esc(p.name)}</h3>${typeTags(p)}</div>
    <p>${esc(p.note || (p.models.length ? p.models.slice(0, 3).join(", ") : "Tương thích OpenAI"))}</p>
    <div class="row">${addButtons(p, true)}${p.signup_url ? `<a class="btn sm ghost" href="${esc(p.signup_url)}" target="_blank" rel="noopener">${p.type === "openai" ? "Lấy key" : "Mở trang"}${icon("ext")}</a>` : ""}
      <button class="btn sm ghost" onclick="editProvider('${p.id}')">Sửa</button></div></div></div>`;
}
const matches = (p, q) => !q || [p.name, p.alias, p.id, ...p.models].some(s => String(s).toLowerCase().includes(q));
function renderProviders() {
  const q = $("#provSearch").value.trim().toLowerCase();
  const active = providers.filter(p => p.connections.length && matches(p, q)), rest = providers.filter(p => !p.connections.length && matches(p, q));
  $("#provActive").innerHTML = active.length ? `<div class="panel">${active.map(providerBlock).join("")}</div>`
    : `<div class="panel">${empty(q ? "Không có nguồn đang dùng khớp với từ khóa." : "Chưa kết nối nguồn nào. Chọn một nguồn bên dưới để bắt đầu.", "plug")}</div>`;
  $("#catHead").classList.toggle("hide", !rest.length);
  $("#provCatalog").parentNode.classList.toggle("hide", !rest.length);
  $("#provCatalog").innerHTML = rest.map(catalogItem).join("");
}
const loadProviders = loader("#provActive", async () => {
  providers = (await api("/admin/api/providers")).data;
  setCount("providers", allConns().filter(c => c.health === "error" || c.health === "cooldown").length);
  renderProviders(); refreshModelOptions();
});
$("#provSearch").addEventListener("input", () => renderProviders());
const reload = () => current === "overview" ? loadOverview() : loadProviders();

async function freshProvider(pid) {
  providers = (await api("/admin/api/providers")).data;
  const p = providers.find(x => x.id === pid);
  if (!p) throw new Error("Nguồn này không còn tồn tại");
  return p;
}
const splitModels = text => [...new Set(text.split(/[\n,\s]+/).map(s => s.trim()).filter(Boolean))];
// ---------------------------------------------------------------- account actions
const testMsg = r => r.ok ? toast(`Gọi thử thành công sau ${fmt(r.ms)} ms (${r.model}): ${r.reply}`) : toast(`Gọi thử lỗi${r.status ? " " + r.status : ""}: ${r.error}`, true);
window.testConn = run(async id => { toast("Đang gọi thử…"); testMsg(await api(`/admin/api/connections/${id}/test`, { body: {} })); reload(); });
window.resetConn = run(async id => { await api(`/admin/api/connections/${id}/reset`, { body: {} }); toast("Đã mở khóa tài khoản"); reload(); });
window.toggleConn = run(async (id, en) => { await api(`/admin/api/connections/${id}`, { method: "PATCH", body: { enabled: en } }); toast(en ? "Đã bật tài khoản" : "Đã tắt tài khoản"); reload(); });
window.delConn = run(async id => { if (!confirm("Xóa tài khoản này khỏi UniRouter?")) return; await api(`/admin/api/connections/${id}`, { method: "DELETE" }); toast("Đã xóa tài khoản"); reload(); });
window.toggleProvider = run(async (id, en) => { await api("/admin/api/providers", { body: { id, enabled: en } }); toast(en ? "Đã bật nguồn" : "Đã tắt nguồn"); loadProviders(); });
window.quota = run(async id => {
  const d = await api(`/admin/api/connections/${id}/quota`), rows = [];
  const walk = (o, path) => { if (o && typeof o === "object") { for (const [k, v] of Object.entries(o)) walk(v, path ? path + "." + k : k); }
    else if (/percent|reset|limit|plan|remaining|used/i.test(path)) rows.push([path, o]); };
  walk(d, "");
  modal(`${mHead("Hạn mức ChatGPT", "Số liệu OpenAI trả về cho tài khoản này.")}
    ${rows.length ? `<div class="panel tbl-wrap"><table><tbody>${rows.map(([k, v]) => `<tr><td class="mono">${esc(k)}</td><td class="num">${esc(/reset.*_at$/.test(k) && v > 1e9 ? when(v * 1000) : v)}</td></tr>`).join("")}</tbody></table></div>` : `<p class="muted">Không có số liệu hạn mức.</p>`}
    <details style="margin-top:12px"><summary>Dữ liệu gốc</summary><div class="code" style="margin-top:8px">${esc(JSON.stringify(d, null, 2))}</div></details>
    <div class="foot" style="margin-top:16px"><button class="btn" onclick="closeModal()">Đóng</button></div>`);
});

window.addKey = pid => {
  const p = providers.find(x => x.id === pid);
  modal(`${mHead(`Thêm key ${esc(p.name)}`, p.signup_url ? `Chưa có key? <a href="${esc(p.signup_url)}" target="_blank" rel="noopener">Lấy key${p.free ? " miễn phí" : ""} tại đây</a>.` : "")}
    ${p.note ? `<div class="alert info" style="margin-bottom:14px">${icon("info")}<div>${esc(p.note)}</div></div>` : ""}
    <label class="f"><span>API key</span><textarea id="mkKey" placeholder="sk-..." autocomplete="off" spellcheck="false"></textarea><div class="hint">Mỗi dòng một key. Thêm nhiều key để tự xoay vòng khi một key hết hạn mức.</div></label>
    <label class="f"><span>Tên gợi nhớ</span><input type="text" id="mkLabel" value="${esc(p.name)}"></label>
    <div class="foot"><button class="btn" onclick="closeModal()">Hủy</button><button class="btn primary" id="mkSave">Lưu và gọi thử</button></div>`, m => {
    const b = m.querySelector("#mkSave");
    b.onclick = run(() => busy(b, "Đang kiểm tra…", async () => {
      const r = await api(`/admin/api/providers/${pid}/connections`, { body: { label: $("#mkLabel").value, api_key: $("#mkKey").value } });
      closeModal();
      const extra = r.added_models ? `, thêm ${r.added_models} model` : "";
      if (r.test && r.test.ok) toast(`Đã thêm ${r.added} key${extra}. Gọi thử thành công sau ${fmt(r.test.ms)} ms.`);
      else if (r.test) toast(`Đã thêm key${extra}, nhưng gọi thử lỗi: ${r.test.error}`, true);
      else toast(`Đã thêm ${r.added} key${r.error ? ". Chưa lấy được model: " + r.error : ""}`, !!r.error);
      loadProviders();
    }));
  });
};
// ---------------------------------------------------------------- ChatGPT login (3 cách)
window.codexLogin = (pid, method = "device") => {
  modal(`${mHead("Đăng nhập ChatGPT", "Dùng gói ChatGPT của bạn qua UniRouter. Token được mã hóa và tự làm mới, thường không phải đăng nhập lại.")}
    <div class="mtabs" role="tablist">
      <button role="tab" data-m="device">Mã thiết bị</button><button role="tab" data-m="pkce">Dán callback</button><button role="tab" data-m="import">auth.json</button>
    </div><div id="cxBody"></div>`, m => {
    const show = run(async which => {
      if (window._poll) { clearTimeout(window._poll); window._poll = null; }
      m.querySelectorAll(".mtabs button").forEach(b => b.setAttribute("aria-selected", String(b.dataset.m === which)));
      const body = m.querySelector("#cxBody");
      if (which === "device") {
        body.innerHTML = `<p class="muted">Đang tạo mã…</p>`;
        const d = await api("/admin/api/codex/device/start", { body: { provider_id: pid } });
        body.innerHTML = `<ol class="steps"><li>Mở <a href="${esc(d.verification_url)}" target="_blank" rel="noopener">${esc(d.verification_url)}</a> và đăng nhập ChatGPT.</li><li>Nhập mã này:</li></ol>
          <div class="big-code">${esc(d.user_code)}</div>
          <div class="foot"><span class="muted left" id="cxStatus">Đang chờ bạn xác nhận…</span>
            <button class="btn" onclick="copyText('${esc(d.user_code)}','Đã copy mã')">${icon("copy")}Copy mã</button><button class="btn" onclick="closeModal()">Đóng</button></div>
          <p class="hint">Nếu trang báo lỗi hoặc máy chủ bị chặn, dùng cách “Dán callback”.</p>`;
        const poll = async () => {
          try {
            const r = await api("/admin/api/codex/device/poll", { body: { login_id: d.login_id } });
            if (r.status === "completed") { closeModal(); toast("Đã thêm tài khoản ChatGPT"); reload(); return; }
            if (r.status !== "pending") { const s = $("#cxStatus"); if (s) s.textContent = "Phiên đăng nhập: " + r.status; return; }
          } catch (e) { const s = $("#cxStatus"); if (s) { s.textContent = e.message; s.className = "bad left"; } return; }
          window._poll = setTimeout(poll, (d.interval || 5) * 1000);
        };
        window._poll = setTimeout(poll, (d.interval || 5) * 1000);
      } else if (which === "pkce") {
        body.innerHTML = `<p class="muted">Đang tạo link…</p>`;
        const d = await api("/admin/api/codex/pkce/start", { body: { provider_id: pid } });
        body.innerHTML = `<ol class="steps">
            <li><a href="${esc(d.authorize_url)}" target="_blank" rel="noopener">Mở trang đăng nhập ChatGPT</a> và đăng nhập.</li>
            <li>Trình duyệt sẽ chuyển tới <span class="mono">localhost:1455</span> và báo không mở được trang. Đó là bình thường.</li>
            <li>Copy toàn bộ địa chỉ trên thanh địa chỉ và dán vào ô dưới.</li></ol>
          <label class="f"><span>Link callback</span><textarea id="cxCb" style="min-height:70px" placeholder="http://localhost:1455/auth/callback?code=…&state=…" spellcheck="false"></textarea><div class="hint">Link có hiệu lực 15 phút.</div></label>
          <div class="foot"><button class="btn" onclick="closeModal()">Hủy</button><button class="btn primary" id="cxDone">Hoàn tất đăng nhập</button></div>`;
        const b = body.querySelector("#cxDone");
        b.onclick = run(() => busy(b, "Đang xác nhận…", async () => {
          await api("/admin/api/codex/pkce/complete", { body: { login_id: d.login_id, callback_url: $("#cxCb").value } });
          closeModal(); toast("Đã thêm tài khoản ChatGPT"); reload();
        }));
      } else {
        body.innerHTML = `<p class="soft" style="margin-bottom:12px">Chạy <span class="mono">codex login</span> trên máy của bạn, rồi dán nội dung file <span class="mono">~/.codex/auth.json</span> (hoặc chỉ refresh token).</p>
          <div class="alert" style="margin-bottom:14px">${icon("alert")}<div>Sau khi nhập, đừng dùng tiếp tài khoản đó trong Codex CLI trên máy: hai nơi cùng làm mới token sẽ làm OpenAI thu hồi phiên.</div></div>
          <label class="f"><span>auth.json hoặc refresh token</span><textarea id="ciText" style="min-height:110px" spellcheck="false"></textarea></label>
          <label class="f"><span>Tên gợi nhớ (tùy chọn)</span><input type="text" id="ciLabel"></label>
          <div class="foot"><button class="btn" onclick="closeModal()">Hủy</button><button class="btn primary" id="ciSave">Nhập tài khoản</button></div>`;
        const b = body.querySelector("#ciSave");
        b.onclick = run(() => busy(b, "Đang nhập…", async () => {
          await api("/admin/api/codex/import", { body: { provider_id: pid, label: $("#ciLabel").value, text: $("#ciText").value } });
          closeModal(); toast("Đã nhập tài khoản ChatGPT"); reload();
        }));
      }
    });
    m.querySelectorAll(".mtabs button").forEach(b => b.onclick = () => show(b.dataset.m));
    show(method);
  });
};
// ---------------------------------------------------------------- Copilot token
window.copilotToken = (pid, cid) => {
  const p = providers.find(x => x.id === pid), c = cid ? p?.connections.find(x => x.id === cid) : null;
  modal(`${mHead(c ? `Dán token mới cho ${esc(c.label)}` : "Thêm tài khoản Microsoft Copilot", "copilot.com chỉ cấp token chat cho trình duyệt đã đăng nhập, nên đăng nhập một lần trên máy bạn rồi dán token vào đây. Token được mã hóa và tự làm mới ~8 giờ một lần bằng refresh token.")}
    <ol class="steps">
      <li>Trên máy có trình duyệt: tải <span class="mono">tools/copilot_login.py</span> từ repo UniRouter, chạy <span class="mono">pip install playwright && playwright install chromium</span> rồi <span class="mono">python copilot_login.py</span>.</li>
      <li>Đăng nhập Microsoft (hoặc Google) trong cửa sổ hiện ra; script tự đóng và in ra <span class="mono">token.json</span>.</li>
      <li>Dán toàn bộ JSON đó vào ô dưới. Có thể dán <span class="mono">session/token.json</span> của copilot-server, hoặc chỉ refresh token.</li></ol>
    <label class="f"><span>token.json</span><textarea id="cpText" style="min-height:110px" placeholder='{"access_token": "…", "refresh_token": "…", "oid": "…"}' spellcheck="false" autocomplete="off"></textarea></label>
    <label class="f"><span>Tên gợi nhớ (tùy chọn)</span><input type="text" id="cpLabel" value="${esc(c ? c.label : "")}" placeholder="vd: Copilot phụ 1"></label>
    <div class="foot"><button class="btn" onclick="closeModal()">Hủy</button><button class="btn primary" id="cpSave">Lưu và kiểm tra</button></div>`, m => {
    const b = m.querySelector("#cpSave");
    b.onclick = run(() => busy(b, "Đang kiểm tra token…", async () => {
      const r = await api("/admin/api/copilot/import", { body: { provider_id: pid, connection_id: cid || null, text: $("#cpText").value, label: $("#cpLabel").value } });
      closeModal(); toast(`Đã lưu tài khoản Copilot${r.email ? " (" + r.email + ")" : ""}`); reload();
    }));
  });
};
// ---------------------------------------------------------------- Gemini Web cookie
window.geminiCookie = (pid, cid) => {
  const p = providers.find(x => x.id === pid), c = cid ? p?.connections.find(x => x.id === cid) : null;
  modal(`${mHead(c ? `Dán cookie mới cho ${esc(c.label)}` : "Thêm tài khoản Gemini", "Gemini web không có token dài hạn. UniRouter dùng cookie đăng nhập và tự xoay cookie khoảng 10 phút một lần để giữ phiên.")}
    <ol class="steps">
      <li>Mở <a href="https://gemini.google.com" target="_blank" rel="noopener">gemini.google.com</a> trong cửa sổ ẩn danh hoặc một hồ sơ trình duyệt riêng, rồi đăng nhập. Nên dùng tài khoản phụ.</li>
      <li>Xuất cookie của trang bằng extension xuất cookie (JSON hoặc Netscape), hoặc chép từ DevTools. Cần tối thiểu <span class="mono">__Secure-1PSID</span> và <span class="mono">__Secure-1PSIDTS</span>.</li>
      <li>Dán vào ô dưới, sau đó đóng cửa sổ đó. Đừng bấm Đăng xuất: đăng xuất làm cookie chết ngay.</li></ol>
    <label class="f"><span>Cookie</span><textarea id="gwCookie" style="min-height:110px" placeholder="__Secure-1PSID=…; __Secure-1PSIDTS=…; SID=…" spellcheck="false" autocomplete="off"></textarea><div class="hint">Nhận dạng một dòng, JSON hoặc file cookies.txt. Cookie được mã hóa trong cơ sở dữ liệu.</div></label>
    <label class="f"><span>Tên gợi nhớ</span><input type="text" id="gwLabel" value="${esc(c ? c.label : "")}" placeholder="vd: Gemini phụ 1"></label>
    <div id="gwResult"></div>
    <div class="foot"><button class="btn" onclick="closeModal()">Hủy</button><button class="btn primary" id="gwSave">Lưu và kiểm tra</button></div>`, m => {
    const b = m.querySelector("#gwSave");
    b.onclick = run(() => busy(b, "Đang kiểm tra phiên…", async () => {
      const r = await api("/admin/api/gemini-web/cookie", { body: { provider_id: pid, connection_id: cid || null, cookie: $("#gwCookie").value, label: $("#gwLabel").value } });
      if (r.ok) { closeModal(); toast("Cookie hợp lệ, đã lưu tài khoản Gemini"); reload(); return; }
      $("#gwResult").innerHTML = `<div class="alert bad" style="margin-bottom:14px">${icon("alert")}<div><b>Đã lưu nhưng Google từ chối phiên.</b> ${esc(r.error)}
        <div class="hint">Đăng nhập lại trong cửa sổ mới rồi xuất cookie lần nữa. Nếu lỗi lặp lại trên máy chủ, IP máy chủ có thể đang bị Google bắt xác minh: đặt biến GEMINI_WEB_PROXY.</div></div></div>`;
      loadProviders();
    }));
  });
};
// ---------------------------------------------------------------- Gemini cookie history
window.cookieHistory = (pid, cid) => {
  const p = providers.find(x => x.id === pid), c = p?.connections.find(x => x.id === cid);
  if (!c) return;
  const rows = [...(c.session?.started ? [{ ...c.session, end: c.session.died ? "died" : "alive" }] : []), ...(c.history || [])];
  const dead = rows.filter(r => r.end === "died" && r.started && r.died && !r.approx).map(r => r.died - r.started);
  const avg = dead.length ? dead.reduce((a, b) => a + b, 0) / dead.length : null;
  const END = { alive: `<span style="color:var(--ok)">Đang chạy</span>`, replaced: `<span class="soft">Thay cookie mới</span>` };
  modal(`${mHead(`Lịch sử cookie: ${esc(c.label)}`, "Mỗi dòng là một lần dán cookie. Thời điểm chết là lúc UniRouter phát hiện, sai lệch tối đa khoảng 10 phút đến 1 giờ.")}
    ${dead.length ? `<div class="stats3"><div><small>Trung bình</small><b>${span(avg)}</b></div><div><small>Ngắn nhất</small><b>${span(Math.min(...dead))}</b></div><div><small>Dài nhất</small><b>${span(Math.max(...dead))}</b></div></div>`
      : `<p class="muted" style="margin-bottom:14px">Chưa có cookie nào chết từ khi bắt đầu đo, nên chưa tính được trung bình.</p>`}
    <div class="panel tbl-wrap" tabindex="0" aria-label="Lịch sử cookie"><table><thead><tr><th scope="col">Dán lúc</th><th scope="col">Sống được</th><th scope="col">Kết thúc</th></tr></thead><tbody>
      ${rows.map(r => { const l = lifeOf(r);
        return `<tr><td style="white-space:nowrap">${r.started ? when(r.started) : "–"}</td><td style="white-space:nowrap">${l ? l.text : "–"}</td>
          <td>${r.end === "died" ? `<span class="bad">${esc(DEATH[r.reason] || "Lỗi")}</span><div class="muted" style="font-size:12px;margin-top:2px">phát hiện ${when(r.died)}</div>` : END[r.end] || ""}</td></tr>`; }).join("")}
    </tbody></table></div>
    <div class="foot" style="margin-top:16px"><button class="btn" onclick="closeModal()">Đóng</button></div>`);
};
// ---------------------------------------------------------------- models
window.addModelBox = (pid, el) => {
  const inp = document.createElement("input");
  inp.className = "chip-in"; inp.type = "text"; inp.placeholder = "tên model, Enter để thêm"; inp.autocomplete = "off"; inp.spellcheck = false;
  el.replaceWith(inp); inp.focus();
  let done = false;
  const cancel = () => { if (done) return; done = true; inp.replaceWith(el); };
  inp.onkeydown = run(async e => {
    if (e.key === "Escape") return cancel();
    if (e.key !== "Enter" || done) return;
    const names = splitModels(inp.value); if (!names.length) return cancel();
    done = true; inp.disabled = true;
    try {
      const p = await freshProvider(pid), add = names.filter(m => !p.models.includes(m));
      if (!add.length) { toast("Model đã có trong danh sách"); inp.replaceWith(el); return; }
      await api("/admin/api/providers", { body: { id: pid, models: [...p.models, ...add] } });
      toast(`Đã thêm ${add.join(", ")}`);
    } catch (err) { done = false; inp.disabled = false; inp.focus(); throw err; }
    loadProviders();
  });
  inp.onblur = () => setTimeout(() => { if (!done && !inp.value.trim()) cancel(); }, 150);
};
window.syncModels = run(async (pid, mode = "free") => {
  const p = providers.find(x => x.id === pid);
  toast("Đang lấy danh sách model…");
  const r = await api(`/admin/api/providers/${pid}/sync-models`, { body: { mode } });
  const added = r.added.length ? `Đã thêm ${r.added.length} model${r.free_only ? " miễn phí" : ""} vào ${p.name}.` : "";
  if (r.free_only && r.paid_left) {
    loadProviders();
    if (confirm(`${added ? added + "\n\n" : ""}${p.name} còn ${r.paid_left} model trả phí chưa thêm. Thêm luôn?`)) return syncModels(pid, "all");
    if (added) toast(added); return;
  }
  toast(added || r.note || `Không có model mới (nguồn trả về ${r.fetched} model, đã có đủ)`);
  loadProviders();
});
window.modelMenu = (pid, m) => {
  const p = providers.find(x => x.id === pid); if (!p) return;
  const isAuto = p.kinds?.chat === m, conn = p.connections.find(c => c.enabled);
  modal(`${mHead(`<span class="mono" style="font-size:15px">${esc(p.alias)}/${esc(m)}</span>`, isAuto ? `Đây là model của ${esc(p.name)} được dùng khi client gọi “auto”.` : `Model của ${esc(p.name)}.`)}
    <div class="row" style="margin-bottom:8px">
      <button class="btn ${isAuto ? "" : "primary"}" id="mmAuto" ${isAuto ? "disabled" : ""}>${icon("check")}Dùng cho auto</button>
      <button class="btn" id="mmTest" ${conn ? "" : "disabled title=\"Chưa có tài khoản đang bật\""}>Gọi thử</button>
      <button class="btn" id="mmCopy">${icon("copy")}Copy tên</button>
      <button class="btn danger" id="mmDrop">Bỏ model</button></div>
    <div class="foot"><button class="btn ghost" onclick="closeModal()">Đóng</button></div>`, d => {
    d.querySelector("#mmAuto").onclick = run(async () => {
      const cur = await freshProvider(pid);
      await api("/admin/api/providers", { body: { id: pid, options: { ...(cur.options || {}), auto_model: m } } });
      closeModal(); toast(`Khi gọi auto, ${p.name} sẽ dùng ${m}`); loadProviders();
    });
    const tb = d.querySelector("#mmTest");
    tb.onclick = run(() => busy(tb, "Đang gọi…", async () => { testMsg(await api(`/admin/api/connections/${conn.id}/test`, { body: { model: m } })); }));
    d.querySelector("#mmCopy").onclick = () => copyText(`${p.alias}/${m}`);
    d.querySelector("#mmDrop").onclick = run(async () => {
      if (!confirm(`Bỏ ${m} khỏi ${p.name}? Có thể thêm lại bằng “+ model”.`)) return;
      const cur = await freshProvider(pid), opts = { ...(cur.options || {}) };
      for (const k of ["auto_model", "image_chat_model"]) if (opts[k] === m) delete opts[k];
      await api("/admin/api/providers", { body: { id: pid, models: cur.models.filter(x => x !== m), options: opts } });
      closeModal(); toast(`Đã bỏ ${m}`); loadProviders();
    });
  });
};
// ---------------------------------------------------------------- provider forms
function providerForm(p) {
  const o = p.options || {};
  modal(`${mHead(`Sửa ${esc(p.name)}`)}
    <div class="form-grid">
      <label class="f"><span>Tên hiển thị</span><input type="text" id="pfName" value="${esc(p.name)}"></label>
      ${p.type === "openai" ? `<label class="f"><span>Tiền tố model</span><input type="text" id="pfAlias" value="${esc(p.alias)}"><div class="hint">Client gọi ${esc(p.alias)}/${esc(p.models[0] || "model")}</div></label>` : "<span></span>"}
    </div>
    ${p.type === "openai" ? `<label class="f"><span>Base URL</span><input type="text" id="pfUrl" value="${esc(p.base_url)}"><div class="hint">Phần đứng trước /chat/completions</div></label>` : ""}
    <label class="f"><span>Model (mỗi dòng một model)</span><textarea id="pfModels" style="min-height:110px">${esc(p.models.join("\n"))}</textarea></label>
    ${p.type === "openai" || p.type === "codex" ? `<div class="row" style="margin:-6px 0 10px"><button class="btn sm" id="pfFetch">${icon("refresh")}Lấy danh sách từ nguồn</button></div><div id="pfFetched" class="chips" style="margin-bottom:12px;max-height:150px;overflow:auto"></div>` : ""}
    <details style="margin-bottom:14px"><summary>Nâng cao</summary><div style="margin-top:12px">
      <label class="f"><span>Model dùng khi gọi auto</span><select id="pfAuto">${p.models.map(m => `<option ${(o.auto_model || p.models[0]) === m ? "selected" : ""}>${esc(m)}</option>`).join("")}</select></label>
      ${p.type === "gemini_web" ? `<label class="switch"><input type="checkbox" id="pfTemp" ${o.temporary_chats !== false ? "checked" : ""}><span>Chat tạm<small>Không lưu hội thoại vào lịch sử tài khoản Google.</small></span></label>` : ""}
      ${p.type === "copilot" ? `<div class="form-grid">
        <label class="f"><span>Loại tài khoản</span><select id="pfLicense"><option value="Premium" ${o.license !== "Free" ? "selected" : ""}>Premium (Copilot Pro / Microsoft 365)</option><option value="Free" ${o.license === "Free" ? "selected" : ""}>Free (tài khoản thường)</option></select></label>
        <label class="f"><span>Số lượt đồng thời mỗi tài khoản</span><input type="number" id="pfConc" min="1" max="4" value="${esc(String(o.max_concurrency || 1))}"><div class="hint">Copilot chịu kém request song song; 1 là an toàn.</div></label></div>
        <label class="switch"><input type="checkbox" id="pfReason" ${o.include_reasoning !== false ? "checked" : ""}><span>Trả về tóm tắt suy nghĩ<small>Chế độ deep gửi phần suy luận dưới dạng reasoning_content.</small></span></label>` : ""}
      ${p.type !== "gemini_web" && p.type !== "copilot" ? `<div class="form-grid">
        ${p.type === "openai" ? `<label class="f"><span>Model embedding</span><input type="text" id="pfEmb" value="${esc(o.embedding_model ?? "")}" placeholder="${esc(p.kinds?.embeddings || "tự nhận diện")}"></label>` : "<span></span>"}
        <label class="f"><span>Model tạo ảnh</span><input type="text" id="pfImg" value="${esc(o.image_model ?? "")}" placeholder="${esc(p.kinds?.images || "tự nhận diện")}"></label></div>` : ""}
      ${p.type === "openai" ? `<label class="f"><span>Khi có nhiều key</span><select id="pfStrategy">
        <option value="round_robin" ${o.account_strategy !== "fill_first" ? "selected" : ""}>Xoay vòng đều giữa các key</option>
        <option value="fill_first" ${o.account_strategy === "fill_first" ? "selected" : ""}>Dùng hết key đầu rồi mới sang key sau</option></select></label>` : ""}
    </div></details>
    <div class="foot">${!p.builtin ? `<button class="btn danger left" id="pfDel">Xóa nguồn</button>` : ""}<button class="btn" onclick="closeModal()">Hủy</button><button class="btn primary" id="pfSave">Lưu thay đổi</button></div>`, m => {
    m.querySelector("#pfSave").onclick = run(async () => {
      const body = { id: p.id, name: $("#pfName").value, models: $("#pfModels").value }, opts = { ...o };
      if ($("#pfAlias")) body.alias = $("#pfAlias").value;
      if ($("#pfUrl")) body.base_url = $("#pfUrl").value;
      if ($("#pfStrategy")) opts.account_strategy = $("#pfStrategy").value;
      if ($("#pfAuto")?.value) opts.auto_model = $("#pfAuto").value;
      if ($("#pfTemp")) opts.temporary_chats = $("#pfTemp").checked;
      if ($("#pfLicense")) opts.license = $("#pfLicense").value;
      if ($("#pfConc")) opts.max_concurrency = Math.max(1, Math.min(4, +$("#pfConc").value || 1));
      if ($("#pfReason")) opts.include_reasoning = $("#pfReason").checked;
      for (const [id, k] of [["#pfEmb", "embedding_model"], ["#pfImg", "image_model"]]) {
        const el = $(id); if (!el) continue; if (el.value.trim()) opts[k] = el.value.trim(); else delete opts[k];
      }
      body.options = opts;
      await api("/admin/api/providers", { body }); closeModal(); toast("Đã lưu thay đổi"); loadProviders();
    });
    const f = m.querySelector("#pfFetch");
    if (f) f.onclick = run(() => busy(f, "Đang lấy…", async () => {
      const r = await api(`/admin/api/providers/${p.id}/fetch-models`, { body: {} });
      $("#pfFetched").innerHTML = r.models.map(x => `<button class="chip" title="Bấm để thêm">${esc(x)}</button>`).join("") || `<span class="muted">Không có model</span>`;
      $$("#pfFetched .chip").forEach(ch => ch.onclick = () => {
        const ta = $("#pfModels"), list = ta.value.split("\n").map(s => s.trim()).filter(Boolean);
        if (!list.includes(ch.textContent)) { list.push(ch.textContent); ta.value = list.join("\n"); } ch.style.opacity = .4; });
      toast(`Có ${r.models.length} model, bấm vào model để thêm`);
    }));
    const del = m.querySelector("#pfDel");
    if (del) del.onclick = run(async () => { if (!confirm("Xóa nguồn này và toàn bộ tài khoản của nó?")) return;
      await api(`/admin/api/providers/${p.id}`, { method: "DELETE" }); closeModal(); toast("Đã xóa nguồn"); loadProviders(); });
  });
}
window.editProvider = id => providerForm(providers.find(p => p.id === id));
$("#addCustom").onclick = () => modal(`${mHead("Nguồn tùy chỉnh", "Dùng cho mọi API tương thích OpenAI. Để trống ô model thì UniRouter tự lấy danh sách.")}
  <label class="f"><span>Tên</span><input type="text" id="qpName" placeholder="vd: API của tôi"></label>
  <label class="f"><span>Base URL</span><input type="text" id="qpUrl" placeholder="https://api.example.com/v1"></label>
  <label class="f"><span>API key</span><input type="password" id="qpKey" autocomplete="off" placeholder="sk-..."></label>
  <label class="f"><span>Model (tùy chọn)</span><textarea id="qpModels" style="min-height:60px"></textarea></label>
  <div class="foot"><button class="btn" onclick="closeModal()">Hủy</button><button class="btn primary" id="qpSave">Thêm nguồn</button></div>`, m => {
  const b = m.querySelector("#qpSave");
  b.onclick = run(() => busy(b, "Đang thêm…", async () => {
    const r = await api("/admin/api/providers/quick", { body: { name: $("#qpName").value, base_url: $("#qpUrl").value, models: $("#qpModels").value, api_key: $("#qpKey").value } });
    closeModal();
    if (!r.models.length) toast(`Đã thêm nguồn nhưng chưa có model${r.error ? " (" + r.error + ")" : ""}. Bấm Sửa để nhập model.`, true);
    else if (r.test && !r.test.ok) toast(`Đã thêm nguồn nhưng gọi thử lỗi: ${r.test.error}`, true);
    else toast(`Đã thêm nguồn với ${r.models.length} model. Gọi bằng ${r.alias}/tên-model hoặc auto.`);
    loadProviders();
  }));
});

async function refreshModelOptions() {
  try {
    if (!providers.length) providers = (await api("/admin/api/providers")).data;
    if (!combos.length) combos = (await api("/admin/api/combos")).data;
  } catch (e) { return; }
  const opts = ["auto", ...combos.map(c => c.name), ...providers.filter(p => p.enabled).flatMap(p => p.models.map(m => `${p.alias}/${m}`))];
  $("#modelOptions").innerHTML = opts.map(o => `<option value="${esc(o)}">`).join("");
}
