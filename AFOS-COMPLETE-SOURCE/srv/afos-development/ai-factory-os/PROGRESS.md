# Tiến độ AI-Factory OS V1.0

## 2026-12-28 — shared recovery classification and completion boundary

- Thêm `recovery_classification.py` làm lớp phân loại chung cho provider,
  policy và controller. Các trạng thái được tách rõ thành `temporary`,
  `permanent`, `ambiguous`, `context_overflow` và `unknown`.
- `ProviderError` giữ nguyên category tương thích hiện có và bổ sung
  `failure_class` chỉ để chẩn đoán. Quyền retry vẫn do durable budget,
  recovery policy và operator gate quyết định.
- Completion record của controller ghi `interrupted/not_run` cho worker dừng
  trước verified handoff, gồm operator stop, tool loop, runtime quota,
  transport ambiguous và context overflow. Exit hoặc handoff dở dang không thể
  bị hiểu là completion.
- Focused regression mới: **43 PASS, 0 FAIL, 0 ERROR**, MOCK/OFFLINE.
  Không gọi API trả phí, Telegram LIVE, deploy hoặc restart service.
- Full regression chạy trong phiên root bị **BLOCKED** bởi guard
  `root_execution_denied` và AF_UNIX/native sandbox. Đây không phải bằng chứng
  hồi quy source và không thay thế baseline non-root đã ghi ở dưới.

## 2026-12-28 — full regression non-root và tương thích gateway

- Full regression bắt buộc chạy dưới tài khoản non-root `afos-staging` với
  `PYTHONPATH=src python3 -m unittest discover -s tests -v`: **1836 PASS,
  0 FAIL, 0 ERROR**, 82.711 giây.
- Lỗi duy nhất của lượt chạy trước là fixture route nhẹ thiếu
  `payload_limit()`. `Handler.do_POST()` nay dùng boundary adaptive của
  `Gateway`, và fallback an toàn về `provider.cfg.max_request_bytes` cho
  fixture hoặc embedder cũ.
- Focused gateway/socket/adaptive: **14 PASS, 0 FAIL, 0 ERROR**. Compileall
  và `git diff --check`: **PASS**.
- Kết quả là PASS thật của unittest offline/local trên host non-root. Không
  gọi API trả phí, không gửi Telegram LIVE, không deploy và không thay đổi
  policy non-root. Native Codex LIVE, Telegram LIVE, systemd lifecycle,
  offsite thật và soak 24 giờ vẫn `NOT_RUN` hoặc chờ operator boundary.

## 2026-12-28 — đồng bộ adaptive context qua gateway và store

- Gateway dùng giới hạn byte nhỏ hơn giữa operator cap và `AdaptiveLimits.max_payload_bytes`.
- Store dùng `AdaptiveLimits.rotate_tokens` cho token accounting, vẫn tách biệt với serialized bytes và giữ fallback cấu hình cho fixture offline.
- Default configured context window giữ ở **1.000.000 token**. Provider advertisement không được tự nâng hoặc hạ operator cap.
- Regression adaptive context: **9 PASS, 0 FAIL, 0 ERROR**, MOCK/OFFLINE.
- Lượt chạy root trước đó bị guard `root_execution_denied` ở các test context.
  Không dùng lượt đó làm kết quả source. Full regression non-root ở trên đã
  chạy qua các test context và nghiệm thu toàn bộ suite.
- Không gọi API trả phí, Telegram LIVE, deploy hoặc thay đổi sandbox.

## 2026-12-27 — V9.5a · SQLite

- `store.py` và `tests/test_completion_migration.py` giữ FK ngược, trigger, view, index và rollback cả bootstrap khi rebuild lỗi. Cột lạ chặn migration.
- 32 PASS offline (completion_migration + task_completion_security), diff check PASS. AF_UNIX probe EPERM, full BLOCKED.
- Tiếp tục từ working tree, chặn bằng chứng tự tạo trước khi xét VERIFIED.

## 2026-12-27 — V9.3B/V9.4: trusted completion, migration và reporting

- `completion_contract.TrustedVerification` là bằng chứng duy nhất được phép
  cấp `VERIFIED`. `Store` kiểm tra Task ID, Session ID, Attempt, hai digest
  64-hex, mode, outcome, process exit và số test trước khi ghi record.
  Không chấp nhận nhãn verifier tự khai báo, object thường, payload giả,
  replay, duplicate hoặc stale attempt.
- `CodexRunner.verify` và `MockRunner.verify` phát evidence có ràng buộc
  candidate/verification digest từ `workspace.inventory_digest`. Controller
  truyền `_session_id` vào verifier task và chỉ gắn evidence vào completion
  khi digest khớp checkpoint; nếu thiếu evidence thì completion vẫn `UNKNOWN`
  với `verification_status=missing`.
- Migration `task_completions` chạy trong một transaction, giữ record/index/FK,
  idempotent và rollback nguyên tử khi chèn lỗi. Focused migration + trusted
  contract: **11 PASS, 0 FAIL, 0 ERROR**, MOCK/OFFLINE.
- Event hoàn thành lưu metadata có cấu trúc. `completion_reporting` +
  `safe_notification` + `/task ID` báo task ID, session, attempt, execution
  status, verification status (`PASS/FAIL/NOT_RUN/MOCK/REVIEW_REQUIRED`), mode
  (`REAL/MOCK/RESEARCH/READONLY/UNKNOWN`) và evidence đã lọc; không gửi
  Telegram LIVE.
- Focused total sau thay đổi: **76 PASS, 0 FAIL, 0 ERROR**, MOCK/OFFLINE
  (completion migration, task completion security, boundary acceptance,
  runner feedback, safe notification, telegram control center,
  completion reporting). `compileall` và `git diff --check`: **PASS**.
- Full regression sandbox: **1802 tests, 1691 PASS, 67 FAIL, 44 ERROR**,
  **BLOCKED** bởi AF_UNIX `EPERM` và native Bubblewrap/sandbox. Không dùng
  kết quả này làm PASS và không đánh dấu host baseline 1768/1768 cho source
  hiện tại. Không gọi paid API, không gửi Telegram LIVE, không deploy.

## 2026-12-27 — chặn báo thành công từ exit code

- `supervisor` hiện lưu structured completion event sau khi child controller
  thoát. Exit code 0 được phân loại `UNKNOWN`, còn exit code khác là `FAILED`.
- Kết quả chứa Run ID nếu có, trạng thái run, số tick và outcome cuối. Cờ
  `independently_verified` luôn false ở ranh giới supervisor vì nơi này chưa
  có bằng chứng verifier theo task. Nhánh exit 0 mang lý do
  `controller_exit_unverified`.
- Regression supervisor: **14 PASS, 0 FAIL, 0 ERROR**, MOCK/OFFLINE.
  Hai test mới xác nhận exit 0 không thể trở thành SUCCESS và exit khác 0
  không làm mất Run ID. `compileall` và `git diff --check`: PASS.
- Đây là candidate hardening cho báo cáo background, chưa triển khai giao thức
  đầy đủ mọi trạng thái worker, chưa gửi Telegram và chưa nghiệm thu LIVE.

## 2026-12-27 — hardening retention backup

- Sửa `prune_backups()` để xác minh toàn bộ snapshot trước khi xóa. Snapshot
  hỏng nằm trong nhóm giữ lại, snapshot thiếu manifest và backup root là
  symlink đều dừng fail-closed, không xóa một phần.
- `verify()` và filesystem offsite adapter từ chối root/snapshot symlink và
  chuyển lỗi manifest hoặc SQLite hỏng thành mã lỗi an toàn.
