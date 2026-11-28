#!/bin/sh
# Chạy với quyền root chỉ để sửa quyền thư mục dữ liệu (volume/bind mount ./data do Docker tạo hoặc do bản cũ chạy
# bằng root để lại thường thuộc root), rồi hạ xuống user "unirouter" (uid 10001) để chạy app.
set -e
if [ "$(id -u)" = "0" ]; then
  dir="${DATA_DIR:-/app/data}"
  mkdir -p "$dir"
  chown -R 10001:10001 "$dir" 2>/dev/null || echo "Cảnh báo: không đổi được quyền $dir; app có thể không ghi được dữ liệu" >&2
  exec setpriv --reuid=10001 --regid=10001 --clear-groups "$@"
fi
exec "$@"
