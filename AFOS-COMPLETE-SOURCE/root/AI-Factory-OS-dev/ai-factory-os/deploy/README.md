# Triển khai staging

Mẫu systemd tổng quát là `ai-factory-os.service`; unit staging dành riêng host hiện tại là `ai-factory-os-staging.service`. Cả hai dùng Supervisor và doctor ExecCondition. Tên unit độc lập với service cũ. Không cài đặt bản này lên /opt/ai-factory hoặc /var/lib/ai-factory đang tồn tại.

## Chạy thử local

Xem README và dùng demo không có key. Sau khi Gate Fedora pass, chuẩn bị bản live với tài khoản Linux riêng không root, thư mục state riêng 0700, mã và native Codex đã được owner xem xét.

Cấu hình mẫu: `examples/live.example.toml`. Sửa đường dẫn binary/secret để phù hợp staging. API key nhập bằng terminal ẩn và lưu file trên máy staging. Không copy key từ chat hoặc qua code. Token Telegram staging phải là bot riêng để tránh hai chương trình cùng long poll bot cũ.

Nếu dùng native binary cùng các cờ Codex đã xác minh, lệnh chạy ở user staging là:

```bash
./af --state "$HOME/.local/state/ai-factory-os-staging" --config /path/to/staging.toml project test-project --goal "Build and verify a tiny Python example"
./af --state "$HOME/.local/state/ai-factory-os-staging" --config /path/to/staging.toml run
```

**Lệnh run ở chế độ live có thể tốn credit vì tự tạo việc.** Xác nhận ngân sách request và cấu hình trước khi chạy; có thể đặt giới hạn nhỏ để nghiệm thu. Preflight bắt buộc và không có fallback. Dùng mode mock nếu chưa cấp quyền gọi API.

## Mẫu dịch vụ

Tài khoản ai-factory-os dành riêng; ứng dụng tại /opt/ai-factory-os, config tại /etc/ai-factory-os, state tại /var/lib/ai-factory-os. Mẫu unit dùng NoNewPrivileges, ProtectSystem, ProtectHome, CPU/RAM/pid limit. Quyền file secret 0600 và thuộc user ai-factory-os. Cần kiểm tra chính sách SELinux/AppArmor tại staging. Nếu bwrap bị chặn, xác định điều kiện unprivileged user namespace và cơ chế bảo vệ phù hợp từ quản trị viên. Không tắt hardening hoặc SELinux/AppArmor để cho qua.

Sau khi quản trị viên đã cài các file đúng vị trí, tạo account, đặt config và nghiệm thu staging, có thể cài unit bằng quy trình release có rollback. Mẫu không tự thực hiện bước này. Không restart dịch vụ AI-Factory cũ và không reboot VPS.

## Vận hành

### Supervisor local độc lập terminal

```bash
./af --state /path/to/new-private-state --config /path/to/mock.toml background
./af --state /path/to/new-private-state --config /path/to/mock.toml health
```

`background` tách supervisor và controller sang session process riêng, đóng stdin/stdout/stderr, chỉ báo sẵn sàng sau preflight, giữ exclusive lock và đăng ký controller; không chờ tick hoặc task đầu hoàn tất. Supervisor tự chạy lại controller khi exit lỗi, giữ nguyên state, Task ID, Session ID và ledger. `max_controller_starts` (mặc định 3) tính cả lần chạy đầu, lưu bền trong SQLite qua cả lần khởi động lại supervisor; `controller_restart_seconds` (mặc định 2) giới hạn tốc độ retry. Hết ngân sách sẽ dừng và hiện `supervisor_exhausted` trong health; operator có thể xét tăng cap trong config, không xóa lịch sử. Không tự chạy lại sau graceful exit.

Gửi SIGTERM tới `supervisor_pid` được trả về để dừng cả controller có kiểm soát. `stopall` chỉ dừng queue, supervisor còn sống. Supervisor dùng lock riêng để chặn trùng và từ chối start nếu direct runner đang giữ controller lock. Live luôn từ chối root và giữ preflight/isolation hiện có. Unit staging hiện đã linked nhưng inactive/chưa enable; doctor chặn khởi động do isolation và secret chưa đạt. Chưa chứng minh SSH disconnect hoặc 24h; không reboot để nghiệm thu.

Harness offline chỉ tạo thư mục mới, dùng mock, chạy có giới hạn và tự dừng:

```bash
PYTHONPATH=src python3 -m ai_factory.acceptance --directory /path/to/new-evidence-directory
```

`report.json` ghi kết quả launcher thoát, process độc lập, kill/restart, khôi phục task/candidate/ledger và graceful stop. Request trong fault fixture là metadata mô phỏng, không gọi provider. Harness từ chối thư mục đã tồn tại và không nhận config live.

Status, logs và backup dùng cùng config/state. Để gửi lệnh Telegram, cấu hình token file và owner_id. Bật auto_backup nếu đã kiểm tra dung lượng. Backup local không bảo vệ mất cả VPS, cần đích off-VPS riêng.

Dừng/chuyển release bằng systemctl của unit mới dưới quyền owner. Thu thập checkpoint và backup trước thay đổi. Khôi phục backup vào state mới với restore-copy và chọn state sau khi verify; không ghi đè live state tự động.

## Trạng thái staging 2026-12-24

User đã cho phép provisioning và triển khai staging trong dự án. Account `afos-staging` (UID995/GID987, nologin) và `.staging/state` riêng 0700 đã tạo. Unit staging bind source/config/native ELF read-only vào `/run/afos` và state read-write; account không được traverse `/root`. Cấu hình mẫu `staging.example.toml` chưa có secrets. Không dùng mẫu tổng quát để ghi đè unit staging hoặc cài đặt cũ.

Unit thật đã chạy doctor: non-root và AF_UNIX PASS, Bubblewrap/native Codex FAIL; Orimise secret chưa cấp, Telegram chưa cấu hình. ExecStart bị chặn, SQLite không đổi. ProtectKernelTunables tạo locked proc mounts xung đột với fresh proc Bubblewrap trên host này; không được bỏ hardening để cho qua. Evidence và phạm vi tại `../evidence/staging-20261224/README.md`. Chỉ enable/chạy liên tục sau local preflight và nghiệm thu bounded live đạt.
