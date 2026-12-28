# Nghiệm thu và các điều kiện trước khi chạy live

## Bằng chứng trong gói 0.1.0

- Bộ kiểm thử unittest: xem TEST_RESULTS.txt. Test dùng SQLite thật, file thật, process thật, fake Orimise HTTP và Telegram.
- Demo queue trống tự tạo task, viết chương trình và chạy 1 unit test fixture trên một bản sao sạch bằng Python thật.
- Kiểm thử 5 phiên khác UUID trong cùng task/attempt; no-progress dừng sau hai phiên, tự tạo repair, resume ID ban đầu, giữ ledger xuyên phiên.
- Kiểm thử lock, recovery từ DB, pause/cancel/stopall, retry backoff, request cap, API auth gate, dedup, owner Telegram và replays.
- Kiểm thử full local backup, restore-copy, hash tampering, disk gate và retention.
- Kiểm thử tác vụ mock hoàn thành sau khi tiến trình launcher thoát, có PID riêng. Đây không phải nghiệm thu SSH thật hoặc systemd trên VPS.
- Unix socket integration bị skip khi môi trường cấm AF_UNIX. Logic handler và API adapter được kiểm thử mô phỏng riêng. Không có kết nối Orimise thật trong lượt tạo gói.
- Thử Bubblewrap --unshare-all trên môi trường tạo gói thất bại vì NETLINK_ROUTE operation not permitted. Không hạ sandbox để làm test pass.
- Unit systemd mẫu đã kiểm cú pháp với systemd-analyze verify, chưa cài hoặc start.
- Không gửi Telegram thật và không địa chỉ hóa các task #4, #6, #8, #10 của hệ thống cũ.

## Gate trên Fedora (bắt buộc trước live)

1. Chạy tất cả tests, bao gồm Unix socket integration, bằng user thường. Xác nhận no unexpected skip.
2. Xác minh native Codex binary và phiên bản hỗ trợ các tham số. Kiểm tra bwrap preflight, namespace, đường dẫn credential không nhìn thấy, mạng ngoài không truy cập được, loopback bridge hoạt động. Không fallback sandbox.
3. Chạy Codex qua API giả lập cục bộ để thử session, HTTP 413/provider context, SSE, quota, timeout, crash. Bổ sung test integration thật cho gateway + CLI.
4. Kiểm tra owner Telegram trong task dài, người gửi lạ, replay, pause, resume, stopall ở bot staging.
5. Kiểm thử kiểm soát disk thực và snapshot; backup/restore; khôi phục process bị kill; chứng minh không tạo trùng.
6. Chỉ với sự cho phép của owner, thực hiện một task Orimise thật ngắn, kiểm tra usage và ledger. Không log raw request/response. Kiểm tra context model thật và xác minh khả năng tương thích compaction.
7. Để Controller tự tạo task thứ hai khi queue trống. Phải có bằng chứng task và kiểm thử host độc lập. Nếu thử lỗi, dùng fault injection có kiểm soát.
8. Chạy staging 24h. Sau khi có bằng chứng mới khi ngắt SSH thật mới xác nhận độc lập Fedora; recovery reboot phải xin phép và thử riêng.
9. Chỉ triển khai production sau khi security review, backup ngoài VPS, rollback, quota filesystem và acceptance có bằng chứng.

Các mục chưa chạy không được đổi thành PASS chỉ bằng việc sửa tài liệu.

## Trạng thái mới nhất — 2026-12-25

- Source checkpoint `767ffc7`, kế thừa toàn bộ `3156894` và patch provider/recovery `1edf956`. Regression chạy lại: **92 PASS, 0 SKIP**, 21.678s. Test HTTPS recovery dùng provider giả lập cùng SQLite/controller thật; không thay thế nghiệm thu native/API.
- `evidence/execution-host-20261225.json`: phiên hiện tại root UID/GID 0, repo và Git writable, systemd truy cập được. Giới hạn trong `execution-boundary-20261225.json` chỉ còn là lịch sử. Systemd degraded do duy nhất `rc-local.service` exit 2; staging inactive/dead, MainPID 0, không failed. Không sửa dịch vụ ngoài staging.
- `evidence/staging-20261225/bwrap-readonly-proc-ready.json`: controller UID 995, đầy đủ hardening PASS; UID map `0 995 1` và namespace user/mnt/pid/net riêng PASS. Fresh readonly proc mount vẫn **FAIL, EPERM**. Probe cũ đọc info-fd trước child_ready gặp race; không dùng kết quả đó để kết luận UID mapping hỏng. Không sửa sandbox/AppArmor hoặc dùng host proc thay fresh proc.
- `systemd-analyze verify` cả hai unit và `git diff --check`: PASS. Staging chưa start/enable; doctor vẫn là gate bắt buộc, không reset SQLite hoặc budget.
- Chưa nghiệm thu Self-Bootstrapping live, Orimise/native Codex, recovery bằng native Codex, Telegram, ngắt SSH hoặc soak 24h; Production **NOT_RUN**. Không xác nhận tắt Fedora. Backup ngoài VPS **PENDING**, được phép hoãn nhưng không được tính PASS.
- Quyền staging/API/Telegram đã có. Còn cần giải pháp fresh proc giữ nguyên bảo vệ và thông tin vị trí credential staging/Telegram IDs; không tự tìm trong cài đặt cũ, không lưu giá trị secret vào evidence.

