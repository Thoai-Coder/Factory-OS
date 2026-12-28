# AI-Factory — Autonomous AI OS

**Phiên bản 0.1.0 (nền tảng MVP dành cho phát triển độc lập).**

Một dự án mới dành cho Fedora và Linux VPS. Mục tiêu là quản lý nhiều dự án AI, chủ động lập lịch nghiên cứu và phát triển, tự thực hiện nhiệm vụ, lưu tiến độ qua nhiều phiên, tự tạo công việc phục hồi khi có lỗi và thông báo chủ dự án qua Telegram.

Không sử dụng hoặc thay thế hệ thống AI-Factory cũ. Mọi cấu hình mặc định đều dùng mock provider; không gọi API, không cần API Key và không kết nối Telegram.

## 1. Chạy thử trên Fedora

Yêu cầu Python 3.11+ (khuyến nghị Python 3.12) và Bash. Không cần cài thư viện Python bên ngoài cho demo.

Sau khi giải nén, mở Terminal trong thư mục `ai-factory-os`:

```bash
python3 --version
bash demo.sh
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

Demo tạo một thư mục riêng trong /tmp, đăng ký dự án mẫu, không nộp task thủ công. Controller phát hiện hàng đợi trống, mock planner tạo task, Executor tạo chương trình Python mẫu và unit test. Sau hai chu kỳ, trạng thái là `succeeded` cùng lý do `mock_fixture_unittest_passed=1`. Mã fixture và checkpoint vẫn nằm trong thư mục demo được in trên Terminal. Đây là minh họa offline, không phải một sản phẩm do Orimise thật tạo.

Nếu muốn dùng lệnh cài đặt dạng package (cần setuptools trong môi trường Python):

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/ai-factory --help
```

Có thể tiếp tục dùng `./af` mà không cần cài package.

## 2. Chạy nền chế độ mô phỏng

Tạo state riêng, tuyệt đối không dùng /var/lib/ai-factory cũ.

```bash
./af --state "$HOME/.local/state/ai-factory-os-demo" project demo --goal "Cải thiện ứng dụng Python mẫu và kiểm thử"
./af --state "$HOME/.local/state/ai-factory-os-demo" run
```

Trong Terminal khác:

```bash
./af --state "$HOME/.local/state/ai-factory-os-demo" status
./af --state "$HOME/.local/state/ai-factory-os-demo" logs
./af --state "$HOME/.local/state/ai-factory-os-demo" pause
./af --state "$HOME/.local/state/ai-factory-os-demo" resume
```

Không dùng mock trên state live. Hệ thống khóa chế độ theo state. Ctrl+C/SIGTERM yêu cầu dừng controller có kiểm soát; một task đã pause cần được resume bằng chính Task ID. Chạy dưới systemd là bước nghiệm thu riêng ở Linux.

## 3. Các chức năng hiện có

| Thành phần | Nội dung |
|---|---|
| Autonomous Controller | Tự tạo nhiệm vụ sau khi hàng đợi trống và đến lịch nghiên cứu, không cần prompt hằng ngày |
| Mission & project registry | Mục tiêu, đăng ký nhiều dự án, import bản sao mã nguồn do chủ dự án chọn |
| Task queue | SQLite WAL, một task chạy toàn hệ thống, transaction, lease bằng OS lock, chống tạo trùng theo fingerprint |
| Session rotation | Tách phiên khỏi lượt thử, lưu checkpoint theo hash, giới hạn số phiên và số lần không tiến triển |
| Recovery | Phân loại lỗi, backoff, tự tạo repair task có liên kết cha; nếu qua gate thì tiếp tục task ban đầu |
| Long-term memory | Kết quả, ghi chú AI được đánh dấu chưa tin cậy, nguồn nghiên cứu và lịch sử phiên trong DB |
| API Gateway | Adapter Orimise Responses, request envelope, giới hạn request, ledger và proxy qua socket riêng |
| Research | Tự lấy tối đa bốn URL HTTPS công khai đã được chủ dự án đăng ký khi đến chu kỳ; lưu URL, hash và trích đoạn |
| Execution | Mock fixture; adapter Codex CLI native và Bubblewrap, kiểm thử Python bên ngoài phiên AI |
| Telegram | Outbox bền vững, xác thực chat riêng, xử lý update trùng, status/logs/pause/resume/cancel/stopall |
| Operations | Heartbeat, low-disk gate, backup SQLite + workspace + checkpoint, kiểm tra SHA-256, restore-copy |
| Deployment | Mẫu systemd mới riêng biệt, không sửa hai service cũ |

## 4. Kiến trúc

```mermaid
flowchart TD
    A["Mục tiêu chủ dự án"] --> B["Autonomous Controller"]
    C["Telegram / CLI"] --> B
    B --> D{"Có task khả dụng?"}
    D -->|Có| E["Executor và phiên Codex"]
    D -->|Không, đến lịch| F["Nghiên cứu và lập kế hoạch"]
    F --> G["Đề xuất được kiểm tra"]
    G --> B
    E --> H["Checkpoint và kiểm thử"]
    H --> I{"Kết quả"}
    I -->|Đạt| J["Lưu bộ nhớ"]
    I -->|Context tăng| E
    I -->|Lỗi lặp| K["Task khắc phục"]
    K --> H
    J --> B
```

Xem `docs/ARCHITECTURE.md` và `docs/SECURITY.md` để biết các giới hạn và quyết định kỹ thuật.

