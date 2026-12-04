-- ============================================================================
-- HỆ THỐNG CHẤM CÔNG KHÔNG CHẠM - XIN PHÉP QUA ZALO - ĐỐI CHIẾU CÔNG TỰ ĐỘNG
-- Database: PostgreSQL 15+
-- Thiết kế khớp 1-1 với 6 luồng nghiệp vụ (Hình 1 -> Hình 6)
-- ============================================================================

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS btree_gist; -- Dùng cho EXCLUDE constraint chống trùng khoảng thời gian đơn

-- ============================================================================
-- 0. ENUM TYPES
-- ============================================================================

CREATE TYPE user_role AS ENUM ('employee', 'manager', 'hr', 'admin');
CREATE TYPE employment_status AS ENUM ('pending_hr', 'active', 'on_leave', 'resigned');
CREATE TYPE zalo_link_status AS ENUM ('pending_hr', 'active', 'rejected', 'revoked');

CREATE TYPE leave_category AS ENUM ('annual_leave', 'unpaid_leave', 'sick_leave', 'business_trip', 'personal_paid', 'personal_unpaid', 'compensatory', 'other');
CREATE TYPE request_source AS ENUM ('zalo_bot', 'web_form', 'manager_on_behalf');
CREATE TYPE leave_request_status AS ENUM (
    'pending_employee_confirm', -- Người khác gửi hộ, chờ người nghỉ xác nhận (Hình 4)
    'pending_unpaid_confirm',   -- Vượt quỹ phép, chờ đồng ý chuyển phần dư sang không lương (Hình 4)
    'pending_approval',         -- Đã giữ chỗ quỹ phép, nằm trong hàng chờ duyệt (Hình 4, 5)
    'approved',                 -- Đã duyệt, giữ chỗ -> đã trừ (Hình 5)
    'rejected',                 -- Từ chối kèm lý do, đã hoàn giữ chỗ (Hình 5)
    'cancelled',                -- Đã hủy/sửa, đã hoàn giữ chỗ (Hình 5)
    'expired'                   -- Hết hạn xác nhận trước khi vào hàng chờ
);

CREATE TYPE approval_task_status AS ENUM ('pending', 'approved', 'rejected', 'escalated', 'skipped', 'cancelled');
CREATE TYPE bot_session_status AS ENUM ('collecting', 'confirming', 'fallback_web', 'completed', 'expired');
CREATE TYPE payroll_period_status AS ENUM ('open', 'locked');

-- 10 trạng thái khung ca (Hình 6 & Slide 9)
CREATE TYPE shift_reconciliation_status AS ENUM (
    'sufficient',            -- Đủ công
    'approved_leave',        -- Có phép (kể cả nửa ngày)
    'business_trip',         -- Công tác (không cần log camera)
    'holiday_off',           -- Ngày nghỉ, lễ
    'missing_punch',         -- Thiếu 1 lần quét
    'pending_explanation',   -- Chờ giải trình (trong hạn bổ sung đơn)
    'unexcused_absence',     -- Vắng không phép
    'late_or_early',         -- Đi muộn, về sớm
    'exceeded_leave_window', -- Vượt khung đơn (đến muộn hơn giờ đã xin)
    'conflict'               -- Mâu thuẫn (đơn nghỉ nhưng vẫn có log)
);

-- ============================================================================
-- 1. LUỒNG 1: NỀN TẢNG, TỔ CHỨC, SINH TRẮC HỌC, ZALO & CA LÀM
-- ============================================================================

