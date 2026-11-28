// Tab Cài đặt và cấu hình mẫu cho client.
// Các file admin/*.js là script thường (không phải ES module) dùng chung một phạm vi toàn cục, nạp theo thứ tự
// trong admin.html: core.js trước, admin.js cuối. Hàm được gọi từ onclick trong HTML gắn vào window.
"use strict";
// ---------------------------------------------------------------- snippets + settings
function snippets(key) {
  const base = location.origin, k = esc(key || "sk-uni-…");
  const block = (title, sub, code) => `<div style="margin-bottom:16px"><div class="row between" style="margin-bottom:6px"><div><b>${title}</b> <span class="muted" style="font-size:12.5px">${sub}</span></div>
    <button class="btn sm ghost" onclick="copyText(this.parentNode.nextElementSibling.textContent)">${icon("copy")}Copy</button></div><div class="code">${code}</div></div>`;
  return block("Bot / OpenAI SDK", "Telegram, Discord, n8n, Dify…", `base_url = ${esc(base)}/v1\napi_key  = ${k}\nmodel    = auto`)
    + block("Claude Code", "biến môi trường", `export ANTHROPIC_BASE_URL=${esc(base)}\nexport ANTHROPIC_AUTH_TOKEN=${k}\nexport ANTHROPIC_MODEL=auto`)
    + block("Codex CLI", "~/.codex/config.toml", `model = "auto"\nmodel_provider = "unirouter"\n[model_providers.unirouter]\nname = "UniRouter"\nbase_url = "${esc(base)}/v1"\nenv_key = "UNIROUTER_API_KEY"\nwire_api = "responses"`)
    + block("Gemini web", "chat qua tài khoản Google, có tìm kiếm web", `model = gmw/gemini-flash   # hoặc gmw/gemini-pro, gmw/gemini-thinking\n# không hỗ trợ tool calling: request có tools sẽ tự chuyển sang nguồn khác`)
    + block("Microsoft Copilot", "chat qua tài khoản Microsoft, có tìm kiếm web và tạo ảnh", `model = cp/copilot-auto   # hoặc cp/copilot-quick, cp/copilot-deep (suy luận, có reasoning_content)\n# hậu tố -low/-high như ChatGPT cũng được: cp/copilot-auto-high; không hỗ trợ tool calling`)
    + block("Kiểm tra nhanh", "curl", `curl ${esc(base)}/v1/chat/completions -H "Authorization: Bearer ${k}" \\\n  -H "Content-Type: application/json" -d '{"model":"auto","messages":[{"role":"user","content":"Xin chào"}]}'`)
    + `<p class="hint">Model <span class="mono">auto</span> tự dùng mọi nguồn đã thêm, gặp lỗi hoặc hết hạn mức thì chuyển sang nguồn kế tiếp. Có thể thay bằng tên combo hoặc <span class="mono">tiền_tố/model</span>.</p>`;
}
const loadSettings = run(async () => {
  const s = (await api("/admin/api/settings")).data;
  $("#sDefault").value = s.default_model || ""; $("#sFallback").checked = !!s.unknown_model_fallback; $("#sRtk").checked = !!s.rtk_enabled;
  $("#sThr").value = s.breaker_threshold; $("#sCool").value = s.breaker_cooldown; $("#sDays").value = s.usage_retention_days; $("#sRows").value = s.usage_max_rows; $("#sHourly").value = s.hourly_retention_days ?? 90;
  refreshModelOptions(); $("#howto").innerHTML = snippets(null);
});
$("#saveSettings").onclick = run(async () => {
  await api("/admin/api/settings", { body: { default_model: $("#sDefault").value, unknown_model_fallback: $("#sFallback").checked,
    rtk_enabled: $("#sRtk").checked, breaker_threshold: +$("#sThr").value, breaker_cooldown: +$("#sCool").value,
    usage_retention_days: +$("#sDays").value, usage_max_rows: +$("#sRows").value, hourly_retention_days: +$("#sHourly").value } });
  toast("Đã lưu cài đặt");
});
