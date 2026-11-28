# Đặc tả Nghiệp vụ & State Machine (Python + PostgreSQL)

Tài liệu này khóa chặt các quy tắc chuyển trạng thái và giao dịch (transaction) giữa code Python và PostgreSQL để đảm bảo 6 luồng nghiệp vụ hoạt động khớp nhau, không lủng logic.

---

## 1. Bảo mật & Dữ liệu nền (Luồng 1)
1. **Đăng ký khuôn mặt:**
   - Phải có bản ghi `biometric_consents` còn hiệu lực (`revoked_at IS NULL`) trước khi insert `face_vectors`.
   - `face_vectors.encrypted_vector` chỉ lưu vector đã mã hóa kèm `model_version`; không lưu ảnh gốc.
2. **Liên kết Zalo 2 lớp:**
   - NV đăng nhập web -> tạo `zalo_link_tokens` (TTL ngắn, VD 5 phút, lưu `SHA-256(token)`).
   - NV nhắn mã cho Bot -> Bot kiểm tra token hợp lệ -> đánh dấu `used_at = now()` và tạo `zalo_links(status='pending_hr')`. Bot **không** phản hồi lộ mã NV.
   - HR duyệt trên web -> `status = 'active'`.
3. **Nhân viên nghỉ việc:**
   - Trong 1 DB transaction:
     1. `employees.status = 'resigned'`, `resigned_at = CURRENT_DATE`.
     2. `DELETE FROM face_vectors WHERE employee_id = :id`.
     3. `UPDATE zalo_links SET status = 'revoked', revoked_at = now() WHERE employee_id = :id AND status = 'active'`.
     4. Ghi `audit_logs`.
   - **Không xóa** `employees`, `raw_scan_logs`, `leave_requests`, `shift_reconciliations` để giữ nguyên lịch sử công/lương.

---

## 2. Camera & Log chấm công (Luồng 2)
1. **Người lạ / nghi giả mạo:** Ghi vào `stranger_alerts` với `purge_at = now() + interval 'N days'`. Background job định kỳ xóa file ảnh và set `purged_at`. Tuyệt đối không ghi vào `raw_scan_logs`.
2. **Gộp lần quét trùng:** Trước khi coi là lượt quét mới, kiểm tra trong khoảng `[device_time - K minutes, device_time]` (VD `K = 3` phút) có log cùng `employee_id` chưa; nếu có thì ghi `raw_scan_logs` với `is_suppressed_dup = TRUE`, `dedup_group_id` trỏ về bản ghi gốc.
3. **Mất mạng gửi bù:** Camera gửi kèm `client_event_id`. API dùng `INSERT ... ON CONFLICT (device_id, client_event_id) DO NOTHING`, gắn `is_offline_sync = TRUE` nếu chênh lệch `server_time - device_time` vượt ngưỡng.
4. **Sửa công tay:** HR tạo bản ghi `manual_attendance_logs` kèm `reason` bắt buộc -> ghi `audit_logs` -> phát sự kiện đối chiếu lại khung ca đó.

---

## 3. Zalo Bot & LLM (Luồng 3)
1. **Chống trùng & lọc:** Check `zalo_inbound_messages(zalo_msg_id)` trước; chỉ xử lý nếu `is_bot_tagged = TRUE`.
2. **Phiên hội thoại (`bot_sessions`):**
   - Tối đa `retry_count = 3` (tính cả trường hợp thiếu trường bắt buộc và trường hợp người gửi báo thông tin bot nhắc lại bị sai).
   - Nếu LLM lỗi, hết phiên (`now() > expires_at`), hoặc `retry_count >= 3`: chuyển `status = 'fallback_web'` và trả link form web.
3. **Xác nhận công khai:** Khi bot nhắc lại trong group để người gửi xác nhận, **chỉ hiển thị** loại nghỉ, ngày/giờ, quỹ phép còn lại — **tuyệt đối không echo trường `reason`**.

---

## 4. Xác nhận, Giữ chỗ Quỹ phép & Vòng đời Đơn (Luồng 4 & 5)

### State Machine của `leave_requests.status`
```text
[Zalo/Web/Manager]
   │
   ├─(Người gửi != Người nghỉ)──► pending_employee_confirm
   │                                  ├─(Từ chối / Quá hạn)──► cancelled / expired
   │                                  └─(Đồng ý)──────────────┐
   │                                                          ▼
   └─(Cùng người)────────────────────────────────────► [Check trùng & Quỹ phép]
                                                              │
       ┌──(Vượt quỹ & chọn tách không lương)──────────────────┤
       ▼                                                      ▼ (Đủ quỹ hoặc không trừ phép)
pending_unpaid_confirm                                 [Lock balance: held += N]
   ├─(Không đồng ý)──► cancelled                              │
   └─(Đồng ý)──► Tạo 2 đơn liên kết (parent_group_id)         ▼
                 và Lock phần có phép ───────────────► pending_approval
                                                              │
                                  ┌───────────────────────────┼───────────────────────────┐
                                  ▼ (Duyệt)                   ▼ (Từ chối)                 ▼ (Hủy/Sửa)
                              approved                    rejected                    cancelled
                      (held -= N, used += N)          (hoàn held -= N)             (hoàn held -= N)
```

