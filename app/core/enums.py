from enum import Enum


class UserRole(str, Enum):
    EMPLOYEE = "employee"
    MANAGER = "manager"
    HR = "hr"
    DIRECTOR = "director"
    ADMIN = "admin"


class EmploymentStatus(str, Enum):
    PENDING_HR = "pending_hr"
    ACTIVE = "active"
    ON_LEAVE = "on_leave"
    RESIGNED = "resigned"


class ZaloLinkStatus(str, Enum):
    PENDING_HR = "pending_hr"
    ACTIVE = "active"
    REJECTED = "rejected"
    REVOKED = "revoked"


class LeaveCategory(str, Enum):
    ANNUAL_LEAVE = "annual_leave"
    UNPAID_LEAVE = "unpaid_leave"
    SICK_LEAVE = "sick_leave"
    BUSINESS_TRIP = "business_trip"
    PERSONAL_PAID = "personal_paid"
    PERSONAL_UNPAID = "personal_unpaid"
    COMPENSATORY = "compensatory"
    OTHER = "other"


class RequestSource(str, Enum):
    ZALO_BOT = "zalo_bot"
    WEB_FORM = "web_form"
    MANAGER_ON_BEHALF = "manager_on_behalf"


class DayPart(str, Enum):
    FULL = "full"
    MORNING = "morning"
    AFTERNOON = "afternoon"
    CUSTOM_HOURS = "custom_hours"


class LeaveRequestStatus(str, Enum):
    PENDING_EMPLOYEE_CONFIRM = "pending_employee_confirm"
    PENDING_UNPAID_CONFIRM = "pending_unpaid_confirm"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class ApprovalTaskStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    ESCALATED = "escalated"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


class BotSessionStatus(str, Enum):
    COLLECTING = "collecting"
    CONFIRMING = "confirming"
    FALLBACK_WEB = "fallback_web"
    COMPLETED = "completed"
    EXPIRED = "expired"


class PayrollPeriodStatus(str, Enum):
    OPEN = "open"
    LOCKED = "locked"


class ShiftReconciliationStatus(str, Enum):
    """10 trạng thái khung ca (Hình 6 & Slide 9)."""

    SUFFICIENT = "sufficient"
    APPROVED_LEAVE = "approved_leave"
    BUSINESS_TRIP = "business_trip"
    HOLIDAY_OFF = "holiday_off"
    MISSING_PUNCH = "missing_punch"
    PENDING_EXPLANATION = "pending_explanation"
    UNEXCUSED_ABSENCE = "unexcused_absence"
    LATE_OR_EARLY = "late_or_early"
    EXCEEDED_LEAVE_WINDOW = "exceeded_leave_window"
    CONFLICT = "conflict"
