import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.models.payroll import AuditLog


def write_audit_log(
    db: Session,
    *,
    actor_id: uuid.UUID | None,
    actor_type: str,
    action: str,
    entity_type: str,
    entity_id: str | uuid.UUID,
    before_value: dict[str, Any] | None = None,
    after_value: dict[str, Any] | None = None,
    reason: str | None = None,
) -> AuditLog:
    """Ghi nhật ký kiểm toán bất biến (append-only)."""
    entry = AuditLog(
        actor_id=actor_id,
        actor_type=actor_type,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id),
        before_value=before_value,
        after_value=after_value,
        reason=reason,
    )
    db.add(entry)
    db.flush()
    return entry