CREATE TABLE departments (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    code            VARCHAR(32) UNIQUE NOT NULL,
    name            VARCHAR(150) NOT NULL,
    parent_id       UUID REFERENCES departments(id) ON DELETE SET NULL,
    manager_id      UUID, -- FK gắn sau khi tạo bảng employees
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE employees (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_code   VARCHAR(32) UNIQUE NOT NULL,
    full_name       VARCHAR(150) NOT NULL,
    email           VARCHAR(150) UNIQUE,
    phone           VARCHAR(30),
    department_id   UUID REFERENCES departments(id) ON DELETE RESTRICT,
    manager_id      UUID REFERENCES employees(id) ON DELETE SET NULL,
    role            user_role NOT NULL DEFAULT 'employee',
    status          employment_status NOT NULL DEFAULT 'active',
    joined_at       DATE NOT NULL DEFAULT CURRENT_DATE,
    resigned_at     DATE,
    attendance_mode VARCHAR(32) NOT NULL DEFAULT 'face',
    password_hash   TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE departments
    ADD CONSTRAINT fk_departments_manager
    FOREIGN KEY (manager_id) REFERENCES employees(id) ON DELETE SET NULL;

-- Cây tổ chức & chuỗi duyệt nhiều cấp (nếu phòng ban/nhân viên có chuỗi duyệt riêng)
CREATE TABLE approval_chains (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    department_id   UUID REFERENCES departments(id) ON DELETE CASCADE,
    employee_id     UUID REFERENCES employees(id) ON DELETE CASCADE,
    step_order      SMALLINT NOT NULL CHECK (step_order >= 1),
    approver_id     UUID NOT NULL REFERENCES employees(id) ON DELETE RESTRICT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (department_id IS NOT NULL OR employee_id IS NOT NULL)
);

-- Ủy quyền duyệt khi cấp trên vắng (Hình 1, Hình 5)
CREATE TABLE delegations (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    delegator_id    UUID NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    delegatee_id    UUID NOT NULL REFERENCES employees(id) ON DELETE RESTRICT,
    valid_from      TIMESTAMPTZ NOT NULL,
    valid_to        TIMESTAMPTZ NOT NULL,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_by      UUID NOT NULL REFERENCES employees(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (valid_to > valid_from),
    CHECK (delegator_id <> delegatee_id)
);

-- Đồng ý thu thập dữ liệu sinh trắc học bằng văn bản điện tử (Hình 1, Slide 4)
CREATE TABLE biometric_consents (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id     UUID NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    consent_version VARCHAR(32) NOT NULL,
    consented_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    revoked_at      TIMESTAMPTZ,
    ip_address      INET,
    document_hash   VARCHAR(128) NOT NULL
);

-- Vector khuôn mặt mã hóa (KHÔNG lưu ảnh gốc; xóa sạch khi nghỉ việc)
CREATE TABLE face_vectors (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id     UUID NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    encrypted_vector BYTEA NOT NULL, -- Vector đặc trưng đã mã hóa (AES-GCM/Fernet)
    model_version   VARCHAR(64) NOT NULL,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (employee_id, model_version)
);

-- Mã dùng một lần để liên kết Zalo (đăng nhập web -> lấy mã -> gửi bot -> HR duyệt)
CREATE TABLE zalo_link_tokens (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id     UUID NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    token_hash      VARCHAR(128) UNIQUE NOT NULL,
    expires_at      TIMESTAMPTZ NOT NULL,
    used_at         TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Liên kết Zalo ID <-> Employee (HR duyệt lần hai để chống giả mạo danh tính)
CREATE TABLE zalo_links (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id     UUID NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    zalo_user_id    VARCHAR(128) NOT NULL,
    zalo_display_name VARCHAR(150),
    status          zalo_link_status NOT NULL DEFAULT 'pending_hr',
    approved_by     UUID REFERENCES employees(id) ON DELETE SET NULL,
    approved_at     TIMESTAMPTZ,
    revoked_at      TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Một nhân viên chỉ có 1 liên kết Zalo active; một Zalo ID chỉ gắn 1 nhân viên active
CREATE UNIQUE INDEX uq_zalo_links_active_emp ON zalo_links(employee_id) WHERE status = 'active';
CREATE UNIQUE INDEX uq_zalo_links_active_zid ON zalo_links(zalo_user_id) WHERE status = 'active';

-- Ca làm việc (hỗ trợ ca đêm qua ngày)
CREATE TABLE shifts (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    code                    VARCHAR(32) UNIQUE NOT NULL,
    name                    VARCHAR(100) NOT NULL,
    start_time              TIME NOT NULL,
    end_time                TIME NOT NULL,
    crosses_midnight        BOOLEAN NOT NULL DEFAULT FALSE,
    grace_late_minutes      SMALLINT NOT NULL DEFAULT 10 CHECK (grace_late_minutes >= 0),
    grace_early_minutes     SMALLINT NOT NULL DEFAULT 10 CHECK (grace_early_minutes >= 0),
    checkin_window_before_m SMALLINT NOT NULL DEFAULT 60, -- Mở cửa sổ quét trước giờ vào
    checkout_window_after_m SMALLINT NOT NULL DEFAULT 120, -- Đóng khung ca sau giờ ra
    work_units              NUMERIC(4,2) NOT NULL DEFAULT 1.00,
    is_night_shift          BOOLEAN NOT NULL DEFAULT FALSE,
    is_active               BOOLEAN NOT NULL DEFAULT TRUE
);

-- Cấu hình tham số vận hành Quy chế động (KHÔNG hard-code)
CREATE TABLE system_policies (
    key             VARCHAR(64) PRIMARY KEY,
    value_json      JSONB NOT NULL DEFAULT '{}'::jsonb,
    value_type      VARCHAR(16) NOT NULL DEFAULT 'string',
    group_name      VARCHAR(64) NOT NULL DEFAULT 'Chung',
    label           VARCHAR(180) NOT NULL,
    unit            VARCHAR(48),
    updated_by      UUID REFERENCES employees(id) ON DELETE SET NULL,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Lịch ngày lễ / ngày nghỉ công ty
CREATE TABLE holiday_calendars (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    holiday_date    DATE UNIQUE NOT NULL,
    name            VARCHAR(150) NOT NULL,
    is_paid         BOOLEAN NOT NULL DEFAULT TRUE
);

-- Phân ca cho nhân viên theo ngày
CREATE TABLE employee_schedules (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id     UUID NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    work_date       DATE NOT NULL,
    shift_id        UUID REFERENCES shifts(id) ON DELETE RESTRICT, -- NULL nếu là ngày nghỉ tuần
    is_day_off      BOOLEAN NOT NULL DEFAULT FALSE,
    UNIQUE (employee_id, work_date)
);

-- Loại nghỉ phép
CREATE TABLE leave_types (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    code            VARCHAR(32) UNIQUE NOT NULL,
    name            VARCHAR(100) NOT NULL,
    category        leave_category NOT NULL,
    deducts_balance BOOLEAN NOT NULL DEFAULT TRUE,
    requires_doc    BOOLEAN NOT NULL DEFAULT FALSE,
    is_paid         BOOLEAN NOT NULL DEFAULT TRUE,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE
);

-- Quỹ phép theo tháng: tách rõ total, held (đang giữ chỗ chờ duyệt), used (đã duyệt)
CREATE TABLE leave_balances (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id     UUID NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    leave_type_id   UUID NOT NULL REFERENCES leave_types(id) ON DELETE RESTRICT,
    year            SMALLINT NOT NULL,
    month           SMALLINT NOT NULL CHECK (month BETWEEN 1 AND 12),
    total_days      NUMERIC(6,2) NOT NULL DEFAULT 0 CHECK (total_days >= 0),
    carried_over_days NUMERIC(6,2) NOT NULL DEFAULT 0 CHECK (carried_over_days >= 0),
    carryover_expires_at DATE,
    held_days       NUMERIC(6,2) NOT NULL DEFAULT 0 CHECK (held_days >= 0),
    used_days       NUMERIC(6,2) NOT NULL DEFAULT 0 CHECK (used_days >= 0),
    version         INT NOT NULL DEFAULT 1, -- Optimistic lock bổ sung cho SELECT FOR UPDATE
    UNIQUE (employee_id, leave_type_id, year, month),
    CHECK (held_days + used_days <= total_days) -- Khóa cứng không bao giờ âm quỹ phép (Hình 4)
);

-- ============================================================================
-- 2. LUỒNG 2: CAMERA & LOG CHẤM CÔNG THÔ
-- ============================================================================

CREATE TABLE devices (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    device_code     VARCHAR(64) UNIQUE NOT NULL,
    name            VARCHAR(150) NOT NULL,
    location        VARCHAR(150),
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    last_seen_at    TIMESTAMPTZ
);

-- Log thô mọi lần quét (chưa chốt giờ vào/ra; lưu cả giờ thiết bị và giờ máy chủ)
CREATE TABLE raw_scan_logs (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    device_id           UUID NOT NULL REFERENCES devices(id) ON DELETE RESTRICT,
    employee_id         UUID NOT NULL REFERENCES employees(id) ON DELETE RESTRICT,
    device_time         TIMESTAMPTZ NOT NULL,
    server_time         TIMESTAMPTZ NOT NULL DEFAULT now(),
    is_offline_sync     BOOLEAN NOT NULL DEFAULT FALSE, -- Cờ gửi bù khi camera mất mạng (Hình 2)
    liveness_score      NUMERIC(5,4) NOT NULL,
    match_confidence    NUMERIC(5,4) NOT NULL,
    dedup_group_id      UUID,                           -- Gộp lần quét trùng trong vài phút
    is_suppressed_dup   BOOLEAN NOT NULL DEFAULT FALSE, -- TRUE nếu bị gộp trùng
    client_event_id     VARCHAR(128) NOT NULL,          -- Idempotency key từ thiết bị khi gửi bù
    UNIQUE (device_id, client_event_id)
);

CREATE INDEX idx_raw_scan_emp_time ON raw_scan_logs(employee_id, device_time) WHERE NOT is_suppressed_dup;

-- Người lạ hoặc nghi giả mạo: cách ly khỏi dữ liệu công, tự xóa ảnh sau N ngày
CREATE TABLE stranger_alerts (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    device_id       UUID NOT NULL REFERENCES devices(id) ON DELETE RESTRICT,
    captured_at     TIMESTAMPTZ NOT NULL,
    reason          VARCHAR(64) NOT NULL, -- 'unknown_face' | 'spoof_suspected'
    snapshot_path   TEXT,                 -- Đường dẫn ảnh tạm (xóa khi quá purge_at)
    purge_at        TIMESTAMPTZ NOT NULL,
    purged_at       TIMESTAMPTZ,
    resolved_status VARCHAR(24),          -- NULL | 'accepted' | 'dismissed'
    resolved_employee_id UUID REFERENCES employees(id) ON DELETE SET NULL,
    resolved_by     UUID REFERENCES employees(id) ON DELETE SET NULL,
    resolved_at     TIMESTAMPTZ,
    resolution_note TEXT
);

-- HR sửa công tay khi camera lỗi (bắt buộc có lý do & audit log)
CREATE TABLE manual_attendance_logs (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id     UUID NOT NULL REFERENCES employees(id) ON DELETE RESTRICT,
    work_date       DATE NOT NULL,
    shift_id        UUID NOT NULL REFERENCES shifts(id) ON DELETE RESTRICT,
    punch_type      VARCHAR(16) NOT NULL CHECK (punch_type IN ('check_in', 'check_out')),
    adjusted_time   TIMESTAMPTZ NOT NULL,
    reason          TEXT NOT NULL,
    created_by      UUID NOT NULL REFERENCES employees(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ============================================================================
-- 3. LUỒNG 3: ZALO BOT & LLM SESSION
-- ============================================================================

CREATE TABLE zalo_inbound_messages (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    zalo_msg_id     VARCHAR(128) UNIQUE NOT NULL, -- Chống trùng webhook
    group_id        VARCHAR(128),
    zalo_user_id    VARCHAR(128) NOT NULL,
    raw_text        TEXT NOT NULL,
    is_bot_tagged   BOOLEAN NOT NULL DEFAULT FALSE,
    received_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE bot_sessions (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    zalo_user_id        VARCHAR(128) NOT NULL,
    employee_id         UUID REFERENCES employees(id) ON DELETE SET NULL,
    group_id            VARCHAR(128),
    status              bot_session_status NOT NULL DEFAULT 'collecting',
    retry_count         SMALLINT NOT NULL DEFAULT 0 CHECK (retry_count BETWEEN 0 AND 3), -- Tối đa 3 lần (Hình 3)
    extracted_payload   JSONB NOT NULL DEFAULT '{}'::jsonb,
    last_message_id     UUID REFERENCES zalo_inbound_messages(id),
    expires_at          TIMESTAMPTZ NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ============================================================================
-- 4. LUỒNG 4 & 5: ĐƠN TỪ, GIỮ CHỖ QUỸ PHÉP & VÒNG ĐỜI DUYỆT
-- ============================================================================

CREATE TABLE leave_requests (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    request_code            VARCHAR(32) UNIQUE NOT NULL,
    source                  request_source NOT NULL,
    requester_id            UUID NOT NULL REFERENCES employees(id) ON DELETE RESTRICT, -- Người gửi/tạo
    employee_id             UUID NOT NULL REFERENCES employees(id) ON DELETE RESTRICT, -- Người nghỉ
    leave_type_id           UUID NOT NULL REFERENCES leave_types(id) ON DELETE RESTRICT,
    parent_group_id         UUID, -- Liên kết 2 đơn khi tách phần vượt quỹ sang nghỉ không lương (Hình 4)

    -- Khoảng thời gian xin nghỉ (dùng để check trùng bằng EXCLUDE constraint)
    start_at                TIMESTAMPTZ NOT NULL,
    end_at                  TIMESTAMPTZ NOT NULL,
    day_part                VARCHAR(16) NOT NULL DEFAULT 'full' CHECK (day_part IN ('full', 'morning', 'afternoon', 'custom_hours')),
    total_days              NUMERIC(6,2) NOT NULL CHECK (total_days > 0),

    reason                  TEXT,
    raw_message_id          UUID REFERENCES zalo_inbound_messages(id),
    raw_message_text        TEXT,  -- Lưu song song tin gốc để đối chứng (Slide 6)
    llm_extracted_json      JSONB, -- Kết quả bóc tách của LLM

    -- Các cờ kiểm soát nghiệp vụ (Hình 4, 5)
    is_on_behalf            BOOLEAN GENERATED ALWAYS AS (requester_id <> employee_id) STORED,
    is_late_submission      BOOLEAN NOT NULL DEFAULT FALSE,
    is_urgent               BOOLEAN NOT NULL DEFAULT FALSE,
    requires_verification   BOOLEAN NOT NULL DEFAULT FALSE,
    requires_two_level      BOOLEAN NOT NULL DEFAULT FALSE,
    advance_notice_violated BOOLEAN NOT NULL DEFAULT FALSE,
    doc_status              VARCHAR(24) NOT NULL DEFAULT 'not_required',
    doc_due_at              TIMESTAMPTZ,
    doc_reference           TEXT,
    status                  leave_request_status NOT NULL,

    -- Theo dõi giữ chỗ quỹ phép trên chính đơn này để hoàn quỹ chính xác
    held_balance_year       SMALLINT,
    held_balance_month      SMALLINT,
    held_days               NUMERIC(6,2) NOT NULL DEFAULT 0 CHECK (held_days >= 0),

    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (end_at > start_at)
);

-- CHỐNG TRÙNG ĐƠN Ở TẦNG DB: Cùng 1 nhân viên không thể có 2 đơn đang chờ/đã duyệt giao nhau về thời gian
ALTER TABLE leave_requests
    ADD CONSTRAINT excl_no_overlapping_active_leave
    EXCLUDE USING gist (
        employee_id WITH =,
        tstzrange(start_at, end_at, '[)') WITH &&
    )
    WHERE (status IN ('pending_employee_confirm', 'pending_unpaid_confirm', 'pending_approval', 'approved'));

-- Hàng đợi duyệt, nhắc quá hạn & leo thang cấp trên (Hình 5)
CREATE TABLE approval_tasks (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    leave_request_id    UUID NOT NULL REFERENCES leave_requests(id) ON DELETE CASCADE,
    step_order          SMALLINT NOT NULL DEFAULT 1,
    assigned_to         UUID NOT NULL REFERENCES employees(id) ON DELETE RESTRICT,
    delegated_from_id   UUID REFERENCES employees(id) ON DELETE SET NULL, -- Ghi nhận nếu duyệt thay qua ủy quyền
    status              approval_task_status NOT NULL DEFAULT 'pending',
    due_at              TIMESTAMPTZ NOT NULL, -- Tính theo giờ làm việc, bỏ cuối tuần & lễ
    reminded_count      SMALLINT NOT NULL DEFAULT 0 CHECK (reminded_count >= 0),
    last_reminded_at    TIMESTAMPTZ,
    escalation_level    SMALLINT NOT NULL DEFAULT 0,
    escalated_to_hr     BOOLEAN NOT NULL DEFAULT FALSE,
    acted_by            UUID REFERENCES employees(id) ON DELETE SET NULL,
    acted_at            TIMESTAMPTZ,
    decision_reason     TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_approval_tasks_pending ON approval_tasks(assigned_to, status, due_at) WHERE status = 'pending';

-- ============================================================================
-- 5. LUỒNG 6: ĐỐI CHIẾU KHUNG CA, CHỐT KỲ CÔNG & NHẬT KÝ KIỂM TOÁN BẤT BIẾN
-- ============================================================================

CREATE TABLE payroll_periods (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    period_code     VARCHAR(16) UNIQUE NOT NULL, -- VD: '2026-11'
    start_date      DATE NOT NULL,
    end_date        DATE NOT NULL,
    status          payroll_period_status NOT NULL DEFAULT 'open',
    locked_by       UUID REFERENCES employees(id) ON DELETE SET NULL,
    locked_at       TIMESTAMPTZ,
    CHECK (end_date >= start_date)
);

-- Kết quả đối chiếu từng khung ca (Idempotent: chạy lại an toàn khi đơn đổi)
CREATE TABLE shift_reconciliations (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    payroll_period_id   UUID NOT NULL REFERENCES payroll_periods(id) ON DELETE RESTRICT,
    employee_id         UUID NOT NULL REFERENCES employees(id) ON DELETE RESTRICT,
    work_date           DATE NOT NULL,
    shift_id            UUID REFERENCES shifts(id) ON DELETE RESTRICT,

    first_in_time       TIMESTAMPTZ,
    last_out_time       TIMESTAMPTZ,
    leave_request_id    UUID REFERENCES leave_requests(id) ON DELETE SET NULL,

    status              shift_reconciliation_status NOT NULL,
    worked_units        NUMERIC(4,2) NOT NULL DEFAULT 0,
    late_minutes        INT NOT NULL DEFAULT 0,
    early_leave_minutes INT NOT NULL DEFAULT 0,
    explanation_due_at  TIMESTAMPTZ, -- Hạn bổ sung đơn cho trạng thái 'pending_explanation'
    explanation_text    TEXT,
    reconciled_at       TIMESTAMPTZ NOT NULL DEFAULT now(),

    UNIQUE (employee_id, work_date, shift_id)
);

-- Bút toán điều chỉnh khi đơn thay đổi thuộc kỳ công ĐÃ KHÓA (Hình 5 & Slide 8)
CREATE TABLE period_adjustment_entries (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_period_id    UUID NOT NULL REFERENCES payroll_periods(id) ON DELETE RESTRICT, -- Kỳ đã khóa
    target_period_id    UUID NOT NULL REFERENCES payroll_periods(id) ON DELETE RESTRICT, -- Kỳ sau để cộng/trừ
    employee_id         UUID NOT NULL REFERENCES employees(id) ON DELETE RESTRICT,
    leave_request_id    UUID REFERENCES leave_requests(id) ON DELETE SET NULL,
    delta_work_units    NUMERIC(5,2) NOT NULL, -- Số công cộng/trừ
    reason              TEXT NOT NULL,
    settlement_required BOOLEAN NOT NULL DEFAULT FALSE, -- Đánh dấu thanh lý cuối kỳ cho NV đã nghỉ
    created_by          UUID NOT NULL REFERENCES employees(id),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (source_period_id <> target_period_id)
);

-- Nhật ký kiểm toán BẤT BIẾN: Chỉ thêm, không sửa, không xóa (Hình 6 & Slide 9)
CREATE TABLE audit_logs (
    id              BIGSERIAL PRIMARY KEY,
    actor_id        UUID REFERENCES employees(id) ON DELETE SET NULL, -- NULL nếu hệ thống tự chạy
    actor_type      VARCHAR(32) NOT NULL, -- 'employee' | 'hr' | 'admin' | 'system' | 'bot'
    action          VARCHAR(64) NOT NULL,
    entity_type     VARCHAR(64) NOT NULL,
    entity_id       TEXT NOT NULL,
    before_value    JSONB,
    after_value     JSONB,
    reason          TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_audit_logs_entity ON audit_logs(entity_type, entity_id, created_at DESC);

-- Trigger khóa cứng audit_logs: cấm tuyệt đối UPDATE và DELETE
CREATE OR REPLACE FUNCTION prevent_audit_log_mutation()
RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION 'audit_logs is append-only: % is forbidden', TG_OP;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_audit_logs_immutable
BEFORE UPDATE OR DELETE ON audit_logs
FOR EACH ROW EXECUTE FUNCTION prevent_audit_log_mutation();
