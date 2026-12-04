import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Numeric,
    SmallInteger,
    String,
    Text,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.enums import ApprovalTaskStatus, BotSessionStatus, DayPart, LeaveRequestStatus, RequestSource


class ZaloInboundMessage(Base):
    __tablename__ = "zalo_inbound_messages"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    zalo_msg_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    group_id: Mapped[str | None] = mapped_column(String(128))
    zalo_user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    is_bot_tagged: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class BotSession(Base):
    __tablename__ = "bot_sessions"
    __table_args__ = (CheckConstraint("retry_count BETWEEN 0 AND 3", name="ck_bot_session_retry_limit"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    zalo_user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="SET NULL"))
    group_id: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[BotSessionStatus] = mapped_column(
        Enum(BotSessionStatus, values_callable=lambda e: [m.value for m in e]),
        default=BotSessionStatus.COLLECTING,
        nullable=False,
    )
    retry_count: Mapped[int] = mapped_column(SmallInteger, default=0, nullable=False)
    extracted_payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    last_message_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("zalo_inbound_messages.id"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class LeaveRequest(Base):
    __tablename__ = "leave_requests"
    __table_args__ = (
        CheckConstraint("total_days > 0", name="ck_leave_req_total_days"),
        CheckConstraint("held_days >= 0", name="ck_leave_req_held_days"),
        CheckConstraint("end_at > start_at", name="ck_leave_req_window"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    request_code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    source: Mapped[RequestSource] = mapped_column(
        Enum(RequestSource, values_callable=lambda e: [m.value for m in e]), nullable=False
    )
    requester_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False
    )
    employee_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False
    )
    leave_type_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("leave_types.id", ondelete="RESTRICT"), nullable=False
    )
    parent_group_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)

    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    day_part: Mapped[DayPart] = mapped_column(
        Enum(DayPart, values_callable=lambda e: [m.value for m in e]),
        default=DayPart.FULL,
        nullable=False,
    )
    total_days: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)

    reason: Mapped[str | None] = mapped_column(Text)
    raw_message_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("zalo_inbound_messages.id"))
    raw_message_text: Mapped[str | None] = mapped_column(Text)
    llm_extracted_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    is_late_submission: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_urgent: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    requires_verification: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    requires_two_level: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    advance_notice_violated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    handover_to: Mapped[str | None] = mapped_column(String(150))
    clarification_note: Mapped[str | None] = mapped_column(Text)
    sla_paused: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    doc_status: Mapped[str] = mapped_column(String(24), default="not_required", nullable=False)
    doc_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    doc_reference: Mapped[str | None] = mapped_column(Text)
    status: Mapped[LeaveRequestStatus] = mapped_column(
        Enum(LeaveRequestStatus, values_callable=lambda e: [m.value for m in e]), nullable=False
    )

    held_balance_year: Mapped[int | None] = mapped_column(SmallInteger)
    held_balance_month: Mapped[int | None] = mapped_column(SmallInteger)
    held_days: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=Decimal("0.00"), nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    @property
    def is_on_behalf(self) -> bool:
        return self.requester_id != self.employee_id


class ApprovalTask(Base):
    __tablename__ = "approval_tasks"
    __table_args__ = (CheckConstraint("reminded_count >= 0", name="ck_approval_reminded"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    leave_request_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("leave_requests.id", ondelete="CASCADE"), nullable=False
    )
    step_order: Mapped[int] = mapped_column(SmallInteger, default=1, nullable=False)
    assigned_to: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False
    )
    delegated_from_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="SET NULL"))
    status: Mapped[ApprovalTaskStatus] = mapped_column(
        Enum(ApprovalTaskStatus, values_callable=lambda e: [m.value for m in e]),
        default=ApprovalTaskStatus.PENDING,
        nullable=False,
    )
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reminded_count: Mapped[int] = mapped_column(SmallInteger, default=0, nullable=False)
    last_reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    escalation_level: Mapped[int] = mapped_column(SmallInteger, default=0, nullable=False)
    escalated_to_hr: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    acted_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="SET NULL"))
    acted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