## Bằng chứng bổ sung 2026-12-24

- `evidence/local-background-20261224/report.json`: PASS local process, launcher thoát → SIGKILL controller → supervisor tự restart → khôi phục cùng task/candidate/ledger → graceful stop. Request lỗi trong harness là metadata fixture, không phải API thật. Chưa đủ soak/SSH/native Codex acceptance.
- 62 unittest PASS, 0 SKIP ở bước 04. `test_context_recovery.py` dùng Python subprocess + Unix HTTP thật, provider và Codex output mô phỏng: gần byte envelope và lỗi context tạo phiên mới cùng task/attempt; stale/request cap không bị reset.

## Self-Bootstrapping — checkpoint 9412f29

- **69 unittest PASS, 0 SKIP**, 19.423s: `evidence/self-bootstrap-20261224/unittest.log`. Bao gồm recovery/caps, readiness và mất Supervisor. Token/context usage trong các test là fixture, chưa phải Codex/model thật.
- `evidence/self-bootstrap-20261224/report.json`: **PASS offline**, 1.621s. Launcher thoát, controller còn sống, tự restart sau SIGKILL, giữ task/candidate/session/ambiguous request, graceful stop. Process và SQLite thật; Codex/provider/request mô phỏng. Harness đã dừng Supervisor; `health_after_stop.healthy=false` là kết quả đúng.
- `preflight-short-state.json`: probe ngoài tool sandbox qua operator boundary, **Unix socket và Bubblewrap PASS**. Probe socket dài 117 byte trước đó thất bại vì AF_UNIX path length; đường dẫn ngắn 81 byte PASS. Probe root/config chưa cấp secret không thay thế preflight staging non-root.
- **Codex + Orimise thật: NOT_RUN**. Chờ tài khoản non-root, config staging/secret 0600 và native Codex được xác minh. Chưa chạy Supervisor live nền và chưa bàn giao phát triển còn lại. Quyền staging/Orimise đã có; không dùng credential của cài đặt cũ.
- Native context compaction, SSH disconnect, systemd, reboot, 24h và Production vẫn **NOT_RUN**. Không suy ra các mục này từ regression hoặc harness ngắn.

## Staging non-root — sau checkpoint 4bdb3e9

- Probe sửa `sandbox-v2.json` chạy thật với đầy đủ hardening: protected proc readonly PASS; worker/native/nested sandbox FAIL với proc EPERM. Network requests0; không phải native/live acceptance PASS.
- Regression kế thừa **72 PASS, 0 SKIP**, 19.274s (`TEST_RESULTS.txt`). Native tool sandbox preflight có unittest mock, chưa có native acceptance PASS.
- Account/state/unit staging riêng đã provision thật. Unit linked, inactive/chưa enable. Doctor chặn Supervisor trước API/controller start; SQLite logical hashes không đổi. Đây là **PASS fail-closed**, không phải PASS live bootstrapping.
- Native Bubblewrap/Codex staging **FAIL**, fresh proc EPERM dưới đầy đủ hardening; secret Orimise chưa cấp, Telegram chưa cấu hình. Evidence: `evidence/staging-20261224/`. Các kết quả cũ được giữ nguyên với caveat probe.
- Quyền staging/Orimise/Telegram nghiệm thu đã có. Chờ credentials hợp lệ và giải pháp sandbox giữ bảo vệ. Live provider/Telegram, native context recovery, độc lập SSH và 24h vẫn **NOT_RUN**. Chưa gửi thông báo có thể tắt Fedora.

Diagnostic `ProcSubset=pid` cũng **FAIL**: bảo vệ kernel proc paths bằng ẩn vẫn giữ, nhưng Bubblewrap cần overflowuid không còn nhìn thấy. Evidence `evidence/staging-20261224/proc-subset.json`; không áp dụng vào unit. Regression mới nhất **72 PASS, 0 SKIP**, 19.191s; không thay thế nghiệm thu live/native.

