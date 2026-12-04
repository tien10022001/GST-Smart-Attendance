import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.enums import PayrollPeriodStatus, ShiftReconciliationStatus


class PayrollPeriod(Base):
    __tablename__ = "payroll_periods"
    __table_args__ = (CheckConstraint("end_date >= start_date", name="ck_payroll_period_dates"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    period_code: Mapped[str] = mapped_column(String(16), unique=True, nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[PayrollPeriodStatus] = mapped_column(
        Enum(PayrollPeriodStatus, values_callable=lambda e: [m.value for m in e]),
        default=PayrollPeriodStatus.OPEN,
        nullable=False,
    )
    locked_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="SET NULL"))
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ShiftReconciliation(Base):
    __tablename__ = "shift_reconciliations"
    __table_args__ = (UniqueConstraint("employee_id", "work_date", "shift_id", name="uq_shift_reconcil_emp_date_shift"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    payroll_period_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("payroll_periods.id", ondelete="RESTRICT"), nullable=False
    )
    employee_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False
    )
    work_date: Mapped[date] = mapped_column(Date, nullable=False)
    shift_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("shifts.id", ondelete="RESTRICT"))

    first_in_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_out_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    leave_request_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("leave_requests.id", ondelete="SET NULL")
    )

    status: Mapped[ShiftReconciliationStatus] = mapped_column(
        Enum(ShiftReconciliationStatus, values_callable=lambda e: [m.value for m in e]), nullable=False
    )
    worked_units: Mapped[Decimal] = mapped_column(Numeric(4, 2), default=Decimal("0.00"), nullable=False)
    late_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    early_leave_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    explanation_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    explanation_text: Mapped[str | None] = mapped_column(Text)
    reconciled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class PeriodAdjustmentEntry(Base):
    __tablename__ = "period_adjustment_entries"
    __table_args__ = (CheckConstraint("source_period_id <> target_period_id", name="ck_period_adj_diff_period"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    source_period_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("payroll_periods.id", ondelete="RESTRICT"), nullable=False
    )
    target_period_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("payroll_periods.id", ondelete="RESTRICT"), nullable=False
    )
    employee_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False
    )
    leave_request_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("leave_requests.id", ondelete="SET NULL")
    )
    delta_work_units: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    settlement_required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="SET NULL"))
    actor_type: Mapped[str] = mapped_column(String(32), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(128), nullable=False)
    before_value: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    after_value: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
