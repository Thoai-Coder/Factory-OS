# Kiến trúc kỹ thuật 0.1.0

## Quyết định thiết kế

Python thuần và SQLite WAL để chạy nhẹ trên một VPS. Controller là tiến trình dài hạn duy nhất, chứa module lập lịch, lập kế hoạch, điều phối, recovery và observer Telegram. Mỗi lần thực thi dùng tối đa một tiến trình Codex được sandbox; không có mô hình tự sinh dịch vụ mới. Một luồng observer riêng giữ heartbeat và nhận lệnh trong thời gian executor bận. Một khóa flock cấp tiến trình và index SQLite cấm hai task running.

Owner đăng ký một mục tiêu dự án một lần. Controller gọi planner khi queue trống và chu kỳ nghiên cứu tới hạn, có thể nhận quyết định none. Nếu phát hiện nhiệm vụ hợp lệ, fingerprint và transaction ngăn trùng chính xác. Ngưỡng khoảng thời gian và quota request ngăn gọi API liên tục. Mock planner là fixture xác định; Orimise planner sử dụng JSON output và có kiểm tra kiểu/độ dài.

## Luồng context

Một task có ID bất biến, attempts và allowance. Mỗi lần claim tăng attempts một lần. Trong cùng claim, nhiều session UUID khác nhau có thể chạy tuần tự. Mỗi phiên Codex là phiên mới --ephemeral, dùng yêu cầu gốc, checkpoint cuối và handoff ngắn từ NEXT_TASK.md. Không dùng lịch sử raw. Khi provider báo context dài hoặc proxy chặn payload, giảm dữ liệu phụ ở phiên kế tiếp. Nếu tiến trình dừng bất thường, startup recovery đóng session mở và requeue cùng task nếu còn lượt. Không hoàn lượt cũ.

Context guard dùng byte envelope bảo thủ cộng framing 4096 và output allowance 8192 so với mốc quan sát 200000 của gpt-6.1-sol. Không gọi chung byte là token. API usage thực nếu có được lưu riêng. Không tính cached token thành context trống. Native compaction được yêu cầu với mốc 20000 token, khả năng tương thích cần nghiệm thu trên Codex thực.

Khi chuyển phiên, content-addressed checkpoint sao chép file an toàn, hash, fsync file và thư mục trước khi ghi DB. Workspace giữ candidate dở dang sau crash để điều tra. Checkpoint cũ không bị ghi đè. Trần phiên, thời gian, số request và no-progress là hữu hạn.

## Recovery

Lỗi tạm thời có backoff. Auth/quota mở API gate chờ người vận hành sửa nguyên nhân. Context và verification failure có đường rotate nội bộ. Sau khi đạt no-progress hoặc trần phiên, task chuyển blocked. Nếu lý do thuộc nhóm có thể sửa, Controller không cần gọi riêng planner để tạo repair task. Repair task chạy cùng project candidate và được liên kết với parent. Nếu gate đạt, cho parent chạy lại với cùng ID và lịch sử, allowance chỉ tăng khi thật sự hết. Nếu repair không thành công, parent blocked với lý do repair_unsuccessful, không sinh repair lồng nhau. Cấu hình max_repairs giới hạn số lần sửa cha.

Nếu lỗi nằm ở chính runtime, candidate không được sửa trực tiếp binary/config đang chạy. Phải dùng project staging riêng, kiểm thử và phê duyệt triển khai. `git_release` tạo detached worktree cục bộ và journal release bền vững. Trạng thái `prepared` chỉ ghi nhận artifact, `approved` cần operator, còn `active` chỉ cập nhật registry state riêng. Rollback quay về release trước trong journal và cũng cần operator. Module không tự start service, push Git hoặc deploy production.

## Dữ liệu và trạng thái

Database chứa projects, tasks, sessions, checkpoints, memories, research_notes, sources, protected_tests, api_requests, events, settings, outbox. Tất cả chuyển trạng thái quan trọng dùng transaction. Lượt API được ghi trước khi gửi, usage update sau phản hồi. Unknown/ambiguous request không bị tự hoàn.

Candidate tách theo project ID. File được bảo toàn theo hash; dữ liệu nguồn chỉ được import theo thao tác CLI. Test Python đã chấp nhận ghi baseline hash và không cho xóa/sửa trong phiên tiếp theo. Các nội dung test do model viết chưa bảo đảm chất lượng đầy đủ. Verifier độc lập chạy Python unittest trong bwrap với candidate mount read-only. Gate không chấp nhận zero tests. Research gate chỉ kiểm tra tồn tại report, chưa xác minh sự thật độc lập.

## Các giới hạn

- Một task độc lập tại một thời điểm, chưa có DAG tổng quát và dependency xuyên project.
- Chưa có vector DB, scoring ngữ nghĩa hoặc phát hiện nhiệm vụ tương tự về nghĩa. Retrieval là các memory gần nhất, file list và handoff giới hạn.
- Nghiên cứu URL HTTPS được owner chọn, chưa có search API tự tìm website mới.
- Snapshot content-addressed vẫn là checkpoint runtime. Git worktree detached và release journal đã tích hợp cho candidate cục bộ, chưa có branch/push/cherry-pick hoặc production deployment.
- Worker có guard runtime cho wall time, CPU, RSS, số tiến trình và disk free. Đây là kiểm tra trong process, chưa thay thế cgroup hoặc nghiệm thu resource exhaustion trên VPS.
- Tổ chức backup local gồm hai bản tự động gần nhất nếu bật. Backup ngoài VPS cần cấu hình và nghiệm thu riêng.
- Telegram outbox at-least-once có thể gửi trùng nếu timeout sau khi Telegram đã nhận. Các điều khiển nhận vào có offset và xử lý transaction idempotent.
- Chưa có live acceptance, fail-closed nếu Linux isolation không khả dụng.
