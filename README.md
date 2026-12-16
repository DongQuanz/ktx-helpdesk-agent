# Helpdesk Agent · Ký túc xá Đồi Mây

Agent hỗ trợ sinh viên của **Ký túc xá Đồi Mây**, một ký túc xá hư cấu. Quy định thì ai cũng đọc được, cái khó là biết nó áp dụng cho mình thế nào. Agent ghép đơn của chính sinh viên với quy định để trả lời *"trường hợp của em thì sao?"*, có trích dẫn, và chỉ hoàn phí khi nhân viên đã duyệt.

Mọi sinh viên, đơn đăng ký, mức phí, quy định và số điện thoại trong repo đều là dữ liệu giả, không liên quan tới ký túc xá có thật nào.

> Đang phát triển. Phân công và tiến độ nằm trong [TASK.md](TASK.md).

## Kiến trúc

```mermaid
flowchart TD
    A[Tin nhắn sinh viên] --> G{Guard: có injection?}
    G -->|Có| X[Từ chối]
    G -->|Không| B[Phân loại ra JSON, sai schema thì sửa tối đa 2 lần]
    B --> M[Nạp điều đã nhớ về sinh viên]
    M --> R{Ý định}
    R -->|Khẩn cấp| U[Câu viết sẵn, báo người thật]
    R -->|Tra đơn, chỗ trống, khiếu nại| L[Vòng lặp agent và tool]
    R -->|Hỏi quy định| K[RAG: quy định và đơn của sinh viên]
    R -->|Yêu cầu hoàn phí, đổi| P[Skill hoàn phí và luật bằng code]
    P --> I[[interrupt: chờ nhân viên duyệt]]
    I -->|Duyệt| W[Ghi hoàn phí]
    I -->|Từ chối| N[Không ghi]
    L --> V{Tự kiểm câu trả lời}
    K --> V
    V -->|Đạt| S[Gửi sinh viên]
    V -->|Không đạt| H[Tạo ticket, chuyển nhân viên]
```

Model đọc hiểu tin nhắn và viết câu trả lời. Code quyết định quyền xem đơn, điều kiện, số tiền và khi nào dừng. Mọi lời gọi tool được ghi vào audit log JSONL, có che số điện thoại và API key.

| Loại yêu cầu | Bậc | Vì sao |
|---|---|---|
| Tra đơn, chỗ trống, khiếu nại | 3, một agent | Số bước phụ thuộc kết quả tool, có ngân sách bước |
| Hỏi quy định | 1, workflow cố định | Luôn là tìm, trả lời, kiểm trích dẫn |
| Hoàn phí, đổi | 2, workflow rẽ nhánh | Có hậu quả về tiền, code phải quyết định đường đi |
| Khẩn cấp | Không dùng model để trả lời | Chuyện an toàn cần người thật |

## Luật hoàn phí

Viết một lần trong [`helpdesk/rules.py`](helpdesk/rules.py), số lấy từ [`data/dorm.json`](data/dorm.json).

| Trường hợp | Kết quả |
|---|---|
| Rút phòng, hủy dịch vụ trước ngày bắt đầu | Hoàn 100% |
| Rút phòng trong 14 ngày đầu | Hoàn 70% |
| Hủy vé xe, tủ đồ, giặt sấy trong 7 ngày đầu | Hoàn 50% |
| Trả hoặc đổi đồ dùng | Trong 7 ngày; hàng lỗi trong 30 ngày |
| Đóng trùng phí | Hoàn đủ phần thừa, nếu dữ liệu có ghi nhận |
| Lý do sức khỏe, gia đình, đổi phòng | Nhân viên xem xét |

## Phân quyền tool

| Tool | Mức | Model gọi được? | Chặn ở tầng thực thi |
|---|---|---|---|
| `dorm_get_order` | 1, đọc | Có | Số điện thoại phải là của chủ đơn |
| `dorm_check_availability` | 1, đọc | Có | Kiểm tham số |
| `dorm_create_ticket` | 2, ghi, sửa được | Có | Không tạo trùng trong một phiên |
| `dorm_create_refund` (đang làm) | 3, không hoàn tác | Không | Phải có quyết định duyệt của nhân viên |

Mọi tool trả `{"ok": true, ...}` hoặc `{"ok": false, "error", "hint"}`.

## Cài và chạy

Cần Python 3.10 trở lên và một endpoint tương thích OpenAI có tool calling và JSON schema.

```bash
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                 # điền LLM_BASE_URL và FITAI_API_KEY

python -m helpdesk.cli chat                          # trò chuyện như sinh viên
python -m helpdesk.cli pending                       # nhân viên xem yêu cầu chờ duyệt
python -m helpdesk.cli approve <thread_id> --staff lan
python -m pytest -q                                  # không cần mạng và API key
```

Thử nhanh: hỏi "Đơn KT1024 của em sao rồi?", rồi gửi số `0900000001`.
Trạng thái lúc chạy nằm trong `var/`; xóa thư mục này để bắt đầu lại.

## Kết quả eval

Chưa có. Kết quả sẽ được lấy trực tiếp từ `runs/`.

## Giới hạn đã biết

- Xác minh chủ đơn chỉ bằng số điện thoại, chưa có OTP. Ai biết cả mã đơn và số điện thoại đều xem được đơn.
- Agent nhớ một số loại thông tin cố định (đơn gần nhất, chủ đề, ticket, loại phòng đã hỏi), không nhớ mọi điều sinh viên kể.
- Hội thoại dài hơn 12 tin nhắn thì phần cũ bị cắt, chưa được tóm tắt.
- Nhận diện tình huống khẩn cấp dựa vào model phân loại nên có thể bỏ sót. Đây không phải kênh hỗ trợ khủng hoảng.
- Ngày "hôm nay" cố định theo dữ liệu mẫu để kết quả lặp lại được.