- Regression Milestone 0.5 mới: **11 PASS, 0 FAIL, 0 ERROR**, MOCK/OFFLINE.
- Lượt ghép `tests.test_os` và Milestone 0.5 có **53 PASS, 0 FAIL, 1 ERROR**.
  Lỗi duy nhất là AF_UNIX bind `EPERM` trong outer sandbox, nên được phân loại
  BLOCKED và không dùng làm PASS.

## 2026-12-27 — tiếp tục focused verification

- Candidate unit được kiểm tra lại bằng `systemd-analyze verify`: **PASS**.
- `compileall` và `git diff --check`: **PASS**.
- Focused offline Milestone 0.5: **8 PASS, 0 FAIL, 0 ERROR**. Nhóm
  Telegram/service/safety/task-control/budget-monitor: **94 PASS, 0 FAIL,
  0 ERROR**. Đây đều là MOCK/OFFLINE.
- `systemd-analyze security` vẫn **BLOCKED** vì systemd bus
  `Operation not permitted` trong phiên sandbox. Full regression không chạy
  lại vì blocker AF_UNIX/native sandbox đã được xác nhận ở evidence trước.
- Focused API gateway/persistent queue chạy 13 test, trong đó 8 PASS cho
  durable recovery budget và history, 5 test gateway **BLOCKED** tại AF_UNIX
  bind `EPERM`, 0 FAIL. Không chạy lại trong phiên này.
- Evidence mới: `evidence/staging-20261227/focused-checks-20261227.json`.

## 2026-12-27 — staging readiness và production gates

- Xác minh checkpoint `15289f3`, baseline operator-provided **1765/1765 PASS**.
- Full regression trong Codex sandbox chạy đủ **1765 test**, kết quả **1655
  PASS, 66 FAIL, 44 ERROR**, `BLOCKED`. Root cause evidence là AF_UNIX `EPERM`
  và native sandbox. Không dùng kết quả sandbox làm PASS.
- Preflight an toàn ghi nhận UID 995/GID 987, Ubuntu 24.04, kernel
  6.8.0-31-generic, Python 3.12.3, Node 24.24.0, Git 2.43.0, Bubblewrap 0.9.0,
  native Codex `0.180.0`, CPU 4, RAM 7.8 GiB, disk còn 64 GiB và swap 0.
- Systemd bus/AppArmor profile listing bị giới hạn bởi sandbox. Unit symlink host
  trỏ repo cũ `/root/AI-Factory-OS-dev/ai-factory-os`. Tạo unit candidate mới
  tại `deploy/ai-factory-os-staging.candidate.service`, chưa cài, chưa start.
- Offline acceptance harness **PASS**. Recovery/provider **88 PASS**,
  Telegram/monitor/budget **132 PASS**. Restore/recovery/process có **88 PASS,
  2 ERROR** do import fixture và AF_UNIX sandbox.
- `compileall` và `git diff --check` **PASS**. API paid requests `0`, tokens
  `0`, Telegram LIVE messages `0`.
- Chưa Production Ready. Native Codex, Telegram LIVE, systemd lifecycle,
  offsite backup, SSH, reboot và soak 24 giờ còn `NOT_RUN` hoặc `BLOCKED`.
- Evidence mới nằm ở `evidence/staging-20261227/`. Không đọc secret, không
  gọi API, không gửi Telegram, không deploy, không reboot.

## 2026-12-27 — Mốc 0.5, backup retention và failure harness

- Bổ sung `OffsiteAdapter`, adapter mặc định bị khóa và
  `FilesystemOffsiteAdapter` atomic. Snapshot phải qua manifest/hash và SQLite
  integrity trước khi sao chép.
- Bổ sung `prune_backups`, chỉ xóa backup đã verify ngoài tập retention. Backup
  hỏng làm thao tác dừng fail-closed.
- Bổ sung `ai_factory.failure_injection` với fault catalog bounded và
  `FailureInjector` one-shot. Harness không đọc credential, không gọi mạng và
  không tự bật trong service.
- Focused Milestone 0.5 và các regression Telegram/monitor/budget: **86 PASS,
  0 FAIL, 0 ERROR**, 2.497s.
- Full regression bắt buộc chạy thực tế đủ **1.757 test**, kết quả **1.646 PASS,
  66 FAIL, 45 ERROR**. Đây là **BLOCKED** bởi AF_UNIX `EPERM` và native
  sandbox/candidate preflight, không phải hồi quy PASS.
- `compileall` và `git diff --check`: **PASS**. Không gọi API trả phí, không
  gửi Telegram, không deploy, không đọc credential và không thay sandbox,
  AppArmor hoặc hệ thống cũ.
- Còn thiếu để đóng Mốc 0.5: Telegram LIVE, offsite target thật, failure
  injection staging, recovery sau reboot và soak 24 giờ. Tất cả đang
  `NOT_RUN` hoặc chờ operator boundary.

## 2026-12-25 — xác minh flaky evidence_timeout

- Chạy toàn bộ unittest 3 lượt, mỗi lượt giới hạn 180 giây: cả 3 PASS, mỗi lượt chạy 105 tests.
- Chạy `ContextRecoveryTests.test_supervisor_runs_context_rotations_after_its_launcher_exits` 10 lượt, mỗi lượt giới hạn 60 giây: cả 10 PASS.
- **Flaky failure not reproduced**. Không có traceback hoặc chuỗi sự kiện lỗi để lưu. Chưa xác định nguyên nhân và không sửa mã nguồn.
- Log lượt chạy tạm nằm tại `/tmp/ai-factory-verify.7sK2Tt`; đây là kiểm tra local, không phải bằng chứng nghiệm thu live/staging.

## 2026-12-25 — Mốc 1 provider Nghimmo (mock)

- Thêm provider `nghimmo` (mode `nghimmo`, base URL cố định `https://api.nghimmo.com/v1`, model cố định `gpt-6.3-astra`, HTTPS bắt buộc) vào `config.py`, `provider.py` (Responses path suy ra từ base URL), `cli.py` và `doctor` trong `diagnostics.py`.
- Thêm `tests/test_nghimmo.py` mock tests: endpoint/model, Responses JSON, SSE stream + usage, Bearer auth, tool shape local-only, phân loại lỗi.
- Regression toàn bộ: **104 PASS, 0 SKIP, 0 lỗi**, 25.532s (`TEST_RESULTS.txt` mới nhất). `git diff --check` sạch.
- Kiểm thử này là MOCK/OFFLINE, không phải live acceptance. Credential `/root/.config/ai-factory-os/nghimmo.key` CHƯA được đọc hay sử dụng; live Nghimmo còn `NOT_RUN`.
- Evidence `evidence/staging-20261225/staging-unit-loaded.json` chỉ là verify + daemon-reload unit; staging vẫn `inactive/dead`, unit file chưa chứa adapter Nghimmo, `credential_contents_read: false`, `live_acceptance: NOT_RUN`.

## 2026-12-25 — giới hạn phiên thực thi và bàn giao

