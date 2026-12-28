# NEXT TASK — REAL PROJECT AUTONOMOUS DEVELOPMENT

## 2026-12-28 — recovery classification checkpoint

- Đã hoàn tất lớp phân loại chung cho `temporary`, `permanent`, `ambiguous`,
  `context_overflow` và `unknown`, dùng chung giữa provider, API policy và
  controller completion boundary.
- `ProviderError.failure_class` không cấp quyền retry. Completion record ghi
  `interrupted/not_run` cho worker dừng trước verified handoff, gồm timeout,
  tool loop, runtime quota, transport ambiguous và context overflow.
- Focused regression: **43 PASS, 0 FAIL, 0 ERROR**, MOCK/OFFLINE.
- Full regression trong phiên root bị **BLOCKED** bởi `root_execution_denied`
  và AF_UNIX/native sandbox. Không coi đây là FAIL của source và không reset
  history hoặc budget.

### Next implementation

1. Chạy lại focused completion failure-injection với host non-root để xác minh
   interruption, timeout và crash cùng candidate digest, expected test count.
2. Kiểm tra luồng CodexRunner native với receipt verifier độc lập. Chưa tự cấp
   `VERIFIED` từ worker.
3. Chỉ xem xét Telegram staging, backup offsite và native acceptance sau
   operator boundary riêng. Giữ `NOT_RUN` cho LIVE.

## 2026-12-28 — full regression đã PASS trên host non-root

- Đã sửa tương thích `Gateway.Handler` khi route fixture không có
  `payload_limit()`. Boundary thật vẫn lấy giới hạn byte adaptive đã xác thực,
  fallback chỉ dùng cấu hình provider hiện có.
- Full regression bắt buộc dưới `afos-staging`: **1836 PASS, 0 FAIL, 0 ERROR**,
  82.711 giây. Đây là MOCK/OFFLINE và không phải LIVE acceptance.
- Focused gateway/socket/adaptive: **14 PASS, 0 FAIL, 0 ERROR**. Không gọi API,
  không gửi Telegram, không deploy. Checkpoint Git sẽ được tạo sau review diff.

### Next implementation

1. Kiểm tra luồng CodexRunner native với receipt verifier độc lập, candidate
   digest và expected test count. Chưa tự cấp `VERIFIED` từ worker.
2. Bổ sung failure injection interruption/timeout/crash ở completion record
   nếu còn thiếu coverage.
3. Chỉ xem xét Telegram staging, backup offsite và native acceptance sau
   operator boundary riêng. Giữ `NOT_RUN` cho LIVE.

## 2026-12-28 — adaptive context boundary

- Đã nối giới hạn adaptive đã xác thực từ provider vào gateway và token accounting của store.
- Focused regression **9 PASS**, MOCK/OFFLINE. Full regression **BLOCKED** với AF_UNIX/native sandbox, không coi 67 FAIL và 44 ERROR là PASS hay tự động quy cho source.
- Host non-root đã chạy full regression PASS. Bước kế tiếp là xác minh
  CodexRunner completion receipt thật với candidate digest và expected test
  count.

## 2026-12-27 — V9.5a · SQLite

- SQLite offline 32 PASS, xem PROGRESS V9.5a. Không reset working tree hay lịch sử.
- Ưu tiên V9 xác thực độc lập, ghi kết quả nguyên tử, lọc báo cáo, V10 phục hồi trước retry, V11–13 queue và ngân sách, V14–16 vận hành. AF_UNIX BLOCKED.

## Latest handoff — V9.3B/V9.4 trusted completion 2026-12-27

- Trusted completion boundary đã nối controller → runner → store → reporting.
  Chỉ `TrustedVerification` hợp lệ mới cấp `VERIFIED`; tự khai `ok`/exit 0
  vẫn `UNKNOWN`, evidence bị từ chối làm record fail-closed.
- Migration transactional/idempotent, rollback khi failure injection.
- Reporting qua outbox/safe_notification/`/task ID` phân biệt
  `PASS/FAIL/NOT_RUN/MOCK/REVIEW_REQUIRED`, task/session/attempt, mode và
  evidence đã lọc. Không gửi Telegram LIVE.
- Focused 76 PASS, 0 FAIL, 0 ERROR, MOCK/OFFLINE. Full regression sandbox
  1802 tests: 1691 PASS, 67 FAIL, 44 ERROR, **BLOCKED** AF_UNIX/native.

### Next implementation

1. Chạy full regression trên host non-root có AF_UNIX và native sandbox đúng
   điều kiện; lưu log thật trước khi nâng trạng thái V9.4.
2. Kiểm tra `VERIFIED` trên luồng CodexRunner thật (không chỉ fixture) với
   candidate digest và expected test count từ acceptance policy.
