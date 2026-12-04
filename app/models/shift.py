import uuid
from datetime import date, time
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    Enum,
    ForeignKey,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Time,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.enums import LeaveCategory


class Shift(Base):
    __tablename__ = "shifts"
    __table_args__ = (
        CheckConstraint("grace_late_minutes >= 0", name="ck_shifts_grace_late"),
        CheckConstraint("grace_early_minutes >= 0", name="ck_shifts_grace_early"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)
    crosses_midnight: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    grace_late_minutes: Mapped[int] = mapped_column(SmallInteger, default=10, nullable=False)
    grace_early_minutes: Mapped[int] = mapped_column(SmallInteger, default=10, nullable=False)
    checkin_window_before_m: Mapped[int] = mapped_column(SmallInteger, default=60, nullable=False)
    checkout_window_after_m: Mapped[int] = mapped_column(SmallInteger, default=120, nullable=False)
    work_units: Mapped[Decimal] = mapped_column(Numeric(4, 2), default=Decimal("1.00"), nullable=False)
    is_night_shift: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class HolidayCalendar(Base):
    __tablename__ = "holiday_calendars"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    holiday_date: Mapped[date] = mapped_column(Date, unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    is_paid: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class EmployeeSchedule(Base):
    __tablename__ = "employee_schedules"
    __table_args__ = (UniqueConstraint("employee_id", "work_date", name="uq_emp_schedule_date"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False)
    work_date: Mapped[date] = mapped_column(Date, nullable=False)
    shift_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("shifts.id", ondelete="RESTRICT"))
    is_day_off: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class LeaveType(Base):
    __tablename__ = "leave_types"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    category: Mapped[LeaveCategory] = mapped_column(
        Enum(LeaveCategory, values_callable=lambda e: [m.value for m in e]), nullable=False
    )
    deducts_balance: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    requires_doc: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_paid: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class LeaveBalance(Base):
    __tablename__ = "leave_balances"
    __table_args__ = (
        UniqueConstraint("employee_id", "leave_type_id", "year", "month", name="uq_leave_balance_emp_type_period"),
        CheckConstraint("month BETWEEN 1 AND 12", name="ck_leave_bal_month"),
        CheckConstraint("total_days >= 0", name="ck_leave_bal_total"),
        CheckConstraint("held_days >= 0", name="ck_leave_bal_held"),
        CheckConstraint("used_days >= 0", name="ck_leave_bal_used"),
        CheckConstraint("held_days + used_days <= total_days", name="ck_leave_bal_no_overdraw"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False)
    leave_type_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("leave_types.id", ondelete="RESTRICT"), nullable=False
    )
    year: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    month: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    total_days: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=Decimal("0.00"), nullable=False)
    carried_over_days: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=Decimal("0.00"), nullable=False)
    carryover_expires_at: Mapped[date | None] = mapped_column(Date)
    held_days: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=Decimal("0.00"), nullable=False)
    used_days: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=Decimal("0.00"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    @property
    def available_days(self) -> Decimal:
        return self.total_days - self.held_days - self.used_days