- Xác minh Terminal hiện tại: `.git` được mount read-only; `systemctl is-system-running` không kết nối được bus (`No data available`). Evidence thật: `evidence/execution-boundary-20261225.json`. Kết quả này chỉ mô tả phiên Codex hiện tại, không kết luận service trên host đang chạy hay dừng.
- Checkpoint Git mới nhất vẫn là `3156894`. Patch provider/recovery, probe readonly proc và cập nhật tài liệu còn trong working tree, **chưa commit và chưa deploy**; không tạo checkpoint thay thế hoặc né mount read-only.
- Probe `evidence/staging-20261224/readonly-proc.json` giữ hardening controller PASS nhưng FAIL tại ghi `/proc/self/uid_map`; child chưa chạy, nên fresh readonly proc **chưa được kiểm chứng**. Chưa có giải pháp sandbox đạt nghiệm thu.
- Trạng thái unit linked/inactive/chưa enable trong các mục 24/12 là bằng chứng lịch sử; chưa xác minh lại live trong phiên này. Không start Supervisor, không gọi API/Telegram hoặc sửa hardening để vượt blocker.
- Cần tiếp tục qua phiên VPS/operator boundary hợp lệ có quyền ghi Git của repo mới và truy cập systemd staging; giữ sandbox/AppArmor hiện có. Quyền dùng API/staging đã có, không cần xin lại. Đường dẫn credential staging và Telegram owner/chat IDs vẫn đang chờ thông tin; không đưa giá trị secret vào chat.
- Kết quả regression gần nhất vẫn **92 PASS, 0 SKIP**; kiểm thử provider dùng HTTPS giả lập, không phải native/live acceptance. Độc lập SSH, vận hành 24/7, Orimise/native recovery và Production vẫn chưa nghiệm thu; chưa thể xác nhận tắt Fedora. Backup ngoài VPS vẫn pending.
- Kiểm tra lại hồ sơ bàn giao: `git diff --check` PASS; `systemd-analyze verify` cả hai unit PASS. Đây là kiểm tra nội dung/cú pháp, không chứng minh service đã chạy. Không chạy lại unittest sau thay đổi chỉ ở tài liệu.

## 2026-12-25 — recovery API và supervisor preflight

- Supervisor kiểm tra doctor trước mỗi lần reserve/launch live; preflight FAIL giữ nguyên start budget và lịch sử. Đây là checkpoint `3156894`, chưa phải nghiệm thu service chạy nền thật.
- Provider phân loại lỗi từ mã JSON có cấu trúc; timeout/ngắt stream giữ request ledger ở trạng thái ambiguous và vẫn tính cap. Lỗi đóng kết nối không làm mất kết quả hoặc bỏ qua cập nhật ledger.
- Thêm 9 kiểm thử recovery: HTTPS giả lập; SQLite, durable IDs, backoff, retry giới hạn và Owner Gate auth/quota chạy thật trong test. Không phải Codex/Orimise end-to-end.
- Regression: **92 PASS, 0 SKIP**, 21.602s; log lưu tại `TEST_RESULTS.txt`. Không gọi API hoặc Telegram. Native sandbox, Orimise thật, SSH disconnect, soak 24h và Production **NOT_RUN**.
- Sandbox staging vẫn bị chặn; không xác nhận có thể tắt Fedora. Chưa thay đổi hardening hoặc service live.

## 2026-12-24 — credential FIFO không làm treo preflight

- Mở credential với `O_NONBLOCK` trước khi kiểm tra loại file; FIFO không có writer bị từ chối bằng `unsafe_secret_file`. Giữ kiểm tra owner, permission, symlink và kích thước.
- Regression subprocess có timeout kiểm chứng FIFO thật, không dùng credential thật. Toàn bộ suite: **76 PASS, 0 SKIP**, 19.261s; `git diff --check` và `systemd-analyze verify` hai unit PASS.
- Không chạy Supervisor/API/Telegram. Hai blocker sandbox và credential staging vẫn còn.

## 2026-12-24 — chẩn đoán preflight có mã lỗi an toàn

- Doctor giữ ba mã lỗi cố định của isolation/native Codex/nested sandbox để phân biệt blocker; lỗi khác vẫn được che bằng mã chung, không đưa raw exception ra báo cáo.
- Thêm kiểm thử lỗi đã biết, lỗi lạ/redaction và gate readiness. Fixture ELF chỉ phục vụ constructor; execution và identity được mock, không phải native/live acceptance.
- Regression: **75 PASS, 0 SKIP**, 19.096s. `git diff --check` và `systemd-analyze verify` hai unit PASS. Chưa gọi Orimise/Telegram hoặc bật Supervisor; blocker staging vẫn còn.

## 2026-12-24 — AFOS-V1 / bước 01: tiếp nhận và audit

- Đã đọc MASTER_MISSION.md, README.md, AGENTS.md và toàn bộ docs/.
- Baseline: `PYTHONPATH=src python3 -m unittest discover -s tests -v`: **43 tests PASS, 0 SKIP**, 4.016s. SQLite, filesystem, subprocess và Unix gateway chạy thật; Orimise/Telegram dùng fake, không phải live acceptance.
- Ban đầu .git chỉ đọc và chưa phải repository. Đã khởi tạo Git trong repo mới qua operator boundary của công cụ. Không push.
- Phiên phát triển là root; live controller phải từ chối root. Chỉ tìm thấy config mẫu, chưa có config staging được xác nhận cho bản mới. Không đọc credential hoặc state hệ thống cũ.
- Bubblewrap preflight local: **FAIL / môi trường chặn** `setting up uid map: Operation not permitted`. Không thay đổi sandbox, AppArmor hoặc sysctl.
- Chưa chạy Orimise thật, Codex sandbox end-to-end, Telegram thật, systemd staging, ngắt SSH hoặc soak 24h. **Chưa đủ điều kiện V1.0 / Production.**

## Kế hoạch đang thực hiện

1. Chẩn đoán staging không gọi API, lưu health/lifecycle và bằng chứng soak.
2. Sửa audit findings ở gateway, controller shutdown/recovery và bounded process; bổ sung regression tests.
3. Đưa persistent memory có giới hạn vào phiên worker, bảo toàn task/session/attempt/request ledger.
4. Nghiệm thu local bằng process thật: nền sau launcher thoát, kill/restart, graceful stop, backup/restore; lưu báo cáo.
5. Nghiệm thu live chỉ sau khi non-root staging, isolation và config hợp lệ; API trong caps, không tự nạp tiền.
6. Telegram bot staging riêng, vận hành 24h và SSH disconnect cần bằng chứng riêng; chưa tự cài service hoặc chuyển Production.

## Bước 02 — controller, memory và bằng chứng lifecycle

- Sửa gateway giữ lỗi cũ sau request thành công; auth/quota không tự hết hạn; discovery không sinh việc mới trong project đang chờ can thiệp.
- Worker nhận persistent memory/research theo project, đánh dấu untrusted. Rút gọn dữ liệu phụ trước khi serialize JSON; không cắt mục tiêu/nhiệm vụ.
- Dọn process group cả khi leader đã thoát. SIGTERM đánh thức tick dài để shutdown kịp thời.
- Thêm Run ID, heartbeat bằng thời gian monotonic, ticks, max gap, graceful/failed/interrupted status. Crash recovery giữ nguyên candidate, Task ID, session history và request ledger; request chưa rõ kết quả chuyển ambiguous, không hoàn cap.
- Thêm CLI `doctor` không gọi mạng/đọc nội dung secret, `health` phân biệt local/mock continuity với live/SSH/Production acceptance.
- **55/55 tests PASS**, 0 SKIP, 4.036s. Có SIGKILL giữa task + restart bằng process thật, và SIGTERM trong tick 3600s; API request trong fault fixture là bản ghi giả lập, không phải API thật.
- `systemd-analyze verify deploy/ai-factory-os.service`: PASS cú pháp. Không cài/start service.

## Bước 03 — chuyển context chủ động và phục hồi cùng nhiệm vụ

- Checkpoint đầu phiên: `eda293c`, working tree sạch; baseline chạy lại 55/55 PASS.
- Gateway giữ boundary context/payload cho tới khi kết thúc phiên, chặn retry trong cùng context. Runner dừng process group ngay khi boundary được quan sát thay vì đợi hết session timeout; auth/quota/request cap cũng dừng kịp thời.
- Prompt yêu cầu lưu từng bước nhỏ và NEXT_TASK.md có Task ID trước khi context lớn. Phiên kế tiếp nhận mục tiêu đầy đủ, checkpoint và handoff rút gọn; không reset attempt hoặc ledger.
- **59/59 unittest PASS, 0 SKIP**, 8.674s. Test mới chạy process Python và Unix HTTP thật: gần envelope byte → provider context error → phiên thứ ba hoàn thành trong cùng task/attempt; 3 Session UUID và 3 checkpoint khác nhau, request lỗi vẫn tính cap. Kiểm tra thêm stagnant và request cap xuyên phiên.
- Codex CLI/model/provider trong test mới là **fixture mô phỏng**; chưa có bằng chứng token context hoặc compaction Codex thật. Không gọi paid API/Telegram, không đổi isolation hoặc service.

