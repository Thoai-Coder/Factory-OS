# Nghiệm thu và các điều kiện trước khi chạy live

## V9.3B/V9.4 trusted completion — 2026-12-27

- `VERIFIED` chỉ được cấp khi có `TrustedVerification` từ runner verifier với
  Task/Session/Attempt, candidate digest, verification digest, outcome, mode,
  exit code và test count hợp lệ. Exit 0 tự khai vẫn `UNKNOWN`.
- Migration `task_completions` giữ record, index và foreign keys; idempotent
  và rollback transactional khi failure injection.
- Reporting event/outbox/`/task ID` phân biệt `PASS`, `FAIL`, `NOT_RUN`,
  `MOCK`, `REVIEW_REQUIRED` và `REAL/MOCK/RESEARCH/READONLY/UNKNOWN`;
  evidence được lọc, không gửi Telegram LIVE.
- Focused **76 PASS, 0 FAIL, 0 ERROR** MOCK/OFFLINE. Full regression sandbox
  **1802 tests: 1691 PASS, 67 FAIL, 44 ERROR — BLOCKED** (AF_UNIX/native).
  Host full regression và LIVE acceptance vẫn **NOT_RUN** cho source hiện tại.


## Bổ sung focused verification — 2026-12-27

- Candidate unit qua `systemd-analyze verify`: **PASS**.
- `compileall` và `git diff --check`: **PASS**.
- Milestone 0.5 focused: **8 PASS, 0 FAIL, 0 ERROR**. Nhóm
  Telegram/service/safety/task-control/budget-monitor: **94 PASS, 0 FAIL,
  0 ERROR**. Đây là MOCK/OFFLINE, không phải Telegram LIVE.
- `systemd-analyze security` **BLOCKED** vì systemd bus bị từ chối trong
  sandbox. Full regression **NOT_RUN** trong lượt này vì blocker AF_UNIX và
  native sandbox đã có bằng chứng trước đó. Chi tiết tại
  `evidence/staging-20261227/focused-checks-20261227.json`.
- Focused API gateway/persistent queue có 13 test. 8 PASS kiểm tra durable
  recovery budget và history. 5 test gateway **BLOCKED** tại AF_UNIX bind
  `EPERM`, 0 FAIL. Evidence ở
  `evidence/staging-20261227/gateway-queue-focused-20261227.json`.

## Báo cáo staging và production gates — 2026-12-27

### Baseline và phạm vi

- Checkpoint được cung cấp `15289f3`. Working tree trước phiên sạch, nhánh
  `master` ahead remote 4 commit.
- Host baseline do operator cung cấp là `1765/1765 PASS`, `0 FAIL`, `0 ERROR`
  trong 90.351 giây.
- Lượt chạy trong sandbox Codex đạt `1655 PASS`, `66 FAIL`, `44 ERROR` trên
  1765 test. Trạng thái là `BLOCKED` bởi AF_UNIX `EPERM` và native sandbox.
  Không dùng lượt này để thay thế host baseline.
- Không có API trả phí, Telegram LIVE, service start, deploy, reboot hoặc đọc
  credential. API requests và tokens trong phiên này đều bằng `0`.

### Staging preflight

| Hạng mục | Trạng thái | Bằng chứng | Blocker và hành động tiếp theo |
|---|---|---|---|
| OS, kernel, CPU, RAM, disk, swap | PASS | `evidence/staging-20261227/preflight.json` | Swap tắt. Operator quyết định có cần swap policy riêng |
| Python, Node.js, Git, Codex, Bubblewrap | PASS metadata | Cùng evidence, Codex `0.180.0`, bwrap `0.9.0` | Native execution vẫn chờ sandbox gate |
| UID/GID và workspace | PASS | UID 995, GID 987, workspace writable | Giữ non-root |
| Namespaces, AF_UNIX, AppArmor | BLOCKED | `NoNewPrivs`, seccomp và namespaces thấy được. AF_UNIX bind `EPERM`. AppArmor listing bị từ chối | Chạy lại trên host operator với quyền quan sát phù hợp, giữ hardening |
| Runtime schema và credential metadata | PARTIAL | Schema mock load được. Không đọc credential | Operator provision config và kiểm tra metadata không in secret |
| SQLite fixture integrity | PASS MOCK | Offline harness và operations tests | Chưa kiểm tra state staging thật |
| Systemd bus và unit state | BLOCKED | Bus `Operation not permitted` | Operator chạy lệnh audit riêng dưới host boundary |
| Staging isolation | BLOCKED | Unit hiện tại trỏ repo cũ `/root/AI-Factory-OS-dev/ai-factory-os` | Review `deploy/ai-factory-os-staging.candidate.service`, sau đó mới cài |

### Production readiness gates