3. Bổ sung failure injection cho interruption/timeout/crash recovery ở mức
   completion record rồi mới nối cảnh báo Telegram staging có phê duyệt.
4. Giữ nguyên checkpoint, không commit tự động, không deploy, không gọi API
   trả phí hoặc Telegram LIVE.

## Latest handoff — supervisor completion result 2026-12-27

- Supervisor ghi structured completion event sau khi controller child kết thúc.
  Exit code 0 là `UNKNOWN` nếu chưa có verifier task độc lập. Exit khác 0 là
  `FAILED`. Event giữ Run ID và metadata run khi tìm thấy.
- `tests.test_supervisor`: **14 PASS, 0 FAIL, 0 ERROR**, MOCK/OFFLINE.
  `compileall` và `git diff --check`: PASS.
- Thay đổi này chỉ xử lý nhầm lẫn process-exit/success ở supervisor. Chưa có
  worker protocol đầy đủ, task-level state machine mới, Telegram notification
  hoặc LIVE acceptance.

### Next implementation

1. Xác định completion contract task-level gắn với Task ID, Session ID và
   Attempt ID. Chỉ verifier độc lập mới được phát `SUCCESS`.
2. Lưu completion record nguyên tử và kiểm tra recovery/restart, duplicate
   execution, heartbeat/no-progress và shutdown qua fixture.
3. Nối structured result vào Telegram mock adapter sau khi task-level contract
   được kiểm chứng. Không gửi Telegram LIVE.
4. Giữ host baseline 1768/1768 là evidence được cung cấp, không gán cho source
   hiện tại. Chạy full regression chỉ trong môi trường đã xác minh có AF_UNIX
   và native sandbox phù hợp.

## Latest handoff — backup retention hardening 2026-12-27

- `prune_backups()` hiện xác minh mọi snapshot trước khi xóa, giữ fail-closed
  khi snapshot hỏng hoặc thiếu manifest và từ chối backup root symlink.
- `verify()` và filesystem offsite adapter có guard symlink/manifest/SQLite
  rõ ràng. Focused regression mới là **11 PASS, 0 FAIL, 0 ERROR** MOCK/OFFLINE.
- Ghép thêm `tests.test_os` ghi nhận **53 PASS, 0 FAIL, 1 ERROR** do AF_UNIX
  bind `EPERM` của outer sandbox. Không lặp lại full regression trong phiên
  này.

## Latest handoff — staging readiness 2026-12-27

- Giữ checkpoint `15289f3` và không thay đổi service cũ.
- Baseline host được cung cấp là **1765/1765 PASS**. Full regression trong
  Codex sandbox là **BLOCKED** với 66 FAIL và 44 ERROR do AF_UNIX/native
  sandbox. Không lặp lại lệnh bị sandbox từ chối trong cùng phiên.
- Unit staging hiện tại trỏ repo cũ `/root/AI-Factory-OS-dev/ai-factory-os`.
  Candidate đúng source path đã tạo tại
  `deploy/ai-factory-os-staging.candidate.service`. Chưa cài hoặc start.
- Evidence và gate table mới nằm tại `evidence/staging-20261227/` và
  `docs/ACCEPTANCE.md`.
- Offline lifecycle, recovery, backup fixture và Telegram mock đã có bằng
  chứng PASS. Không coi đó là LIVE acceptance.

### Next operator boundary

1. Review candidate unit, config path, state path, credential metadata và
   AppArmor trên host. Không in credential value.
2. Chạy full regression dưới host non-root có AF_UNIX và native sandbox đúng
   điều kiện, sau đó lưu log và checkpoint nhỏ.
3. Chạy native acceptance harness với request budget bằng 0 trước. Chỉ mở
   provider LIVE sau khi owner phê duyệt request tối đa, token budget, timeout
   và điều kiện dừng.
4. Chạy Telegram với bot staging riêng, owner/chat test và duplicate replay.
5. Thực hiện backup/restore fixture và staging state trong thư mục riêng.
6. Chỉ sau các bước trên mới lập kế hoạch SSH, reboot và soak 24 giờ. Không tự
   start, enable, deploy, reboot hoặc gửi Telegram trong phiên hiện tại.

## Mission

Continue developing AI-Factory Autonomous AI OS toward
the verified production-ready 1.0 release.

Read MASTER_MISSION.md, AGENTS.md, PROGRESS.md,
docs/ROADMAP.md and docs/ACCEPTANCE.md.

## Verified baseline

- Regression checkpoint trước phiên: 1.757 tests được khai báo trong nhiệm vụ.
- Regression phiên hiện tại: 1.757 tests chạy, 66 FAIL và 45 ERROR do blocker
  AF_UNIX/native sandbox. Không coi là PASS.
