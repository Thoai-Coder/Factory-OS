# Roadmap

## Cập nhật 2026-12-28 — regression non-root

- Sửa `gateway.Handler.do_POST()` để tương thích route fixture cũ khi server
  không có `payload_limit()`, đồng thời giữ boundary adaptive trên `Gateway`.
- Full regression dưới tài khoản non-root `afos-staging` đạt **1836/1836
  PASS**, 0 FAIL, 0 ERROR trong 82.711 giây. Focused gateway/socket/adaptive
  đạt **14 PASS**.
- Đây là bằng chứng unittest offline/local. Native Codex LIVE, Telegram LIVE,
  deploy, offsite thật và soak 24 giờ vẫn `NOT_RUN` hoặc chờ operator boundary.

## V9.3B/V9.4 — trusted completion và reporting

- Completion contract gắn Task ID, Session ID, Attempt và candidate digest;
  chỉ independent verifier mới cấp `VERIFIED`. State gồm `VERIFIED`, `MOCK`,
  `REVIEW_REQUIRED`, `UNKNOWN`, `FAILED`, `INTERRUPTED`.
- Migration SQLite transactional/idempotent, có failure injection.
- Reporting qua outbox/safe_notification/`/task ID` không dùng nhãn tự khai.
- blockers hiện tại: AF_UNIX `EPERM` và native Bubblewrap trong sandbox;
  chờ host regression và CodexRunner thật trước khi xem xét V9.5/V9.6.


| Mốc | Công việc | Trạng thái |
|---|---|---|
| 0.1 | Nền tảng Controller, queue, memory, checkpoints, mock demo, adapter và test | Có code, nghiệm thu offline một phần |
| 0.2 | Codex/Bubblewrap/Orimise thật và context recovery | Chờ staging, không có bằng chứng live |
| 0.3 | Web search adapter, DAG kế hoạch, research/evaluation và multi-project fairness | Adapter Wikipedia opt-in và fairness có kiểm thử offline; live web search chưa chạy |
| 0.4 | Git worktrees/release, approval, rollback và runtime quotas | Có code và kiểm thử offline; cổng live/deploy chưa chạy |
| 0.5 | Telegram thật, backup ngoài, failure injection, vận hành 24h | Có code offline/local cho điều khiển, backup và fault harness; live/24h chưa nghiệm thu |
| 1.0 | Production acceptance, import YouTubePilot AI | Chưa hoàn thành |

Mỗi mốc phải có kiểm thử và bằng chứng độc lập. Phát triển ở repo mới trên Fedora. Hệ thống cũ tiếp tục tồn tại cho tới khi owner quyết định chuyển đổi.

## Cập nhật staging readiness — 2026-12-27

- Hardening retention backup đã hoàn tất ở mức offline/local. Retention xác
  minh toàn bộ snapshot trước khi xóa và fail-closed trước symlink, manifest
  hỏng hoặc SQLite hỏng. Chưa phải nghiệm thu backup staging thật.

- Baseline host được xác nhận ở checkpoint `15289f3` với **1765/1765 PASS**.
  Lượt chạy trong Codex sandbox đạt **1655 PASS, 66 FAIL, 44 ERROR** và giữ
  trạng thái **BLOCKED** do AF_UNIX/native sandbox.
- Đã lập evidence mới tại `evidence/staging-20261227/`. Evidence không chứa
  credential value, API request hoặc Telegram message.
- Unit staging đang linked tới repo cũ dưới `/root/AI-Factory-OS-dev`. Đã tạo
  `deploy/ai-factory-os-staging.candidate.service` với source path hiện tại.
  Candidate chỉ để operator review, chưa cài hoặc start.
- Offline process harness PASS cho SIGKILL, restart, durable IDs, ambiguous
  request, graceful stop và SQLite integrity. Telegram, provider recovery,
  backup/restore và budget suites đều là MOCK/OFFLINE.
- Native Codex, Telegram LIVE, systemd lifecycle, offsite target, SSH,
  reboot, soak 24 giờ và production release vẫn **NOT_RUN** hoặc **BLOCKED**.

Thứ tự tiếp theo là operator audit unit candidate, chạy regression trên host
được phép, nghiệm thu native sandbox giữ nguyên hardening, rồi mới cân nhắc
staging LIVE với giới hạn request và token được phê duyệt.

## Cập nhật 2026-12-27

- `Store.claim()` dùng bộ đếm phục vụ bền trong SQLite để chia lượt giữa các project có cùng mức ưu tiên.
- Repair vẫn được ưu tiên trước work và research. Dependency, pause, API gate và giới hạn task giữ nguyên.
- Regression mới `tests/test_multi_project_fairness.py` kiểm tra chia lượt qua reopen Store và chia lượt repair giữa nhiều project.
- Web search public cố định tới Wikipedia API, bật mặc định tắt qua `controller.web_search_enabled`. Adapter giới hạn 512 byte query, 256 KiB response, 5 kết quả, yêu cầu HTTPS và từ chối IP không public/redirect/encoding lạ.
- Regression `tests/test_web_search.py` dùng HTTP mock. Không có request web thật trong test. Bật cờ sẽ gửi nội dung project goal tới Wikipedia, nên chỉ bật cho mục tiêu được phép công khai.
- Git worktrees/release, backup ngoài VPS, Telegram thật và soak 24 giờ vẫn `NOT_RUN`.

## Cập nhật 2026-12-27 — Mốc 0.5, phần offline/local

- Telegram service độc lập, outbox bền, heartbeat, monitor, budget cảnh báo,
  owner gate, chống replay và emergency stop đã có regression. Không gửi Telegram
  thật trong phiên này.
- Backup SQLite nhất quán, manifest SHA-256, verify, restore-copy và loại trừ
  credential đã có. Bổ sung retention chỉ xóa snapshot đã verify và adapter
  filesystem atomic cho đích offsite được operator bật rõ ràng. Adapter mặc định
  fail-closed, không tự gửi dữ liệu ra ngoài.
- Bổ sung `ai_factory.failure_injection` với danh mục fault bounded và injector
  one-shot. Đây là harness offline được truyền tường minh vào test, không có cờ
  môi trường hoặc tự kích hoạt trong service.
- Focused Milestone 0.5: **86 PASS, 0 FAIL, 0 ERROR**.
- Full regression phiên hiện tại: **1.757 test, 1.646 PASS, 66 FAIL, 45 ERROR**.
  Các lỗi quan sát được liên quan `AF_UNIX EPERM` và native sandbox/candidate
  preflight. Kết quả là **BLOCKED**, không phải PASS.
- Telegram LIVE, offsite thật, failure injection trên host, systemd/reboot,
  SSH independence và soak 24 giờ vẫn `NOT_RUN`.

## Cập nhật 2026-12-27 — mốc 0.4 offline

- `ai_factory.git_release` tạo worktree detached từ ref đã kiểm tra, lưu commit và metadata bằng ghi nguyên tử. Release phải đi qua `prepared` → `approved` → `active`, có bằng chứng unittest và callback verifier độc lập.
- Rollback chỉ dùng release trước đó trong journal, cần operator approval và kiểm tra trạng thái. Module không start systemd, không push Git và không ghi vào production.
- `ai_factory.runtime_quota` fail-closed khi không đọc được `/proc` hoặc disk. Worker tích hợp giới hạn wall time, CPU, RSS, số tiến trình và disk free. Các giới hạn này là guard trong process, chưa thay thế cgroup/namespace acceptance trên Fedora.
- Kiểm thử mới là **PASS offline/local**. Native Bubblewrap, Codex thật, cgroup, Git remote, production deployment và soak 24 giờ là **NOT_RUN**.
