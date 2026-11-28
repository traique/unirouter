// Khởi động: kiểm tra phiên đăng nhập, mở tab đã lưu, tự làm mới Tổng quan.
// Các file admin/*.js là script thường (không phải ES module) dùng chung một phạm vi toàn cục, nạp theo thứ tự
// trong admin.html: core.js trước, admin.js cuối. Hàm được gọi từ onclick trong HTML gắn vào window.
"use strict";
// ---------------------------------------------------------------- start
async function start() {
  let me;
  try { me = await (await fetch("/admin/api/me")).json(); } catch (e) { showLogin("Không kết nối được máy chủ UniRouter."); return; }
  if (me.version) $("#loginVer").textContent = "Phiên bản " + me.version;
  if (!me.authenticated) { showLogin(me.enabled === false ? "Trang quản trị đang tắt. Đặt biến môi trường ADMIN_PASSWORD rồi khởi động lại." : ""); return; }
  $("#login").classList.add("hide"); $("#app").classList.remove("hide");
  let tab = "overview"; try { tab = localStorage.getItem("uni-tab") || tab; } catch (e) { /* bỏ qua */ }
  openTab(tab);
}
setInterval(() => { if (current === "overview" && !document.hidden && !$("#app").classList.contains("hide") && !$("#modalRoot").innerHTML) loadOverview(); }, 30000);
start();
