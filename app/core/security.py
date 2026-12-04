import base64
import hashlib
import hmac
import json
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.enums import EmploymentStatus, UserRole
from app.models.org import Employee

_bearer = HTTPBearer(auto_error=False)
_CACHED_SECRET: str | None = None


def _get_auth_secret() -> str:
    global _CACHED_SECRET
    if settings.auth_secret_key.strip():
        return settings.auth_secret_key.strip()
    if _CACHED_SECRET:
        return _CACHED_SECRET

    key_file = Path(settings.cv_models_dir) / ".local_auth_secret.key"
    key_file.parent.mkdir(parents=True, exist_ok=True)
    if key_file.exists():
        _CACHED_SECRET = key_file.read_text(encoding="utf-8").strip()
    else:
        _CACHED_SECRET = secrets.token_urlsafe(32)
        key_file.write_text(_CACHED_SECRET, encoding="utf-8")
    return _CACHED_SECRET


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000)
    return f"{salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    if "$" not in stored_hash:
        return False
    salt, hex_dk = stored_hash.split("$", 1)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000)
    return hmac.compare_digest(dk.hex(), hex_dk)


def create_access_token(employee_id: uuid.UUID, role: UserRole, expires_minutes: int | None = None) -> str:
    ttl = expires_minutes if expires_minutes is not None else settings.auth_token_expire_minutes
    payload = {
        "sub": str(employee_id),
        "role": role.value,
        "exp": int((datetime.now(timezone.utc) + timedelta(minutes=ttl)).timestamp()),
    }
    raw = base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("utf-8")
    secret = _get_auth_secret()
    sig = hmac.new(secret.encode("utf-8"), raw.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{raw}.{sig}"


def decode_access_token(token: str) -> dict:
    try:
        raw, sig = token.split(".", 1)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token không hợp lệ.") from exc
    secret = _get_auth_secret()
    expected = hmac.new(secret.encode("utf-8"), raw.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Chữ ký token không hợp lệ.")
    payload = json.loads(base64.urlsafe_b64decode(raw.encode("utf-8")).decode("utf-8"))
    if payload.get("exp", 0) < int(datetime.now(timezone.utc).timestamp()):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token đã hết hạn.")
    return payload


def get_current_employee(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> Employee:
    if not creds:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Vui lòng đăng nhập.")
    payload = decode_access_token(creds.credentials)
    emp = db.get(Employee, uuid.UUID(payload["sub"]))
    if not emp or emp.status == EmploymentStatus.RESIGNED:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Tài khoản không hoạt động.")
    return emp


def get_effective_roles(emp: Employee) -> set[UserRole]:
    """Hợp nhất vai trò chính và danh sách đa vai trò (nếu có)."""
    roles = {emp.role}
    valid_vals = {r.value for r in UserRole}
    for raw in (emp.roles_json or []):
        if raw in valid_vals:
            roles.add(UserRole(raw))
    return roles


def get_ordered_role_values(emp: Employee) -> list[str]:
    eff = get_effective_roles(emp)
    order = [UserRole.EMPLOYEE, UserRole.MANAGER, UserRole.HR, UserRole.DIRECTOR, UserRole.ADMIN]
    return [r.value for r in order if r in eff]


def has_any_role(emp: Employee, *allowed: UserRole) -> bool:
    return bool(get_effective_roles(emp) & set(allowed))


def require_roles(*allowed: UserRole):
    def _checker(emp: Employee = Depends(get_current_employee)) -> Employee:
        if not has_any_role(emp, *allowed):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Không đủ quyền truy cập.")
        return emp

    return _checker
