# MA TRẬN PHÂN QUYỀN HỆ THỐNG (5 VAI TRÒ)

**Quy ước ký hiệu:**
* `✓` Có quyền thực hiện
* `—` Không có quyền
* `Nhóm` / `Toàn CT` / `Xem` Phạm vi quyền giới hạn cụ thể

---

## 1. Cá nhân

| Tính năng | Nhân viên | Quản lý | HR | Giám đốc | Admin | Ghi chú |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| Chấm công (Khuôn mặt / PIN / Thẻ / QR) | ✓ | ✓ | ✓ | Miễn | ✓* | `*` Áp dụng nếu Admin là nhân sự nội bộ |
| Xem bảng công, quỹ phép, OT cá nhân | ✓ | ✓ | ✓ | ✓ | ✓* | Chỉ xem dữ liệu của chính mình |
| Tạo / hủy đơn nghỉ, OT, giải trình | ✓ | ✓ | ✓ | Lịch vắng | ✓* | Giám đốc chỉ tạo lịch vắng, không cần duyệt |
| Tải chứng từ, liên kết Zalo, rút đồng ý NĐ13 | ✓ | ✓ | ✓ | ✓ | ✓* | Xóa vector trong 72h nếu rút đồng ý |

---

## 2. Phê duyệt

| Tính năng | Nhân viên | Quản lý | HR | Giám đốc | Admin | Ghi chú |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| Xem lịch làm việc & quân số | — | Nhóm | Toàn CT | Toàn CT | — | Không hiển thị lý do nhạy cảm cho người ngoài luồng |
| Duyệt đơn cấp 1 (< 3 ngày), OT, giải trình | — | Nhóm | — | QL / HR | — | Chặn tự duyệt đơn của chính mình |
| Duyệt đơn cấp 2 (≥ 3 ngày) & đơn leo thang | — | — | ✓ | ✓ | — | Quá SLA 8 giờ tự động leo thang |
| Duyệt tạm nghỉ ốm đột xuất | — | Nhóm | ✓ | QL / HR | — | Mở hạn 3 ngày làm việc nộp giấy khám |
| Hỏi thêm (tạm dừng SLA) / Từ chối đơn | — | Nhóm | ✓ | ✓ | — | Từ chối bắt buộc nhập lý do |
| Thiết lập / hủy ủy quyền duyệt đơn | — | ✓ | ✓ | ✓ | — | Áp dụng theo khoảng thời gian cố định |

---

## 3. Nhân sự

| Tính năng | Nhân viên | Quản lý | HR | Giám đốc | Admin | Ghi chú |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| Kiểm duyệt chứng từ (y tế, hiếu hỉ, công tác) | — | Xem | ✓ | Xem | — | Xác nhận hợp lệ / yêu cầu bổ sung |
| Chấm tay bổ sung & xác nhận vắng không phép | — | — | ✓ | Cho HR | — | Bắt buộc ghi lý do; cấm tự chấm tay |
| Xử lý ảnh chấm công lỗi / nghi giả mạo | — | — | ✓ | Xem | — | Ảnh lưu tối đa 30 ngày rồi tự xóa |
| Nhập đơn giấy hộ nhân viên | — | — | ✓ | — | — | Gửi thông báo xác nhận tới nhân viên |
| Quản lý hồ sơ, gán ca, phép năm, miễn trừ kỷ luật | — | — | ✓ | Xem | — | Gắn cờ miễn trừ kỷ luật (BLLĐ) |
| Thực hiện quy trình nghỉ việc (Offboarding) | — | — | ✓ | Xem | — | Tất toán phép 14 ngày; xóa sinh trắc học 72h |
| Đặt lại khuôn mặt, thu hồi Zalo, cấp PIN/Thẻ | — | — | ✓ | — | ✓ | Hỗ trợ khẩn cấp & tuân thủ NĐ13 |
| Bật / tắt chế độ chấm công dự phòng sự cố | — | — | ✓ | — | ✓ | Nhập bù công trong 24 giờ |

