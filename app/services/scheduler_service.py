import logging
from datetime import date, datetime, timezone
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy import select

from app.core.database import SessionLocal
from app.core.enums import EmploymentStatus
from app.models import Employee, StrangerAlert
from app.services import leave_service, reconciliation_service

logger = logging.getLogger(__name__)
scheduler = BackgroundScheduler(timezone="Asia/Ho_Chi_Minh")


def job_process_overdue_approvals() -> None:
    db = SessionLocal()
    try:
        res = leave_service.process_overdue_approval_tasks(db)
        db.commit()
        if res["reminded"] or res["escalated"]:
            logger.info("Overdue approval job: %s", res)
    except Exception:
        db.rollback()
        logger.exception("Error in job_process_overdue_approvals")
    finally:
        db.close()


def job_purge_expired_strangers() -> None:
    """Tự động xóa ảnh người lạ / nghi giả mạo đã quá hạn N ngày (Luồng 2)."""
    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        rows = db.scalars(
            select(StrangerAlert).where(StrangerAlert.purged_at.is_(None), StrangerAlert.purge_at <= now)
        ).all()
        for alert in rows:
            if alert.snapshot_path:
                p = Path(alert.snapshot_path)
                if p.exists():
                    p.unlink(missing_ok=True)
            alert.purged_at = now
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Error in job_purge_expired_strangers")
    finally:
        db.close()


def job_daily_reconciliation() -> None:
    """Chạy đối chiếu tự động cho toàn bộ nhân viên active vào cuối ngày."""
    db = SessionLocal()
    try:
        today = date.today()
        emps = db.scalars(select(Employee).where(Employee.status == EmploymentStatus.ACTIVE)).all()
        for emp in emps:
            try:
                reconciliation_service.reconcile_shift(db, employee_id=emp.id, work_date=today)
            except Exception:
                continue
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Error in job_daily_reconciliation")
    finally:
        db.close()


def start_scheduler() -> None:
    if scheduler.running:
        return
    scheduler.add_job(job_process_overdue_approvals, "interval", minutes=15, id="overdue_approvals", replace_existing=True)
    scheduler.add_job(job_purge_expired_strangers, "interval", hours=6, id="purge_strangers", replace_existing=True)
    scheduler.add_job(job_daily_reconciliation, "cron", hour=23, minute=30, id="daily_reconciliation", replace_existing=True)
    scheduler.start()


def stop_scheduler() -> None:
    if scheduler.running:
        scheduler.shutdown(wait=False)
