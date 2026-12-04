import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy import select, text

from app.core.database import SessionLocal
from app.core.enums import EmploymentStatus
from app.models import Employee, StrangerAlert
from app.services import leave_service, policy_service, reconciliation_service

logger = logging.getLogger(__name__)
scheduler = BackgroundScheduler(timezone="Asia/Ho_Chi_Minh")


def _run_with_advisory_lock(lock_id: int, fn) -> None:
    """Chạy scheduler job an toàn đa worker với PostgreSQL advisory lock (fallback trên SQLite)."""
    db = SessionLocal()
    acquired = False
    is_pg = False
    try:
        bind = db.get_bind()
        is_pg = bind is not None and bind.dialect.name == "postgresql"
        if is_pg:
            acquired = bool(db.execute(text("SELECT pg_try_advisory_lock(:lid)"), {"lid": lock_id}).scalar())
            if not acquired:
                return
        fn(db)
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Error in scheduler job lock_id=%s", lock_id)
    finally:
        if is_pg and acquired:
            try:
                db.execute(text("SELECT pg_advisory_unlock(:lid)"), {"lid": lock_id})
            except Exception:
                pass
        db.close()


def job_process_overdue_approvals() -> None:
    def _run(db):
        res = leave_service.process_overdue_approval_tasks(db)
        if res["reminded"] or res["escalated"]:
            logger.info("Overdue approval job: %s", res)

    _run_with_advisory_lock(10001, _run)


def job_purge_expired_strangers() -> None:
    """Tự động xóa ảnh người lạ / nghi giả mạo đã quá hạn N ngày (Luồng 2)."""
    def _run(db):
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

    _run_with_advisory_lock(10002, _run)


def job_daily_reconciliation() -> None:
    """Chạy đối chiếu tự động chỉ cho các ca đã kết thúc hoàn toàn (tránh chốt sai ca đêm lúc 23:30)."""
    def _run(db):
        now = datetime.now(timezone.utc)
        today = now.astimezone().date()
        yesterday = today - timedelta(days=1)
        emps = db.scalars(select(Employee).where(Employee.status == EmploymentStatus.ACTIVE)).all()
        for emp in emps:
            for wd in (yesterday, today):
                try:
                    reconciliation_service.reconcile_shift(db, employee_id=emp.id, work_date=wd, now=now, only_completed=True)
                except Exception:
                    continue

    _run_with_advisory_lock(10003, _run)


def start_scheduler() -> None:
    if scheduler.running:
        return
    db = SessionLocal()
    try:
        overdue_m = policy_service.get_int(db, "overdue_scan_interval_minutes")
        rec_time = policy_service.get_str(db, "daily_reconciliation_time")
        rec_h, rec_m = [int(x) for x in rec_time.split(":")]
    except Exception:
        overdue_m, rec_h, rec_m = 15, 23, 30
    finally:
        db.close()

    scheduler.add_job(job_process_overdue_approvals, "interval", minutes=overdue_m, id="overdue_approvals", replace_existing=True)
    scheduler.add_job(job_purge_expired_strangers, "interval", hours=6, id="purge_strangers", replace_existing=True)
    scheduler.add_job(job_daily_reconciliation, "cron", hour=rec_h, minute=rec_m, id="daily_reconciliation_cron", replace_existing=True)
    scheduler.add_job(job_daily_reconciliation, "interval", hours=2, id="daily_reconciliation_sweep", replace_existing=True)
    scheduler.start()


def reload_scheduler_policies() -> None:
    """Cập nhật lại chu kỳ/giờ chạy cron ngay khi Admin đổi tham số Quy chế."""
    if not scheduler.running:
        return
    try:
        db = SessionLocal()
        try:
            overdue_m = policy_service.get_int(db, "overdue_scan_interval_minutes")
            rec_time = policy_service.get_str(db, "daily_reconciliation_time")
            rec_h, rec_m = [int(x) for x in rec_time.split(":")]
        finally:
            db.close()
        scheduler.add_job(job_process_overdue_approvals, "interval", minutes=overdue_m, id="overdue_approvals", replace_existing=True)
        scheduler.add_job(job_daily_reconciliation, "cron", hour=rec_h, minute=rec_m, id="daily_reconciliation_cron", replace_existing=True)
    except Exception as e:
        logger.warning("reload_scheduler_policies skipped: %s", e)


def stop_scheduler() -> None:
    if scheduler.running:
        scheduler.shutdown(wait=False)