### Quy tắc khóa đồng thời (Concurrency) trong Python/SQLAlchemy
Khi chuyển đơn vào `pending_approval` (giữ chỗ quỹ phép):
1. Mở transaction `BEGIN`.
2. Nếu `leave_types.deducts_balance = TRUE`:
   - `SELECT * FROM leave_balances WHERE employee_id = :emp AND leave_type_id = :type AND year = :yr FOR UPDATE`.
   - Kiểm tra `total_days - held_days - used_days >= request_days`.
   - Nếu thiếu -> rollback hoặc rẽ nhánh đề xuất nghỉ không lương (`pending_unpaid_confirm`).
   - Nếu đủ -> `UPDATE leave_balances SET held_days = held_days + :request_days, version = version + 1`.
3. `INSERT INTO leave_requests ...` — nếu trùng khoảng thời gian với đơn khác, PostgreSQL `EXCLUDE constraint` (`excl_no_overlapping_active_leave`) sẽ ném `IntegrityError`, đảm bảo không bao giờ tạo 2 đơn trùng ngay cả khi 2 request đến cùng mili-giây.
4. Tạo `approval_tasks` với `due_at` tính bằng hàm nghiệp vụ bỏ qua cuối tuần + `holiday_calendars`. Nếu `assigned_to` đang có bản ghi `delegations` hiệu lực tại thời điểm tạo -> gán `assigned_to = delegatee_id`, `delegated_from_id = delegator_id`.

### Quy tắc xử lý khi đơn thay đổi sau duyệt / hủy / sửa
- Phát sự kiện `LeaveRequestChanged(employee_id, start_at, end_at)`:
  - Kiểm tra `payroll_periods` chứa các `work_date` bị ảnh hưởng:
    - Nếu `status = 'open'`: chạy lại **Đối chiếu khung ca** (`shift_reconciliations`).
    - Nếu `status = 'locked'`: **không** sửa `shift_reconciliations` của kỳ đã khóa; sinh bản ghi `period_adjustment_entries` trỏ `target_period_id` sang kỳ đang mở tiếp theo.

---

## 5. Đối chiếu Khung ca — 10 Trạng thái (Luồng 6)

Hàm `reconcile_shift(employee_id, work_date, shift_id)` phải **idempotent** (chạy lại nhiều lần cho cùng kết quả) và xét theo thứ tự ưu tiên:

1. **Ngày nghỉ / lễ (`holiday_off`):** `work_date` thuộc `holiday_calendars` hoặc `employee_schedules.is_day_off = TRUE` (và không có ca làm bù).
2. **Công tác (`business_trip`):** Có `leave_requests` đã `approved` với `category = 'business_trip'` phủ khung ca -> không cần log camera.
3. **Mâu thuẫn (`conflict`):** Có `leave_requests` đã `approved` (nghỉ cả ca) **NHƯNG** vẫn phát sinh `raw_scan_logs` (không bị suppress) trong khung ca -> đẩy hàng chờ HR xác minh.
4. **Có phép (`approved_leave`):** Có `leave_requests` đã `approved` phủ toàn bộ ca (hoặc phủ phần nghỉ nửa ngày kết hợp với log quét hợp lệ cho nửa ca còn lại).
5. **Vượt khung đơn (`exceeded_leave_window`):** Có đơn đi muộn/về sớm hoặc nghỉ nửa ngày đã duyệt, nhưng log thực tế đến muộn hơn/về sớm hơn giờ đã xin.
6. **Chờ giải trình (`pending_explanation`):** Thiếu log hoặc không có log, nhưng vẫn đang nằm trong `explanation_due_at` (thời hạn cho phép bổ sung đơn).
7. **Vắng không phép (`unexcused_absence`):** Không có log vào & ra, không có đơn hợp lệ, đã quá hạn giải trình.
8. **Thiếu 1 lần quét (`missing_punch`):** Chỉ có `first_in_time` hoặc chỉ có `last_out_time` (đã qua cửa sổ đóng khung ca và quá hạn giải trình).
9. **Đi muộn, về sớm (`late_or_early`):** Có đủ 2 đầu quét nhưng `late_minutes > shift.grace_late_minutes` hoặc `early_leave_minutes > shift.grace_early_minutes` và không có đơn bù.
10. **Đủ công (`sufficient`):** Đủ lượt quét trong khung ca, không vi phạm ngưỡng trễ/sớm.