## Bước 04 — supervisor nền và nghiệm thu process có report

- Checkpoint bước 03: `de2c951`. Thêm `background`: supervisor/controller dùng process session riêng, stdin/stdout/stderr đóng; readiness sau tick đầu; live từ chối root trước khi launch.
- Supervisor giữ lock riêng, tự restart controller exit lỗi, backoff có giới hạn. Ngân sách `max_controller_starts` được reserve bền trước Popen và không reset qua restart supervisor; exhausted yêu cầu operator xét tăng cap, health hiển thị rõ. Graceful stop không tự restart.
- Thêm harness `python3 -m ai_factory.acceptance --directory <thư mục mới>` chỉ mock/state mới, không nhận config live. Báo cáo: `evidence/local-background-20261224/report.json`: **PASS**, 1.720s; launcher thoát, process độc lập, SIGKILL/tự restart, cùng Task ID/candidate, giữ session và request ambiguous, SIGTERM dừng sạch.
- **62/62 unittest PASS, 0 SKIP**, 13.476s. Process/SQLite thật; provider/Codex và request in-flight của harness là **mô phỏng/metadata fixture**. Test duplicate supervisor và giữ start budget qua restart PASS. Không gọi API/Telegram, không cài service hoặc đụng hệ thống cũ.
- Chưa kiểm chứng native Codex/model context, SSH disconnect thật, reboot, 24h, production. `health_after_stop.healthy=false` là đúng vì harness đã dừng controller; không biến thời lượng ngắn thành soak PASS.

## Bước 05 — regression và checkpoint Self-Bootstrapping

- Checkpoint source/test: `9412f29`, bảo toàn toàn bộ thay đổi kế thừa. **69 unittest PASS, 0 SKIP**, 19.423s với lệnh bắt buộc; log ở `TEST_RESULTS.txt` và `evidence/self-bootstrap-20261224/unittest.log`. `git diff --check` PASS.
- Context boundary dựa token usage/ledger; retry không reset rotation, stale, started hoặc request caps. Candidate A → B → A không tính thành tiến bộ; repair verified chỉ reset stale có chủ đích. Chưa nghiệm thu context/compaction bằng Codex thật.
- Private FIFO lifeline dừng controller khi Supervisor chết; giữ Bubblewrap die-with-parent. Readiness sau preflight/lock và đăng ký controller, không chờ task đầu kết thúc. Controller start budget vẫn bền vững; runner verification hỗ trợ unittest từ `/work/src`.
- `evidence/self-bootstrap-20261224/report.json`: **PASS**, 1.621s, detached launcher/SIGKILL/restart/giữ IDs và ledger/graceful stop. Process/SQLite thật; Codex/provider/request fixture **mô phỏng**. Harness đã dừng Supervisor; không có live staging được khởi chạy ở bước này.
- Probe ngoài tool sandbox qua operator boundary: `preflight-short-state.json` xác nhận **AF_UNIX PASS, Bubblewrap PASS**. Lỗi socket probe trước là path dài 117 byte; probe ngắn 81 byte PASS. Kết quả này thay thế nhận định host bị chặn uid map; chưa xác nhận isolation dưới tài khoản staging.
- **Live NOT_RUN**: phiên hiện tại root; chưa được cung cấp tài khoản non-root và config staging của repo mới; native Codex chưa xác minh (PATH là JS wrapper). Probe cố ý dùng secret chưa cấp, không đọc key hoặc gọi mạng. Đã hỏi operator về provisioning, không dùng cài đặt/state cũ.
- Chưa bàn giao nhiệm vụ phát triển còn lại cho Supervisor. Điều kiện bàn giao: Codex + Orimise thật PASS trong caps và Supervisor staging nền có bằng chứng health/ledger. Không gọi Telegram, cài service, reboot, push hoặc đổi isolation.

## 2026-12-24 — staging riêng và native sandbox gate

- Probe sửa `evidence/staging-20261224/sandbox-v2.json` đã chạy thật: controller protected proc readonly **PASS**, worker isolation/native Codex/nested sandbox **FAIL** với fresh proc EPERM. Exit1, simulated=false, network requests0; evidence có hashes source probe/unit. Giữ historical probe và caveat, không lặp cùng phép thử hoặc bỏ hardening.

- Source checkpoint `4bdb3e9`: preflight yêu cầu native Codex chạy nested tool sandbox, không chỉ `--version`. Regression **72 PASS, 0 SKIP**, 19.191s (`TEST_RESULTS.txt`); các preflight unittest dùng mock.
- Đã provision thật account `afos-staging` UID995/GID987/nologin, state mới 0700 và unit staging linked, inactive/chưa enable. Bind mounts riêng không cấp account quyền traverse `/root`. Native ELF Codex 0.180.0 có sẵn, chưa nghiệm thu trong sandbox staging.
- Doctor trong unit thật đã chặn Supervisor; journal xác nhận skip ExecCondition, không chạy ExecStart, SQLite logical state không đổi, không dùng API/start budget. `systemctl start` exit0 không chứng minh service active.
- Sandbox staging **FAIL**: fresh proc Bubblewrap gặp EPERM với ProtectKernelTunables/locked proc mounts. Giữ hardening; không bind host proc, không fallback host, không dùng experimental matrix làm acceptance. Probe cũ có giả định sai về `/sys` và process count; giữ lịch sử, sửa probe trước ghi run mới.
- Chờ đường dẫn credentials được phép dùng cho staging mới và Telegram IDs (đã hỏi); không đọc credential hệ thống cũ. User đã cấp quyền staging/Orimise/Telegram nghiệm thu, không cần xin lại quyền. Chưa gọi mạng hoặc gửi Telegram hoàn thành.
- Evidence: `evidence/staging-20261224/`. Orimise/Telegram/native context/SSH/24h vẫn **NOT_RUN**; chưa thể báo tắt Fedora.

## 2026-12-24 — staging diagnostic bổ sung

- `ProcSubset=pid` giữ full hardening nhưng Bubblewrap FAIL vì thiếu `/proc/sys/kernel/overflowuid`; worker/native/nested vẫn chưa đạt. Evidence `evidence/staging-20261224/proc-subset.json`; không gọi mạng, không sửa official unit theo diagnostic.
- `systemd-analyze verify` cho cả hai unit và `git diff --check` PASS. Regression gần nhất: **72 PASS, 0 SKIP**, 19.191s; native/live acceptance không được tính từ unittest.
- Chưa đủ điều kiện bật Supervisor hoặc gửi Telegram cho phép tắt Fedora. Hai blocker vẫn là sandbox và vị trí credential staging được phép dùng.

## 2026-12-24 — chặn restart khi preflight chưa đạt