## 2026-12-25 — caveat proc topology và live readiness

- Bảo toàn patch diagnostic kế thừa và bổ sung bằng chứng topology allowlist: UID mapping và bốn namespace PASS; child sau detach không còn proc mount. Mountinfo không expose locked flags. Original Bubblewrap mount trước final detach, nên post-detach Python mount EPERM không xác định nguyên nhân lỗi original. Nguyên nhân fresh proc EPERM vẫn chưa xác định.
- Kiểm tra metadata staging config: live Orimise/native Codex đúng; key file cấu hình chưa tồn tại; Telegram token path/owner chưa có. Không mở credential, không tìm cài đặt cũ, không gọi API/Telegram.
- Host vẫn root/Git writable/systemd reachable; chỉ rc-local failed, staging inactive/dead. Không sửa unit/runtime/AppArmor hoặc start Supervisor.

## 2026-12-25 — kernel mount visibility trace

- Probe Bubblewrap original-style dưới đầy đủ hardening, UID995, không bind source/config/state/credential, mạng riêng: fresh proc FAIL EPERM. BPF chỉ thu scalar return codes cho UID995/comm=bwrap: `mount_too_revealing` trả 1 tại lỗi; các `apparmor_sb_mount` quan sát được trả 0. Xem `evidence/staging-20261225/proc-kernel-trace.json`. Đây là bằng chứng kernel visibility từ chối mount; chưa xác định readonly/atime/locked-child cụ thể, không suy rộng loại trừ mọi LSM.
- Regression: **92 PASS, 0 SKIP**, 21.507s; không thay thế live acceptance. Tracer và transient probe đã kết thúc. Không thay sandbox/AppArmor/runtime, không gọi API hoặc Telegram.

## 2026-12-25 — xác định nhánh locked-child của proc visibility

- Bảo toàn hai file diagnostic kế thừa: `deploy/trace_proc_visibility.bt` và `evidence/staging-20261225/proc-visibility-branch.json`. Trace giới hạn 10s, UID995/comm=bwrap, chỉ scalar, không đọc credential hoặc gọi mạng.
- Kernel `mount_too_revealing` gọi kiểm tra locked-child directory: một inode rỗng PASS, inode tiếp theo không rỗng dẫn đến visibility=1 và Bubblewrap proc EPERM. Chưa xác định path cụ thể; không quy lỗi UID mapping hoặc mọi LSM.
- Regression thu hồi từ session kế thừa: **92 PASS, 0 SKIP**, 21.628s (`.staging/regression-current.log`). Live API/native/Telegram/SSH acceptance chưa đạt. Không thay runtime/unit/AppArmor hoặc dịch vụ cũ.

## 2026-12-25 — checkpoint thử nghiệm proc alias

- Bảo toàn `proc-alias.json` (harness lỗi 226/NAMESPACE vì đường dẫn state chưa được bind) và `proc-alias-corrected.json` (harness chạy thật, equivalence gate FAIL). Alias readonly nhưng metadata khác ở mọi path có mặt; chưa xác định trường khác biệt. Gate dừng trước worker/native, không áp dụng alias vào runtime.
- Root/UID0 và systemd đã kiểm tra lại; chỉ rc-local.service failed, staging inactive/dead, Result=success, MainPID=0. Không can thiệp dịch vụ khác, credential, API hoặc Telegram.
- Đây là checkpoint bằng chứng chẩn đoán, chưa thay đổi implementation; regression 92 PASS/0 SKIP kế thừa, chưa chạy lại trong bước này.

## 2026-12-25 — loại proc alias mất masks

- Bảo toàn patch metadata allowlist và `evidence/staging-20261225/proc-alias-metadata.json` kế thừa. Alias readonly nhưng bỏ masks: kallsyms mode0000/unreadable →0444/readable; kcore0000 →0400; binfmt_misc khác inode/mode. Gate FAIL trước worker/native, không dùng runtime. Không đọc nội dung proc/credential.
- Host kiểm tra lại root UID/GID0; chỉ rc-local.service failed, staging inactive/dead, Result=success, MainPID=0. Không sửa dịch vụ khác hoặc AppArmor.
- UID mapping và namespaces đã PASS; kernel locked-child visibility là blocker fresh proc đã xác minh. Live API/native context/crash/SSH/Telegram vẫn NOT_RUN; chưa thể bàn giao Controller hoặc báo tắt Fedora.