## 5. Chuẩn bị chế độ Orimise thật

**Chưa nghiệm thu live. Không chuyển Production sang bản này ngay.**

Mã adapter đã có, nhưng môi trường tạo bản phát hành này không cho tạo socket Unix và không cho Bubblewrap khởi tạo mạng riêng. Bởi vậy chưa thể xác nhận Codex thật chạy trong sandbox end-to-end. Xem `docs/ACCEPTANCE.md`.

Sau khi nghiệm thu Fedora/VPS staging, dùng một tài khoản Linux riêng không root, một state mới, một bot Telegram riêng và một cấu hình lưu ở vị trí riêng. Bản mẫu ở `examples/live.example.toml`. File secret phải được cấp trực tiếp trên máy vận hành, thuộc tài khoản dịch vụ và quyền 0600. Không dán key vào config, chat, Git hoặc biến lệnh shell.

Chỉ đọc tài liệu chuẩn bị trong `deploy/README.md` trước khi chạy live. Native Codex ELF được yêu cầu để mount đúng binary vào sandbox. Không dùng đường dẫn JS wrapper, không tự hạ bảo vệ SELinux/AppArmor nếu preflight thất bại.

## 6. Điều khiển và sao lưu

Các lệnh đều sử dụng cùng `--state` và, với chế độ live, cùng `--config` trước subcommand.

| Lệnh | Chức năng |
|---|---|
| `project NAME --goal "..." --source PATH` | Đăng ký và import bản sao thư mục mã chọn bởi owner; controller phải dừng |
| `source PROJECT_ID https://...` | Thêm URL công khai cho nghiên cứu |
| `submit PROJECT_ID --title "..." --objective "..."` | Giao một task thủ công nếu cần |
| `status [ID]` | Trạng thái và lịch sử phiên |
| `logs [ID] --limit 30` | Sự kiện metadata giới hạn |
| `pause [ID]` / `resume [ID]` | Điều khiển queue hoặc task |
| `cancel ID` / `stopall` | Hủy task / dừng khẩn cấp toàn queue |
| `retry ID` | Chủ dự án cấp một lượt riêng, không reset lịch sử |
| `clear-api-gate` | Sau khi owner đã xử lý API Key hoặc quota |
| `backup DESTINATION` | Sao lưu toàn bộ state riêng, khi controller dừng |
| `verify-backup DESTINATION` | Kiểm tra manifest và SQLite |
| `restore-copy SNAPSHOT NEW_STATE` | Tạo state mới từ backup, không thay thế state cũ |

Ví dụ backup:

```bash
./af --state "$HOME/.local/state/ai-factory-os-demo" backup "$HOME/afos-demo-backup"
./af --state "$HOME/.local/state/ai-factory-os-demo" verify-backup "$HOME/afos-demo-backup"
```

Các snapshot bền vững bằng SHA-256 nằm ở `STATE/checkpoints`. Candidate code nằm ở `STATE/projects/<ID>`. Không tự push hoặc tự triển khai code do AI tạo. Module `ai_factory.git_release` tạo Git worktree cục bộ, lưu bằng chứng và yêu cầu owner phê duyệt trước khi ghi nhận release. Activation chỉ cập nhật registry trong state riêng, không start service hay deploy. Rollback yêu cầu phê duyệt riêng.

## 7. Roadmap tiếp theo

- Web search công khai tùy chọn có thể bật bằng `controller.web_search_enabled = true` trong config live. Cờ mặc định tắt. Khi bật, nội dung project goal được gửi tới Wikipedia API nên chỉ dùng với mục tiêu được phép công khai. Search chỉ cung cấp tiêu đề kết quả chưa tin cậy, không tự tải trang hoặc thêm URL vào danh sách nguồn.
- Nghiệm thu Unix gateway và Codex/Bubblewrap thật trên Fedora có namespaces hợp lệ.
- Nghiệm thu Orimise thật với số request nhỏ đã được owner cho phép. Xác nhận context, usage, SSE và cách phân loại lỗi.
- Nghiệm thu Telegram thật trong lúc task đang chạy, owner và người gửi trái phép.
- Bổ sung tìm kiếm web chủ động qua provider hoặc search adapter được cấp quyền. Hiện nghiên cứu chỉ đọc các URL do owner đăng ký.
- Nâng cấp kế hoạch nhiều bước với DAG/dependency và phê duyệt theo artifact; hiện một task độc lập mỗi lần, repair có liên kết cha.
- Git worktree, release journal, approval và rollback cục bộ đã có kiểm thử offline. Runtime quota kiểm tra thời gian, CPU, RAM, số tiến trình và dung lượng trống trước khi worker tiếp tục. Chưa có production deployment và chưa nghiệm thu quota bằng cgroup trên VPS.
- Nghiệm thu sự cố và vận hành VPS ít nhất 24 giờ, recovery sau restart/reboot được phép.
- Chỉ sau nghiệm thu mới cân nhắc import YouTubePilot AI và chuyển hệ thống Production.

## Tài liệu tham khảo

- [Codex CLI non-interactive mode](https://developers.openai.com/codex/noninteractive/)
- [Orimise API public documentation](https://github.com/orimise/api-docs)
- [OpenAI Responses API](https://developers.openai.com/api/docs/api-reference/responses/create)

Không có cam kết tương thích nhà cung cấp cho đến khi kiểm tra thật.