- Source checkpoint kế thừa `599870b`. Supervisor kiểm tra doctor trước reserve start và chạy lại sau mỗi controller crash; FAIL dừng với `controller_preflight_failed`, không launch, không retry và giữ nguyên starts/history. Cap hết không probe; SIGTERM trong probe không launch. Background live có deadline 90s, chỉ trả fixed safe reasons; main exit1 khi preflight FAIL.
- **83 unittest PASS, 0 SKIP**, 20.544s, `TEST_RESULTS.txt`. Bảy test bổ sung dùng doctor/child/time **mô phỏng** để kiểm tra fail-closed, recheck sau crash, redaction, cap, stop và deadline. Các test process/SQLite kế thừa chạy thật; không biến regression thành nghiệm thu live.
- `systemd-analyze verify` cả hai unit và `git diff --check` PASS. Không gọi API/Telegram, không start service, không đổi hardening hoặc reset staging DB. Hai blocker staging vẫn còn: fresh proc EPERM và đường dẫn credential/Telegram IDs chưa được cấp. Orimise, native context recovery, ngắt SSH, Telegram và soak24h **NOT_RUN**; chưa đủ điều kiện tắt Fedora.

## Tiếp tục phiên có quyền host — 2026-12-25

- Xác minh root (uid/gid 0), quyền ghi repo/Git và truy cập systemd trong phiên mới. Giới hạn read-only/bus ở evidence phiên trước là lịch sử, không áp dụng phiên này.
- systemd degraded: chỉ rc-local.service failed; staging loaded, inactive/dead, Result=success, ExecMainStatus=0, chưa enable. Không can thiệp rc-local hoặc dịch vụ cũ.
- Regression kế thừa chạy lại: 92 PASS, 0 SKIP trong 23.266s; git diff --check PASS. HTTPS recovery vẫn mô phỏng, chưa nghiệm thu API/native live.
- Lưu toàn bộ patch/provider tests/probe/evidence kế thừa vào checkpoint trước chẩn đoán mới; chưa start staging, gọi API hoặc Telegram.

## 2026-12-25 — xác minh lại host và checkpoint sạch

- HEAD kế thừa `1edf956`, bao gồm toàn bộ thay đổi từ checkpoint `3156894`; working tree sạch trước công việc mới. Root UID/GID 0, repository và `.git` writable, systemd truy cập được.
- Staging inactive/dead, MainPID 0; systemd degraded do duy nhất rc-local failed. Journal chỉ phân loại an toàn: process thoát mã 2, chưa xác định lỗi script. Không sửa dịch vụ ngoài staging hoặc đọc raw logs/credential.
- Đồng bộ NEXT_TASK để loại bỏ blocker quyền truy cập đã lỗi thời. Chưa start staging/API/Telegram; sandbox và credential vẫn là gate bắt buộc.

## 2026-12-25 — phân biệt UID mapping và proc mount

- Sửa diagnostic operator chờ child_ready sau info-fd; Bubblewrap xuất info-fd trước khi child ghi UID map. Không thay runner hoặc sandbox worker.
- Probe thật dưới đầy đủ staging hardening: UID 995 ở controller, map `0 995 1`, namespace user/mnt/pid/net riêng đều PASS. Fresh readonly proc vẫn FAIL với EPERM; bằng chứng `evidence/staging-20261225/bwrap-readonly-proc-ready.json`. Evidence trước handshake được giữ để thấy race, không tính là lỗi UID mapping runtime.
- Capability mount chỉ tồn tại trong user namespace của diagnostic cố định, không đưa vào worker; không bind host proc, state, credential hoặc mạng vào child. Không sửa AppArmor hoặc unit staging.
- Kernel journal trong cửa sổ chẩn đoán không có record AppArmor phù hợp; chưa đủ kết luận loại trừ AppArmor. Chưa chạy API, Telegram hoặc start staging.

- Regression hoàn tất sau sửa handshake: **92 PASS, 0 SKIP**, 21.678s. `systemd-analyze verify` hai unit và `git diff --check` PASS. Đồng bộ ACCEPTANCE để thay thông tin quyền cũ bằng bằng chứng host hiện tại; không nâng trạng thái live acceptance.

## 2026-12-25 — topology và điều kiện credential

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

### Checkpoint bảo toàn phiên tiếp tục

- Thu hồi regression đang chạy: 92 PASS, 0 SKIP, 23.331s; exit 0. `git diff --check` PASS. Bảo toàn patch/evidence proc alias kế thừa; không áp dụng runtime.
- Tiếp tục điều tra chỉ khi giữ toàn bộ hardening. Chưa chạy live, chưa đọc credential hoặc sửa dịch vụ khác.

## Checkpoint giám sát EOF — 2026-12-25

- Bảo toàn và nghiệm thu patch kế thừa trong runner: đóng stdout không còn bị coi là child exit; deadline, cancel và interrupt vẫn được giám sát. Giữ kill process group khi hoàn tất.
- Chạy đúng regression command của AGENTS: Ran 94 tests in 25.452s; ; OK. Không SKIP; kết quả trong TEST_RESULTS.txt. Đây là kiểm thử local, không thay thế live acceptance.
- Staging vẫn inactive; systemd failed duy nhất rc-local.service. Không sửa dịch vụ ngoài staging. Sandbox và credential tiếp tục chặn live.

## Checkpoint diagnostic proc subset trực tiếp — 2026-12-25

- Bảo toàn hai tệp kế thừa chưa commit: `deploy/probe_proc_subset.py` và `evidence/staging-20261225/proc-subset-direct.json`. Probe chạy thật bằng UID995, đầy đủ staging hardening, thêm PrivateNetwork và ProcSubset=pid; không gắn state/config/credential.
- Controller proc subset che kernel paths PASS; unshare user namespace thành công, nhưng ghi setgroups EACCES trước UID mapping. Fresh proc mount chưa chạy; không diễn giải lỗi harness là mount FAIL.
- Xác minh lại root UID/GID0, systemd degraded chỉ do rc-local.service; staging inactive/dead, Result=success, MainPID0. Không sửa dịch vụ khác.

## Checkpoint mapping/AppArmor — 2026-12-25

- Bảo toàn patch kế thừa: probe trực tiếp thử thứ tự mapping giống Bubblewrap (`uid_map → setgroups → gid_map`), ghi nhận identity/dumpable và errno có cấu trúc.
- `evidence/staging-20261225/proc-subset-mapping-order.json`: UID995, full hardening + PrivateNetwork + ProcSubset=pid; kernel paths hidden PASS; userns thành công, dumpable=1; uid_map FAIL/EPERM. Audit allowlist xác nhận profile `unprivileged_userns` từ chối sys_admin. Fresh proc mount **NOT_RUN**, không gộp với lỗi mount_too_revealing của Bubblewrap. Không thay AppArmor, unit hoặc staging runtime.
- Regression bắt buộc: **94 PASS, 0 SKIP**, 25.490s; `TEST_RESULTS.txt`. Systemd degraded chỉ do rc-local; staging inactive. Live API/native/context/crash/SSH/Telegram vẫn chưa nghiệm thu; credential staging còn thiếu.

## 2026-12-25 — private Bubblewrap và native sandbox PASS cục bộ

- Bảo toàn patch/build/probe kế thừa, không sửa Bubblewrap hoặc AppArmor của host. Private Bubblewrap 0.9.0 chỉ đọc overflow IDs ở nhánh mapping cần chúng và mount proc với subset=pid; nguồn/hash được ghi trong evidence.
- Probe đầu `private-bwrap-subset.json` FAIL do giả định sai mapping. Source xác nhận --dev tạo user namespace trung gian; probe sửa xác minh UID/GID thực tế khác root, map cuối 995→0 và 987→0 trong namespace cha trung gian, tất cả CapEff/Prm/Inh/Amb=0 và NoNewPrivs=1. Không coi map namespace trung gian là host-root.
- `evidence/staging-20261225/private-bwrap-verified-071350.json`: transient unit UID995, full hardening + ProcSubset=pid + PrivateNetwork; controller subset, worker isolation, native Codex0.180.0 và nested Codex sandbox **PASS thật**. Worker chỉ có loopback, kernel proc paths và host paths bị ẩn, AppArmor attachment giữ nguyên. Không mount config/state/credential, không gọi mạng.
- Thu hồi regression phiên kế thừa: **94 PASS, 0 SKIP**, 25.800s, exit0 (`TEST_RESULTS.txt`). Chưa chạy upstream Bubblewrap tests, chưa đưa private binary vào staging runtime.
- Host root; systemd degraded chỉ có rc-local.service failed. Staging chưa start. Live API/context/crash/SSH/Telegram/handoff vẫn NOT_RUN vì credential staging chưa được cấp.

