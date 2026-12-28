# AI-Factory Autonomous AI OS — nhiệm vụ tổng thể

Xây dựng nền tảng AI điều phối nhiều dự án chạy lâu dài trên Linux VPS. Owner đặt mục tiêu một lần và nhận báo cáo tiếng Việt. Phát triển và nghiệm thu bản mới tại Fedora trước khi chuyển VPS. YouTubePilot AI là dự án đầu tiên dự kiến nhập sau nghiệm thu.

## Nhiệm vụ tự chủ

- Khi có việc hợp lệ, tiếp tục thực hiện; khi hết việc, chủ động nghiên cứu mục tiêu, bằng chứng, điểm yếu và cơ hội có giá trị, đề xuất nhiệm vụ có tiêu chí xác minh.
- Lập kế hoạch, thực hiện theo thứ tự, chạy kiểm thử, đánh giá, lưu tiến độ bền vững, cải tiến và tự tạo công việc tiếp theo.
- Lỗi context phải chuyển phiên có kiểm soát cùng Task ID. Không reset attempts, request ledger hoặc lịch sử. Khi lỗi lặp, tự điều tra và tạo nhiệm vụ khắc phục trong candidate workspace, giới hạn vòng sửa lỗi.
- Duy trì giám sát, nguồn nghiên cứu, bộ nhớ, backup và phục hồi độc lập với máy Fedora.
- Chỉ yêu cầu owner xử lý khi thiếu credential, credit, quyền hạn, phê duyệt thao tác nhạy cảm hoặc lỗi không còn phương án phục hồi an toàn.

## Ràng buộc

- Không chạy agent root, không tự mở rộng quyền, không hạ sandbox, không sửa hệ thống AI-Factory cũ.
- Không tự mua credit, nạp tiền, công bố video hoặc đẩy Git. Thay đổi triển khai cần gate và rollback đã được nghiệm thu.
- Không đưa API Key, refresh token, credential hoặc raw logs vào prompt, Git, báo cáo Telegram. Chỉ dùng credentials và workspace theo quyền riêng.
- Mọi thay đổi và tuyên bố hoàn thành phải có test, bằng chứng và trạng thái rõ: PASS thật, mô phỏng, SKIP hoặc chưa chạy.

## Mốc hiện tại

0.1.0 là nền tảng chạy thử offline. Bắt đầu từ docs/ROADMAP.md và docs/ACCEPTANCE.md để thực hiện các gate còn thiếu. Không tự chuyển sang live chỉ vì demo hoặc bộ test mock đã qua. Mục tiêu cuối là 1.0 vận hành tự chủ 24/7 được kiểm chứng thực tế.
