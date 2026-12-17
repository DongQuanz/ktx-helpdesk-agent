# KTX Helpdesk Agent

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/downloads/)
[![LangGraph 1.x](https://img.shields.io/badge/LangGraph-1.x-1C3C3C?logo=langgraph&logoColor=white)](https://github.com/langchain-ai/langgraph)

Agent hỗ trợ sinh viên nội trú tra cứu đơn đăng ký, hỏi quy định và yêu cầu hoàn phí. Mọi khoản hoàn phí đều phải được nhân viên duyệt trước khi ghi nhận.

![Kiến trúc hệ thống](docs/kien-truc.svg)

*Hình 1. Kiến trúc hệ thống. Màu của mỗi khối cho biết bước đó do model, code hay nhân viên quyết định.*

[Tổng quan](#tổng-quan) | [Bắt đầu nhanh](#bắt-đầu-nhanh) | [Kiến trúc](#kiến-trúc) | [Quy tắc hoàn phí](#quy-tắc-hoàn-phí) | [Phân quyền](#phân-quyền-và-nhật-ký) | [Đánh giá](#đánh-giá) | [Phát triển](#phát-triển)

## Tổng quan

Dự án mô phỏng văn phòng hỗ trợ của Đồi Mây, một ký túc xá hư cấu. Agent kết hợp đơn đăng ký của từng sinh viên với quy định chung để trả lời đúng trường hợp của người hỏi. Toàn bộ sinh viên, đơn đăng ký, mức phí và quy định là dữ liệu giả lập.

| Chức năng | Module | Trạng thái |
|---|---|---|
| Phân loại yêu cầu, trích mã đơn và số điện thoại | `intent.py` | Hoàn thành |
| Tra cứu đơn đăng ký, chỗ trống và mức phí | `loop.py`, `tools/orders.py` | Hoàn thành |
| Ghi nhớ sinh viên giữa các phiên | `memory.py` | Hoàn thành |
| Tạo ticket cho nhân viên | `tools/tickets.py` | Hoàn thành |
| Trả lời quy định có trích dẫn | `rag/` | Đang phát triển |
| Hoàn phí có người duyệt | `returns/`, `tools/refunds.py` | Đang phát triển |
| Chặn prompt injection | `guard.py` | Đang phát triển |
| Kiểm tra câu trả lời trước khi gửi | `reviewer.py` | Đang phát triển |
| Gọi tool qua MCP | `mcp_server.py`, `mcp_client.py` | Hoàn thành |

## Bắt đầu nhanh

Yêu cầu: Python 3.10 trở lên và một API tương thích OpenAI, hỗ trợ tool calling và JSON schema.

```bash
git clone https://github.com/DongQuanz/ktx-helpdesk-agent.git
cd ktx-helpdesk-agent
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
```

Điền cấu hình vào `.env`:

| Biến | Bắt buộc | Mô tả |
|---|---|---|
| `LLM_BASE_URL` | Có | Địa chỉ API |
| `FITAI_API_KEY` | Có | API key |
| `LLM_MODEL` | Không | Tên model, mặc định là `Qwen-27B` |
| `HELPDESK_MCP` | Không | Đặt `0` để gọi tool trực tiếp, không qua MCP Server |

Khởi động agent:

```bash
python -m helpdesk.cli chat
```

```text
Bạn: Đơn KT1024 của em sao rồi ạ?
Agent: Bạn cho mình xin số điện thoại đã dùng khi đăng ký để mình xác minh và tra đơn KT1024 nhé.
  [done]
Bạn: 0900000001
Agent: Đơn KT1024 của bạn là phòng 6 người (Nữ), phí 3.000.000đ đã thanh toán, trạng thái
"đã đăng ký, chờ bàn giao" với ngày bắt đầu 20/12/2026. Hiện chưa có lịch sử hoàn phí nào.
  [done]
```

Dữ liệu mẫu dùng để thử:

| Mã đơn | Số điện thoại | Tình huống |
|---|---|---|
| KT1024 | 0900000001 | Đã đăng ký phòng, chờ nhận |
| KT1026 | 0900000002 | Đã ở 11 ngày, đủ điều kiện hoàn 70% |
| KT1042 | 0900000006 | Thẻ từ quá hẹn chưa được cấp |

### Các lệnh

| Lệnh | Mô tả |
|---|---|
| `python -m helpdesk.cli chat` | Trò chuyện nhiều lượt |
| `python -m helpdesk.cli ask "<câu hỏi>"` | Hỏi một câu |
| `python -m helpdesk.cli pending` | Liệt kê yêu cầu chờ duyệt |
| `python -m helpdesk.cli approve <thread_id> --staff <tên>` | Duyệt, có thể giảm số tiền bằng `--amount` |
| `python -m helpdesk.cli reject <thread_id> --staff <tên>` | Từ chối, có thể ghi lý do bằng `--note` |

Ba lệnh dành cho nhân viên sẽ có tác dụng khi module `returns/` hoàn thành.

## Kiến trúc

Mỗi tin nhắn đi qua bốn giai đoạn như trong Hình 1. Model đảm nhận việc đọc hiểu và soạn câu trả lời. Quyền truy cập đơn, điều kiện hoàn phí, số tiền và điều kiện dừng đều do code quyết định. Yêu cầu không xử lý được sẽ chuyển thành ticket cho nhân viên.

Mức tự chủ của từng nhánh, theo thang từ 0 (một lời gọi model) đến 4 (nhiều agent):

| Nhánh | Mức | Lý do |
|---|:---:|---|
| Tra cứu, khiếu nại | 3 | Số bước phụ thuộc vào kết quả của từng tool |
| Hoàn phí, đổi đồ dùng | 2 | Liên quan đến tiền, các nhánh phải được định trước |
| Hỏi quy định | 1 | Trình tự cố định: tìm kiếm, trả lời, kiểm tra trích dẫn |
| Khẩn cấp | 0 | Model chỉ phân loại, câu trả lời được soạn sẵn |

Vòng lặp tra cứu dừng sau tối đa 6 lượt gọi model, 8 lượt gọi tool, hoặc khi một lời gọi bị lặp lại lần thứ ba.

## Quy tắc hoàn phí

| Trường hợp | Mức hoàn |
|---|---|
| Rút phòng hoặc hủy dịch vụ trước ngày bắt đầu | 100% |
| Rút phòng trong 14 ngày đầu | 70% |
| Hủy vé xe, tủ đồ, giặt sấy trong 7 ngày đầu | 50% |
| Trả đồ dùng trong 7 ngày, hoặc 30 ngày nếu đồ bị lỗi | 100% |
| Đóng trùng phí | Toàn bộ phần đóng thừa |
| Lý do sức khỏe, gia đình, hoặc đổi phòng | Nhân viên xem xét |

Thẻ từ đã cấp chỉ được hoàn khi bị lỗi. Quy tắc được cài đặt trong [`helpdesk/rules.py`](helpdesk/rules.py) và lấy tham số từ [`data/dorm.json`](data/dorm.json).

## Phân quyền và nhật ký

| Tool | Mức tác động | Điều kiện thực thi |
|---|:---:|---|
| `dorm_get_order` | 1 | Số điện thoại khớp với chủ đơn |
| `dorm_check_availability` | 1 | Không có |
| `dorm_create_ticket` | 2 | Có số điện thoại, không trùng ticket trong cùng phiên |
| `dorm_create_refund` | 3 | Có quyết định duyệt của nhân viên |

Mức 0 và 1 chỉ đọc dữ liệu, mức 2 ghi và có thể hoàn tác, mức 3 ghi và không thể hoàn tác. Tool mức 3 không được cung cấp cho model; `dorm_create_refund` đang được phát triển.

### MCP Server

Agent gọi ba tool đầu tiên qua một MCP Server chạy ở tiến trình riêng, giao tiếp bằng stdio. Server tự khởi động khi cần và tự tắt sau 30 giây không dùng. Ứng dụng gửi kèm số điện thoại đã xác nhận, nên trường này không xuất hiện trong schema mà model nhìn thấy. Server không nhận API key và không cung cấp tool hoàn phí.

Các MCP client khác có thể kết nối bằng lệnh sau, chạy từ thư mục gốc của repo:

```bash
python -m helpdesk.mcp_server
```

### Nhật ký

Mỗi lời gọi tool được ghi vào `var/audit.jsonl` gồm tham số, kết quả, thời gian, người duyệt và đường gọi (`mcp` hoặc `direct`). MCP Server ghi thêm nhật ký riêng vào `var/mcp-server.jsonl`. Số điện thoại và API key được che trước khi ghi.

## Đánh giá

Bộ đánh giá đang được xây dựng, gồm 12 tình huống về tra cứu, quy định, hoàn phí và prompt injection. Mỗi tình huống chạy ba lần và được chấm bằng code. Kết quả sẽ được lưu trong [`runs/`](runs/) và tổng hợp tại đây.

## Phát triển

```bash
python -m pytest -q
```

Bộ kiểm thử dùng model giả lập nên không cần mạng và API key. GitHub Actions chạy kiểm thử trên Python 3.10 và 3.12 cho mỗi lần push và pull request.

```text
helpdesk/    Mã nguồn của agent
data/        Đơn đăng ký, dịch vụ và tham số quy định
evals/       Bộ đánh giá
runs/        Kết quả đánh giá
tests/       Kiểm thử đơn vị và kiểm thử nghiệm thu
docs/        Hình minh họa
var/         Dữ liệu phát sinh khi chạy, không đưa vào Git
```

Phân công và quy ước làm việc nằm trong [TASK.md](TASK.md).

| Thành viên | Phụ trách |
|---|---|
| [@DongQuanz](https://github.com/DongQuanz) | Nền tảng, MCP, tích hợp |
| [@ngockhanh0742L](https://github.com/ngockhanh0742L) | Trả lời quy định có trích dẫn |
| [@24120012NhatNguyen](https://github.com/24120012NhatNguyen) | Hoàn phí có người duyệt, kiểm tra câu trả lời |
| [@HoaiPhuoc-03](https://github.com/HoaiPhuoc-03) | Chặn prompt injection, bộ đánh giá |

## Hạn chế

- Việc xác minh chỉ dựa trên số điện thoại, chưa có OTP. Người biết cả mã đơn và số điện thoại vẫn xem được đơn.
- Agent chỉ ghi nhớ một số thông tin cố định như đơn gần nhất và loại phòng đã hỏi. Mỗi phiên giữ 12 tin nhắn gần nhất.
- Tin nhắn khẩn cấp do model nhận diện nên có thể bị bỏ sót.
- Ngày hiện tại được cố định là 16/12/2026 để kết quả có thể lặp lại.