## 2026-12-25 — checkpoint upstream Bubblewrap ban đầu

- Thu hồi session kế thừa 28147; lưu probe và evidence `bwrap-upstream-071825.json`: test-utils, specifying-pidns, specifying-userns PASS; test-run FAIL127 do awk symlink tới /etc/alternatives không có trong sandbox /etc trống; seccomp SKIP vì thiếu module Python. Không coi đây là upstream suite PASS.
- Xác minh root UID/GID0, systemd degraded duy nhất rc-local.service; staging inactive/dead, Result=success. Không sửa dịch vụ ngoài staging, không đọc credential hoặc gọi API/Telegram.
- Tiếp theo sửa harness cung cấp awk executable read-only (không bind host /etc), chạy lại upstream trước gate runtime. Regression94 PASS/0 SKIP là kết quả kế thừa, chưa chạy lại ở checkpoint chỉ lưu bằng chứng này.

## 2026-12-25 — checkpoint upstream và giới hạn proc

- Bảo toàn harness awk và cả evidence `bwrap-upstream-072156.json`, `bwrap-upstream-072226.json`. Lần đầu FAIL do đích symlink chưa có; lần sau test-utils, specifying-pidns, specifying-userns PASS. test-run qua 36 assertions rồi FAIL tại tùy chọn --disable-userns do /proc/sys bị subset=pid ẩn. Runner thực tế không dùng tùy chọn này. test-seccomp SKIP vì thiếu module Python seccomp. Không sửa test để đổi FAIL/SKIP thành PASS.
- Chưa thay staging runtime; tiếp theo đóng gói build tái lập, kiểm tra gate riêng cho đường runner thực tế và doctor không gọi mạng. Regression 94 PASS/0 SKIP là kết quả kế thừa, chưa chạy lại ở checkpoint lưu evidence.

## 2026-12-25 — checkpoint driver build offline

- Bảo toàn hai script build kế thừa chưa commit; sửa đường profile AppArmor đúng, kiểm ancestor destination thuộc root và không writable bởi tài khoản khác, dừng transient build khi client timeout. Chưa build hoặc triển khai artifact mới.
- Xác minh root UID/GID0, quyền ghi repo/.git; systemd degraded duy nhất rc-local.service, staging inactive/dead Result=success MainPID0. Không sửa dịch vụ ngoài staging.
- Regression 94 PASS/0 SKIP là bằng chứng kế thừa; sẽ chạy lại sau gate artifact/runner.

## 2026-12-25 — build artifact offline tái lập

- Build thật bằng UID staging, PrivateNetwork và full hardening, không gọi mạng; exit0. Artifact root:root0755, SHA256 `3c0f737d6089406c0376019d9d96649df2bba15344e61b79f1102cf46fe79aca` khớp tuyệt đối build trước. Provenance: `evidence/staging-20261225/bwrap-reproducible-build.json`.
- Hash Bubblewrap host và profile AppArmor không đổi. Chưa thay staging runtime; tiếp theo gate isolation/native/runner/doctor với artifact root-owned. Regression94 PASS/0 SKIP là kết quả kế thừa.
# Tiếp tục Xpiki — 2026-12-25

- Điểm xuất phát Git `1ca3139`. Giữ nguyên bằng chứng chưa theo dõi `evidence/staging-20261225/staging-unit-loaded.json`.
- Thêm mode Xpiki và mẫu staging riêng, endpoint `https://api.xpiki.com/v1`, model `gpt-6.3-astra`, reasoning high cho planner và Native Codex. Không thay cấu hình Orimise. Mẫu cố ý không khởi chạy khi thiếu giá trị context được khai báo xác minh. Ngân sách vận hành không vượt giới hạn khai báo và vẫn tuân thủ cap nội bộ; khai báo tự nó không chứng minh giới hạn provider.
- Regression `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m unittest discover -s tests -v`: 98 PASS, 0 SKIP, 25.783s. Các kiểm thử Xpiki và lỗi provider sử dụng fixture, không gọi mạng. Đã bổ sung phân loại HTTP 502/503/504.
- Bằng chứng kế thừa `evidence/staging-20261225/actual-runner-readiness.json` ghi preflight non-root, Bubblewrap và native Codex PASS dưới unit diagnostic, thiếu credential, không có API request. Đây không phải nghiệm thu Xpiki. Báo cáo provider PASS do owner cung cấp chưa được xác minh lại trong phiên này.
- Không thấy tên biến môi trường phù hợp Xpiki/API key/credential khi kiểm tra tên biến, không đọc hay in giá trị secret. Chưa lưu key. Phiên hiện tại không kết nối được systemd bus. `.git` được mount read-only trong phiên; checkpoint Git mới chưa tạo.
- NOT_RUN: Xpiki live và context limit, Native Codex qua Xpiki, systemd Supervisor/Controller, recovery live, ngắt SSH thật, Telegram và production. Không có cơ sở xác nhận được tắt Fedora.


## Checkpoint Mốc 1 — Nghimmo adapter và regression — 2026-12-25

- Giữ nguyên checkpoint adapter `bfbfdb4` và các thay đổi sẵn có trong working tree. Đã bổ sung hỗ trợ systemd `LoadCredential` cho credential root-owned `0440`, chỉ chấp nhận khi đường dẫn nằm trực tiếp trong `CREDENTIALS_DIRECTORY`; staging service dùng cấu hình `nghimmo.toml`.
- Chạy lại đầy đủ `PYTHONPATH=src python3 -m unittest discover -s tests -v` trên working tree hiện tại: **105 PASS, 0 SKIP, 0 lỗi**, 25.528s. `git diff --check` sạch.
- Mock tests của provider và test đọc systemd credential đều chạy offline. Đây không phải bằng chứng nghiệm thu live. Không có nội dung credential được ghi ra output hoặc lưu trong Git.
- Checkpoint bổ sung lưu trong Git sau khi chạy test. Mốc 1 hoàn tất, chuyển sang Mốc 2.

## 2026-12-25 — Live acceptance và chuẩn bị Self-Bootstrapping

- Nghimmo Responses API, streaming và SQLite ledger: PASS live.
- Systemd LoadCredential, non-root, Bubblewrap và Native Codex preflight: PASS.
- Native Codex tạo mã nguồn và sản phẩm vượt qua 3 kiểm thử độc lập.
- Gateway sequential queue: PASS live, không còn HTTP 429 do request đồng thời trong lượt nghiệm thu.
- Context rotation, phục hồi cùng Task ID, bảo toàn checkpoint và lịch sử request: đã quan sát live.
- Controller tự lập lịch repair và thực thi repair; sản phẩm sửa lỗi PASS 3 kiểm thử độc lập. Hoàn tất lifecycle repair chính thức vẫn PARTIAL do giới hạn ngân sách.
- Native Codex verification-only task: PASS end-to-end, trạng thái succeeded.
- Supervisor và Controller chạy nền systemd: PASS live.
- Ngắt SSH thực tế: PASS ngắn hạn; Supervisor và Controller giữ nguyên PID, ticks tăng từ 30 lên 49.
- Regression: 124 PASS.
- Evidence lưu tại evidence/staging-20261225/.
- Chưa nghiệm thu: tự phát triển dài hạn, Telegram thật, quản lý nhiều dự án live, backup ngoài VPS, reboot và soak 24 giờ.
- Không thay đổi AI-Factory cũ hoặc YouTubePilot AI.

