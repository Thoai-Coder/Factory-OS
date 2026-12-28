# Bảo mật và quyền hạn

- Phát triển và vận hành bản mới trong đường dẫn, state và service account riêng. Không đọc hoặc thay đổi credential, task và service hiện tại của AI-Factory cũ.
- Mock không gọi provider thật. Chế độ mock và live không chia sẻ state. Không tự mua credit, nạp tiền, gọi API thử nghiệm live hoặc gửi Telegram nếu chưa cấu hình và cho phép.
- Live controller phải chạy bằng user không root. Secret file là regular file quyền 0600 thuộc user chạy. API Key chỉ đọc ở controller, không bind vào worker và không truyền vào model tool environment.
- Linux worker bắt buộc Bubblewrap unshare namespace, filesystem tối thiểu /usr và thư viện, một candidate project được mount, một socket Unix riêng của task. Không có home thật, không có host root.
- Không fallback sang host execution, sudo hoặc nới sandbox nếu preflight/inner CLI sandbox gặp lỗi. Service mẫu cần kiểm tra trên hệ điều hành mục tiêu với SELinux/AppArmor thực tế.
- Proxy chỉ cho /v1/responses và metadata model cố định, chặn provider khác, remote state, hosted tool/media, request vượt envelope, request đồng thời. Kết nối TLS trực tiếp tới api.orimise.com, không theo redirect. API quota và giới hạn request giữ xuyên phiên.
- Nghiên cứu chỉ tải URL public HTTPS đã đăng ký bởi chủ dự án, xác minh IP công khai và pin IP trong kết nối TLS, không follow redirect, giới hạn response. Nội dung website và báo cáo worker là dữ liệu chưa tin cậy. Không gán cho chúng quyền thay đổi quy tắc hệ thống.
- Tìm kiếm web công khai tùy chọn dùng duy nhất Wikipedia API, mặc định tắt. Khi bật, project goal được gửi tới Wikipedia. Chỉ bật với mục tiêu được phép công khai. Kết quả chỉ là tiêu đề URL không tin cậy, không được tự đăng ký thành nguồn hoặc tải trang từ URL do kết quả cung cấp.
- Workspace loại trừ symlink, hardlink, file đặc biệt, tên credential thường gặp và file quá lớn. Đây là bộ lọc cơ bản, owner phải xuất bản sao nguồn đã loại bỏ tất cả secret. Không thể phát hiện mọi secret nằm trong file tên thông thường.
- Checkpoint và backup thuộc state riêng, quyền 0700. Không lưu credential ứng dụng trong DB hoặc checkpoint. Không tự triển khai lên /opt, không sửa service đang chạy, không đẩy Git hoặc xuất bản video. Owner duyệt bản phát hành.
- Telegram chỉ nhận update có sender ID và private chat ID khớp chính xác owner. Lệnh giới hạn, không shell và không nhận credential. Offset và hiệu lực lệnh cùng transaction. Outbox chỉ gửi metadata.
- Gate cố định không đảm bảo AI không thể đánh lừa chính các test do nó viết. Các test đã chấp nhận được khóa hash; production cần acceptance độc lập của owner, kiểm tra diff, policy, software supply chain và rollback.
- Giới hạn dung lượng file/snapshot được kiểm ở checkpoint. Production cần quota filesystem thời gian thực, CPU/RAM/pid limit và kiểm thử resource exhaustion. Không coi mẫu systemd là bằng chứng sandbox đã nghiệm thu.
- Runtime quota hiện fail-closed khi không đọc được `/proc` hoặc disk. Worker bị dừng khi chạm wall time, CPU, RSS, số tiến trình hoặc ngưỡng disk free. Đây là guard trong process, không phải cgroup và chưa phải bằng chứng live resource isolation.
- Release journal chỉ ghi registry trong state riêng. Worktree detached, approval, verifier và rollback đều có trạng thái bền vững. Không có lệnh push, start service hoặc deploy production trong module này.