| Gate | Trạng thái | Bằng chứng | Điều kiện PASS | Blocker | Hành động tiếp theo |
|---|---|---|---|---|---|
| Full regression | BLOCKED trong phiên, PASS theo host baseline | Host result `1765/1765`. Codex result trong evidence | Chạy lại trong host non-root được 1765/1765 | Sandbox Codex khác host | Operator chạy lại exact command và lưu log |
| Security | PARTIAL | UID 995, NoNewPrivileges, hardening unit, credential guard tests | Review host policy, AppArmor profile và paths | AppArmor listing bị chặn | Operator review profile và file modes |
| Native sandbox | BLOCKED | Bubblewrap metadata, AF_UNIX `EPERM` | Fresh proc, namespace mapping, network isolation pass trong host | Proc visibility và sandbox permission | Chạy native harness dưới host boundary |
| Native Codex | NOT_RUN | Binary version metadata only | Native Codex task pass trong isolated staging | Chưa chạy do sandbox gate | Operator approve bounded mock/native run |
| Telegram | PASS MOCK, NOT_RUN LIVE | 132 focused tests, outbox and owner gate | Bot staging riêng, owner/chat test và replay test live pass | Chưa có token/chat approval | Cấp bot staging riêng và chạy checklist |
| Systemd | BLOCKED | Unit syntax PASS, bus blocked | Candidate installed only after review and service health pass | Current symlink points old repo | Review candidate, then inspect without start first |
| Backup/restore | PASS MOCK | Operations and restore tests, manifest/hash/SQLite checks | Fixture plus staging state restore verified | No real staging state used | Run fixture on host, then stage-only backup |
| Offsite backup | NOT_RUN | Disabled adapter and atomic filesystem mock | Operator-approved target and restore drill | No target approval | Approve target, retention and zero live deletion |
| Failure recovery | PASS MOCK, NOT_RUN staging | Offline harness, 88 recovery tests | Host staging crash/fault drill with bounded process | No service run | Run isolated staging fault drill |
| SSH independence | NOT_RUN | Offline launcher only | Disconnect SSH while unit continues and state remains durable | No SSH disconnect test | Operator run with a separate session |
| Reboot recovery | NOT_RUN | No reboot performed | Reboot drill preserves IDs, budget and checkpoint | Reboot requires approval | Schedule explicit maintenance window |
| Soak 24h | NOT_RUN | Harness marks insufficient duration | 86400s evidence with health, quota and recovery logs | No live soak started | Approve zero-cost mock soak or bounded live budget |
| Release approval | NOT_RUN | Git release code and tests are offline | Operator signs candidate and evidence | No approval recorded | Review candidate and evidence |
| Rollback | PASS MOCK, NOT_RUN staging | Git rollback and restore tests | Staging rollback drill with prior release | No staging release installed | Perform after release approval |

**Kết luận**. Chưa Production Ready. Các gate bắt buộc còn `BLOCKED` hoặc
`NOT_RUN`, đặc biệt native sandbox, systemd, Telegram LIVE, SSH, reboot và
soak 24 giờ.

### Operator commands

Các lệnh sau chỉ dành cho operator trên host có quyền phù hợp. Không chạy trong
phiên Codex sandbox hiện tại.

```bash
cd /srv/afos-development/ai-factory-os
PYTHONPATH=src python3 -m unittest discover -s tests -v
systemctl cat ai-factory-os-staging.service
systemctl show ai-factory-os-staging.service
systemd-analyze verify deploy/ai-factory-os-staging.candidate.service
```

Trước khi cài candidate, operator phải xác nhận source path, config path, state
path, credential metadata, AppArmor, quota và rollback. Không start, enable,
reboot hoặc gọi provider cho tới khi các gate tương ứng được phê duyệt.

### Bộ lệnh nghiệm thu theo operator boundary

Các lệnh dưới đây là runbook chuẩn bị sẵn. Chúng không được chạy trong phiên
Codex này. Mỗi bước phải lưu output vào evidence mới, không ghi đè evidence cũ.