## 2026-12-25 — Non-root regression acceptance

- Fixed seven test portability failures.
- Host regression: 124 PASS.
- Non-root Bubblewrap regression: 124 PASS.
- No API requests or security-policy changes.
- Self-Bootstrapping remains blocked by workspace_integrity.
- Forbidden .git and .codex directories found in candidate.

## 2026-12-25 — First verified self-bootstrap patch

- Controller generated the authorized workspace isolation patch.
- Added .staging to excluded runtime directories.
- Protected tests remained unchanged.
- Independent non-root sandbox regression: 127 PASS.
- Patch accepted by operator, not automatically by Controller.
- Original task history remains blocked and intact.
- Runtime marker handling remains under investigation.

## 2026-12-25 — Runtime interruption recovery accepted

- Reproduced native sandbox marker residue after forced interruption.
- Runner safely removes only new, empty runtime markers.
- Nonempty directories and symlinks fail closed.
- Host regression: 133 PASS.
- Non-root sandbox regression: 133 PASS.
- Real interrupted sandbox recovery and durable checkpoint: PASS.
- No API usage or security-policy relaxation.
- Gateway/model execution used an offline fixture.
- Next gate: automatic live Self-Bootstrapping completion.

## 2026-12-25 — Second verified autonomous patch

- AI normalized reserved workspace directory names.
- Existing tests and three protected acceptance tests unchanged.
- Independent non-root regression: 136 PASS.
- Three context sessions preserved task identity and checkpoints.
- All eight authorized API requests recorded.
- Budget enforcement stopped the task correctly.
- Operator independently verified and accepted the patch.
- Controller still requires autonomous acceptance improvements.

## 2026-12-25 — Autonomous boundary acceptance

- Host regression: 143 PASS.
- Non-root sandbox regression: 143 PASS.
- Explicit task-scoped acceptance policy implemented.
- Controller completed a task at context rotation.
- Real independent verifier executed successfully.
- One worker session and one verification run.
- Protected tests and checkpoint preserved.
- Worker simulated; no external API usage.
- Final live self-bootstrapping acceptance remains pending.

## Self-Bootstrapping V3 live attempt

- Baseline and native preflight passed.
- Six authorized API requests recorded.
- Two context rotations preserved task identity and checkpoints.
- No source progress; Controller stopped with stagnant status.
- Budget and workspace integrity preserved.
- No additional API requests authorized.

## Scoped development prompt optimization

- Host regression: 145 PASS.
- Non-root sandbox regression: 145 PASS.
- Explicitly scoped tasks receive a minimal task-specific prompt.
- Unnecessary project inventory and handoff context omitted.
- Controller retains independent test verification.
- Boundary diagnostics record only bounded safe metadata.
- Live effectiveness and token savings remain unverified.
- No external API requests used.

## Self-Bootstrapping V4 live attempt

- Baseline and native preflight passed.
- Two API requests recorded within the twelve-request limit.
- Controller stopped with invalid_handoff.
- Source and protected tests remained unchanged.
- Second API request recorded zero usage.
- Root cause of invalid handoff remains unverified.
- Further live retries paused pending protocol diagnostics.

## 2026-12-25 — Structured output and handoff recovery

- Host regression: 155 PASS.
- Non-root sandbox regression: 155 PASS.
- Strict final handoff parser implemented.
- Safe diagnostic categories preserve sensitive data boundaries.
- Native Codex supports --output-schema.
- Strict schema argument and file permissions verified.
- Provider schema compatibility still requires live verification.
- No additional external API requests.

## 2026-12-25 — Live Self-Bootstrapping V5 accepted

- AI autonomously implemented an authorized source improvement.
- Native Codex and Nghimmo executed with structured output enabled.
- Controller independently verified all 158 tests.
- Task automatically reached succeeded in one attempt.
- Used 4 of 12 permitted API requests.
- Protected tests preserved.
- Verified durable checkpoint and SQLite integrity.
- Independent AST audit confirmed only .aws was added to exclusions.
- Final host and non-root regression: 158 PASS.
- Bounded live self-bootstrapping: PASS.
- Continuous autonomous operation and production deployment remain pending.

## 2026-12-25 — Autonomous Planner safety gates

- Host regression: 164 PASS.
- Non-root sandbox regression: 164 PASS.
- Planner authority and state revalidated after model requests.
- Stop, inactive project, API gate and blocked-project protections verified.
- All six new planner tests passed.
- No external API requests.
- Live autonomous task generation remains pending.

## 2026-12-25 — Autonomous Development V1 partial acceptance

- Real autonomous Planner created Task 1 from an empty queue.
- No manually submitted tasks.
- Native Codex implemented multiplication successfully.
- Generated candidate passed 5 unit tests.
- Independent multiplication verification passed.
- Task stopped at its five-request budget.
- Original protected test file was modified.
- Candidate checkpoint and SQLite integrity remained valid.
- Task completion and second autonomous task are not accepted.
- Next: strengthen protected-test enforcement at worker boundaries.

## 2026-12-25 — Protected-test boundary enforcement

- Host regression: 169 PASS.
- Non-root sandbox regression: 169 PASS.
- Protected test integrity checked at every worker boundary.
- Done, continue, timeout, context rotation and request-limit cases verified.
- Original session stop reasons preserved.
- Explicit instruction to create new test files added.
- All five new boundary regression tests passed.
- No external API requests.
- Autonomous Development V1 live recovery remains pending.

## 2026-12-25 — Autonomous Development V1 candidate recovery

- Operator-assisted recovery completed in a non-root sandbox.
- AI-generated multiplication implementation preserved.
- Original protected test restored byte-for-byte.
- Four generated tests separated into an independent test file.
- Recovered candidate passed all five unit tests.
- Independent functional verification passed.
- Original task identity and blocked status preserved.
- All six historical API requests preserved.
- Failed and recovered checkpoints retained.
- Recovery external API requests: zero.
- Autonomous continuation and second task remain pending.

## 2026-12-25 — Verified candidate recovery mechanism

- Host regression: 174 PASS.
- Non-root sandbox regression: 174 PASS.
- Operator-authorized pinned candidate verification implemented.
- Exact test count and protected tests required.
- Wrong checkpoints and verifier mutations rejected.
- Verification-only path does not invoke paid planner or worker.
- Five new recovery tests passed.
- Real recovered candidate acceptance remains pending.

## 2026-12-25 — Real recovered candidate acceptance

- Task 1 reached succeeded through the official Controller.
- Real non-root verifier accepted all five tests.
- Protected tests and recovered checkpoint preserved.
- Original Task ID, attempts and rotations retained.
- All nine historical API requests preserved.
- Verification-only recovery used zero additional API requests.
- Recovery authorization consumed.
- Operator-assisted recovery accepted.
- Next: autonomous discovery and execution of Task 2.

## Autonomous Development V1 — final bounded outcome

- Real Planner autonomously generated two tasks.
- Task 1 succeeded through operator-authorized candidate recovery.
- Task 2 exhausted its bounded API budget without source progress.
- All 18 authorized requests consumed.
- Original task history and checkpoints preserved.
- SQLite integrity passed.
- No further live API calls authorized for V1.
- Next: persistent lifetime budget and no-progress diagnostics.
- Fully autonomous development remains partial.

## 2026-12-26 — Autonomous Development V1 task completion

- Both autonomously planned tasks reached succeeded.
- Task 2 created calculator subtraction and separate new tests.
- Independent verification: 8 tests passed.
- Original protected tests and historical ledger preserved.
- Continuation required 6 additional requests, 24 in total.
- Task 1 required operator-assisted recovery.
- Task 2 succeeded after operator-authorized retry.
- Continuous unattended operation remains unverified.
- Next: autonomous development of the actual AI-Factory OS source.