---

## 4. Kỳ công

| Tính năng | Nhân viên | Quản lý | HR | Giám đốc | Admin | Ghi chú |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| Rà soát tồn đọng & nhắc duyệt hàng loạt | — | — | ✓ | — | — | Quét đơn treo, thiếu lượt, quá hạn chứng từ |
| Khóa sổ kỳ công tháng | — | — | ✓ | — | — | Khóa xong chặn mọi sửa đổi hồi tố |
| Tạo bút toán điều chỉnh sau khóa kỳ | — | — | ✓ | Xem | — | Tự động cộng/trừ sang kỳ sau hoặc phiếu tất toán |
| Xuất bảng công tính lương (Excel / CSV) | — | — | ✓ | ✓ | — | Kèm chi tiết đi muộn, OT, lý do điều chỉnh |

---

## 5. Báo cáo & Giám sát

| Tính năng | Nhân viên | Quản lý | HR | Giám đốc | Admin | Ghi chú |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| Báo cáo đi muộn, nghỉ phép, OT | — | Nhóm | Toàn CT | Toàn CT | — | Lọc theo phòng ban, thời gian |
| Cảnh báo ngưỡng 14 ngày BHXH & 3 mốc kỷ luật | — | — | ✓ | ✓ | — | 5 ngày liên tục · 5/30 ngày · 20/365 ngày |
| Xem & xuất Nhật ký hệ thống (Audit Log) | — | — | Nghiệp vụ | Toàn bộ | Toàn bộ | Bất biến, không ai được xóa hoặc sửa |

---

## 6. Hệ thống & Thiết bị

| Tính năng | Nhân viên | Quản lý | HR | Giám đốc | Admin | Ghi chú |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| Cấu hình ca làm việc & lịch nghỉ lễ hằng năm | — | — | Xem | Xem | ✓ | Loại trừ ngày lễ khỏi SLA 8 giờ |
| Cấu hình 20 tham số quy chế & sơ đồ duyệt | — | — | Xem | Xem | ✓ | Mọi thay đổi gửi log tới Giám đốc |
| Quản lý tài khoản & gán phân quyền (RBAC) | — | — | — | Xem | ✓ | Hỗ trợ gán nhiều vai trò cho 1 tài khoản |
| Quản trị thiết bị Kiosk, đồng bộ offline | — | — | — | — | ✓ | Quản lý IP, token, hàng đợi đồng bộ |
| Mở khóa Kiosk bằng PIN quản trị | — | — | ĐK mặt | — | ✓ | HR mở để đăng ký mặt; Admin mở cả Tech View |
| Nâng cấp mô hình AI & mã hóa lại vector | — | — | — | — | ✓ | Hỗ trợ tạm dừng và quay lại phiên bản cũ |

---

## Nguyên tắc khóa cứng (Backend Rules)

1. **Chặn tự duyệt & tự sửa công:** Hệ thống bắt buộc kiểm tra `actor.employee_id !== target.employee_id` ở mọi API phê duyệt, chấm tay và kiểm duyệt chứng từ.
2. **Tách tài khoản khỏi hồ sơ nhân sự:** Cho phép tài khoản `Admin` có `employee_id` (nhân viên IT kiêm nhiệm) hoặc rỗng (tài khoản hệ thống dự phòng `ROOT00`).
3. **Hỗ trợ đa vai trò:** Một người có thể cầm nhiều vai trò cùng lúc (ví dụ: Trưởng HCNS cầm `Quản lý` + `HR`), quyền hiển thị là phép hợp nhưng vẫn chịu khóa cứng tại mục 1.
4. **Miễn trừ Giám đốc:** Bật cờ `exempt_attendance = true` để không tính thiếu lượt/vắng không phép đối với tài khoản Giám đốc.