- Self-Bootstrapping V5: live PASS.
- Real autonomous planning: PASS.
- Autonomous Development V1: both tasks succeeded.
- API ledger and checkpoint preservation: PASS.
- Fully uninterrupted autonomous lifecycle: not yet accepted.

## 2026-12-27 mốc hiện tại

- Đã hoàn thành mốc 0.4 ở mức offline/local cho Git worktree, release approval, rollback journal và runtime quota.
- Kiểm thử riêng mốc mới: **16 PASS, 0 FAIL**.
- Regression bắt buộc phiên hiện tại: **BLOCKED**, 1.746 test chạy với 66 FAIL và 44 ERROR do `AF_UNIX bind EPERM` và native sandbox/candidate preflight không khả dụng trong môi trường này. Không coi là hồi quy PASS.
- Không có quyền hoặc lý do an toàn để chạy Git remote, production deployment, Telegram thật, native Codex/Bubblewrap trên host khác hay soak 24 giờ trong phiên này.

## Next acceptance

Import the actual AI-Factory OS repository into a separate
candidate workspace.

The owner supplies the mission, not individual tasks.

The Controller must:
1. Inspect current project state and remaining acceptance gaps.
2. Discover and prioritize useful development tasks.
3. Make bounded source changes.
4. Preserve protected tests and add new regression tests.
5. Independently verify each completed task.
6. Save durable checkpoints and progress.
7. Discover the next useful task automatically.

Use generous API budgets while retaining context management,
no-progress detection and bounded recovery.

Never change the running Controller, the host system,
the old AI-Factory installation or YouTubePilot AI.

No autonomous production deployment, secret exposure,
sandbox weakening or external publication.

All completion claims require verified evidence.

## Execution-first development

- Preserve the existing V2 project, task graph and API ledger.
- Do not repeatedly retry the stalled analysis tree.
- Start with one concrete, independently verifiable implementation objective.
- Prefer source or regression-test improvement over additional analysis.
- Permit recursive decomposition only when necessary.
- Keep existing sandbox, protected tests and checkpoint requirements.
- Require real code progress before claiming autonomous development success.

## 2026-12-27 handoff

- Preserved source checkpoint `5c8026225b76222ee8e9cd15bedf136d20f11e1b`.
- Web Search và fairness đã ở checkpoint Git trước đó. Mốc 0.4 offline được tiếp tục trong phiên này.
- Focused Web Search tests pass. Full regression is blocked by sandbox `AF_UNIX bind EPERM` and Bubblewrap `NETLINK_ROUTE EPERM`.
- Next operator-boundary action is to run the same full regression in an authorized environment with the existing sandbox and `.git` writable, then create a checkpoint.

## 2026-12-27 — Runtime Quota regression handoff

- Đã sửa bốn nguyên nhân liên quan quota và runner trong working tree hiện tại. Không reset task history, không thay sandbox và không vô hiệu hóa quota.
- Focused checks ngoài Unix gateway đang **PASS** với 17 test. `compileall` và `git diff --check` **PASS**.
- Context Recovery cần AF_UNIX thật nên **BLOCKED** trong sandbox hiện tại với EPERM. Không chạy lại full regression trong môi trường này.
- Bước kế tiếp duy nhất trước tính năng mới là chạy host regression trong môi trường operator hợp lệ bằng lệnh sau.

  `cd /srv/afos-development/ai-factory-os && PYTHONPATH=src python3 -m unittest discover -s tests -v`

- Nếu host regression PASS, lưu checkpoint Git nhỏ cho patch này. Nếu host vẫn FAIL, giữ nguyên bằng chứng và sửa nguyên nhân tiếp theo trước khi triển khai tính năng.

## 2026-12-27 — Mốc 0.5 offline/local handoff

- Đã thêm retention backup đã verify, adapter offsite filesystem bật tường minh
  và failure-injection harness bounded.
- Focused Milestone 0.5: **86 PASS**. Full regression: **BLOCKED**, 66 FAIL,
  45 ERROR trong 1.757 test do AF_UNIX EPERM và native sandbox preflight.
- Bước nghiệm thu kế tiếp là chạy lại full regression trong host non-root có
  Unix socket và sandbox hiện hành, sau đó kiểm tra Telegram staging, backup
  offsite và fault injection trong môi trường độc lập. Không tự chạy LIVE trong
  phiên này.

## Latest verified baseline

- Milestone 0.5 offline/local: 1765 tests PASS.
- Next: staging LIVE acceptance.
- Preserve sandbox, AppArmor and existing services.
- Production deployment requires operator approval.