## 2026-12-26 — Autonomous Graph V4

- Host and non-root regression: 297/297 PASS.
- Batch recovery: 3 of 4 tasks succeeded.
- Final graph: 10 succeeded, 20 blocked.
- Historical project ledger: 245 API requests preserved.
- No candidate source modifications or new tests.
- Full autonomous graph development: INCOMPLETE.
- Next architecture: execution-first development.

## Execution-First V1 — 2026-12-26

- Host and non-root baseline: 305 tests passed.
- Real autonomous planner created one bounded task.
- No manual task submission.
- Native Codex created one new regression test file.
- Independent verification: 306 tests passed.
- Mutation verification: intentional defect detected.
- All existing candidate files and protected tests preserved.
- Total live API requests: 8.
- Historical V4 ledger: 245 requests preserved unchanged.
- Execution-First V1 bounded live acceptance: PASS.
- Generated candidate awaits source review before promotion.
- Continuous autonomous operation remains unverified.

## 2026-12-27 — Durable multi-project fairness

- Xác minh phiên thực thi `afos-staging` UID 995, GID 987 trong workspace được phép ghi.
- Checkpoint đầu phiên `cce4fce1fe50c2b7a102f8bda287ce968c73e0e2` được bảo toàn.
- Thêm bảng SQLite `project_fairness` và lựa chọn project có ít lượt claim nhất trong cùng mức ưu tiên.
- Repair vẫn đứng trước work và research. Bộ đếm phục vụ sống qua reopen Store và không chạm task/session/request ledger.
- Regression trước patch `1738 PASS, 0 SKIP`, 88.074s. Focused fairness `2 PASS`.
- Regression sau patch `1740 PASS, 0 SKIP`, 94.164s.
- Đây là kiểm thử offline/local. Không gọi API trả phí hoặc Telegram, không start/deploy service, không đọc credential và không thay đổi sandbox/AppArmor.
- Live Codex/Orimise, Telegram thật, SSH independence, backup ngoài, soak 24 giờ và Production vẫn `NOT_RUN`.

## 2026-12-27 — Public web search adapter

- Thêm Wikipedia API adapter HTTPS với hostname cố định, DNS public pinning, giới hạn query/response/results và không theo redirect.
- Tích hợp planner qua `web_search_enabled`, mặc định tắt và chỉ chạy ở mode live. Bật cờ sẽ gửi project goal tới Wikipedia, được ghi rõ trong SECURITY/README.
- Search result titles là dữ liệu untrusted. Adapter không tự đăng ký URL hoặc tải trang từ kết quả.
- 6 test focused PASS bằng HTTP fixture; không có request Internet thật.
- Full suite trong sandbox hiện tại: FAIL (1745 tests, 66 failures, 44 errors). Case đại diện lỗi tại bind AF_UNIX với `PermissionError: Operation not permitted`; test sandbox child cũng không tới crash boundary. Đây là blocker môi trường chạy, chưa thể coi full regression sau patch là PASS.
- Không tạo được Git commit mới vì lần ghi index bị từ chối với `Read-only file system`; HEAD giữ nguyên `5c8026225b76222ee8e9cd15bedf136d20f11e1b`, không có `index.lock`. Source/test/docs hiện vẫn là thay đổi working tree chưa checkpoint.
- Điều tra môi trường xác nhận `.git` mount `ro`, trong khi workspace cha mount `rw`. `os.access(.git/index, W_OK)=False`, `statvfs` báo read-only. Không thử lại Git write.
- AF_UNIX bind trong workspace trả `EPERM`. Bubblewrap probe trả `NETLINK_ROUTE Operation not permitted`. Tiến trình có UID 995, `NoNewPrivs=1`, `Seccomp=2`. Không thay sandbox/AppArmor.
- Regression focused sau cập nhật gồm 41 test và đạt `41 PASS`. Config mẫu live/staging load được với `web_search_enabled=false`. `compileall` và `git diff --check` PASS.
- Chưa chạy live web search. Codex/Orimise live, Telegram thật, SSH, backup ngoài, 24h soak và Production vẫn `NOT_RUN`.
# 2026-12-27 — mốc 0.4 offline, Git release và runtime quota

- Thêm `src/ai_factory/git_release.py`. Worktree detached được tạo từ Git ref hợp lệ, commit SHA được lưu, metadata ghi nguyên tử với quyền 0600. Release journal yêu cầu các trạng thái `prepared`, `approved`, `active` và rollback có operator approval. Không push, không start service và không deploy production.
- Thêm `src/ai_factory/runtime_quota.py`. Guard kiểm tra wall time, CPU time, RSS, số tiến trình và dung lượng trống. Không đọc được process hoặc disk thì từ chối tiếp tục. `runner.py` áp dụng guard cho worker, còn `Config` có `max_cpu_seconds`, `max_memory_mb` và `max_processes` với giá trị mặc định bảo thủ.
- Kiểm thử mới `tests/test_git_release.py` và `tests/test_runtime_quota.py` cùng các test config/preflight liên quan: **16 PASS, 0 FAIL**. Đây là kiểm thử local/offline, gồm Git repository tạm và fixture `/proc`.
- Hồi quy bắt buộc phiên này đã chạy đủ **1.746 tests** nhưng **66 FAIL, 44 ERROR**. Nguyên nhân quan sát được gồm `AF_UNIX bind EPERM` và native Bubblewrap/candidate preflight không khả dụng trong sandbox phiên hiện tại. Kết quả này đánh dấu **BLOCKED**, không đổi thành PASS và không sửa sandbox để vượt gate.
- Native Codex, Bubblewrap đầy đủ, cgroup/resource exhaustion trên Fedora, Git remote, production deployment, Telegram thật, backup ngoài VPS và soak 24 giờ vẫn **NOT_RUN**.

## 2026-12-27 — sửa hồi quy Runtime Quota 0.4

- Đã xác định `runtime_quota_workspace_missing` phát sinh từ fixture Context Recovery gọi `_run` thiếu workspace sau khi hợp đồng runner chuyển sang bốn đối số. Fixture đã truyền workspace thật qua mọi vòng quay context.
- Đã sửa race trong `bounded_process`. Worker kết thúc nhanh được drain output trước khi quota cố đọc `/proc` của PID đã biến mất. Process đang chạy vẫn bị từ chối khi không thể inspect.
- Handoff Schema mock đã nhận workspace thứ tư. Readonly Protocol V3 mock đã khai báo `min_disk_free_mb` và truyền workspace. Đây là cập nhật fixture theo hợp đồng Runtime Quota mới, không bỏ quota.
- Focused Handoff Schema, Readonly Protocol V3 và Runtime Quota đạt **17 PASS, 0 FAIL**.
- Context Recovery không thể hoàn tất trong sandbox phiên này. Bind AF_UNIX bị `PermissionError: [Errno 1] Operation not permitted`, dẫn đến `workspace_integrity` hoặc `evidence_timeout` trong các test cần Unix gateway. Đánh dấu **BLOCKED**, không coi là PASS và không lặp full regression.
- `compileall` đạt PASS. `git diff --check` đạt PASS. Full regression staging từ log người dùng vẫn là **4 FAIL, 3 ERROR** trước patch. Chưa có bằng chứng full regression sau patch vì blocker AF_UNIX.

## 2026-12-27 — Milestone 0.5 host regression

- Full regression on non-root VPS host: 1765 tests PASS.
- FAIL: 0. ERROR: 0. Duration: 90.351 seconds.
- Previous Codex sandbox blockers did not reproduce.
- LIVE acceptance and production remain NOT_RUN.