```bash
# Native Codex và Bubblewrap, không mở provider
sudo -u afos-staging /run/afos/codex --version
sudo -u afos-staging /usr/bin/bwrap --unshare-all --die-with-parent \
  --proc /proc --dev /dev --ro-bind /run/afos/codex /agent/codex \
  -- /agent/codex sandbox -- /usr/bin/true

# Candidate systemd, kiểm tra trước khi cài và trước khi start
systemd-analyze verify deploy/ai-factory-os-staging.candidate.service
sudo install -o root -g root -m 0644 deploy/ai-factory-os-staging.candidate.service \
  /etc/systemd/system/ai-factory-os-staging.service
sudo systemctl daemon-reload
systemctl show ai-factory-os-staging.service -p User -p Group -p FragmentPath \
  -p ActiveState -p SubState -p CPUQuotaPerSecUSec -p MemoryMax -p TasksMax
# Chỉ sau owner approval mới chạy dòng tiếp theo
sudo systemctl start ai-factory-os-staging.service
systemctl is-active ai-factory-os-staging.service
sudo journalctl -u ai-factory-os-staging.service --since -10min --no-pager

# Telegram LIVE với bot staging riêng, owner_id đã được xác nhận
# Không in token. Giới hạn thời gian và request budget trong config trước khi chạy.
sudo -u afos-staging timeout 120s env PYTHONPATH=/run/afos/src \
  /usr/bin/python3 -m ai_factory --state /run/afos/state \
  --config /run/afos/config/nghimmo.toml telegram-service

# Backup, verify và restore-copy vào state mới
sudo -u afos-staging env PYTHONPATH=/run/afos/src /usr/bin/python3 -m ai_factory \
  --state /var/lib/ai-factory-os-staging --config /etc/ai-factory-os-staging/nghimmo.toml \
  backup /var/backups/ai-factory-os-staging/current --retain 3
sudo -u afos-staging env PYTHONPATH=/run/afos/src /usr/bin/python3 -m ai_factory \
  --state /var/lib/ai-factory-os-staging --config /etc/ai-factory-os-staging/nghimmo.toml \
  verify-backup /var/backups/ai-factory-os-staging/current
sudo -u afos-staging env PYTHONPATH=/run/afos/src /usr/bin/python3 -m ai_factory \
  --state /var/lib/ai-factory-os-staging --config /etc/ai-factory-os-staging/nghimmo.toml \
  restore-copy /var/backups/ai-factory-os-staging/current /var/lib/ai-factory-os-staging-restore

# SSH independence, chạy từ session A rồi đóng session A
ssh staging-host 'systemctl is-active ai-factory-os-staging.service'
ssh staging-host 'python3 -m ai_factory --state /var/lib/ai-factory-os-staging \
  --config /etc/ai-factory-os-staging/nghimmo.toml health'
# Đóng SSH session A, mở session B và kiểm tra lại health, PID, heartbeat, task IDs.

# Reboot recovery, chỉ trong maintenance window đã được owner phê duyệt
sudo systemctl show ai-factory-os-staging.service -p Restart -p RestartUSec
sudo reboot
# Sau khi host lên lại
systemctl is-active ai-factory-os-staging.service
sudo journalctl -u ai-factory-os-staging.service -b --no-pager

# Soak 24 giờ, không mở thêm budget trong thời gian chạy
timeout 86400s bash -c 'while systemctl is-active --quiet ai-factory-os-staging.service; do
  date -Is; systemctl show ai-factory-os-staging.service -p MainPID -p ActiveState;
  sleep 300;
done'
```

Lệnh Telegram, reboot và start systemd đều là thao tác LIVE cần approval riêng.
Lệnh backup phải dùng đích offsite đã được duyệt khi nghiệm thu offsite. Không
đưa token, key, raw journal hoặc nội dung API vào evidence.

## Milestone 0.5 — trạng thái phiên 2026-12-27

- **PASS offline/local** `tests/test_milestone05_operations.py` cùng các test
  Telegram service, safety, task control và budget monitor: **86 PASS, 0 FAIL,
  0 ERROR**.
- Backup local có SQLite online backup, integrity check, foreign-key check,
  manifest checksum, verify và restore-copy. Retention xác minh toàn bộ
  snapshot nhìn thấy trước khi xóa và dừng fail-closed khi snapshot hỏng,
  thiếu manifest hoặc root là symlink. `DisabledOffsiteAdapter` là mặc định.
  Adapter filesystem chỉ hoạt động khi caller đặt `enabled=True`, verify lại
  snapshot và commit atomic vào đích riêng.
- Failure injection là **MOCK/OFFLINE**. Danh mục có worker crash, SIGTERM,
  SIGKILL, timeout, 429, 500/502/503, network interruption, database lock,
  disk/runtime quota, duplicate task, backup corruption và restore failure.
  Injector không tự động được bật trong production service.
- Full regression bắt buộc: **BLOCKED**, 1.757 test với 66 FAIL và 45 ERROR.
  Bằng chứng chạy phiên này cho thấy `PermissionError: [Errno 1]
  Operation not permitted` khi bind AF_UNIX và native sandbox/candidate
  preflight không khả dụng. Không dùng kết quả này làm PASS.
- Telegram LIVE, backup offsite thật, lỗi tín hiệu trên host staging, systemd,
  SSH disconnect, reboot và soak 24 giờ là **NOT_RUN**. Chưa mở cổng Production.

## Trạng thái mốc 0.4 — 2026-12-27

- Git worktree/release local: **PASS offline/local**. Kiểm thử tạo repository tạm, detached worktree, journal approval, verifier gate và rollback. Không phải Git remote hay production acceptance.
- Runtime quota: **PASS offline/local**. Fixture kiểm tra wall time, CPU, RSS, số tiến trình, disk free và fail-closed khi `/proc` không đọc được. Worker đã nối guard với `CodexRunner`.
- Hồi quy bắt buộc của phiên này: **BLOCKED** sau khi chạy đủ 1.746 test, với 66 FAIL và 44 ERROR. Log phiên lưu ngoài Git tại `/tmp/afos-regression-current.log`. Các traceback quan sát được gồm `PermissionError: [Errno 1] Operation not permitted` khi bind Unix socket và lỗi native candidate/Bubblewrap preflight. Không dùng kết quả này làm PASS.
- Native cgroup/resource exhaustion, Git remote, deployment, Telegram thật, backup ngoài VPS và soak 24 giờ: **NOT_RUN**.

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
