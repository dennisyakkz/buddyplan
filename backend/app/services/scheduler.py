import logging
from datetime import date, timedelta

from apscheduler.schedulers.background import BackgroundScheduler

from app.database import SessionLocal
from app.services.ical_sync_service import sync_all_feeds

logger = logging.getLogger(__name__)
_scheduler: BackgroundScheduler | None = None

# In-process scheduler for single-container deployments. Not suitable for
# multi-instance HA without external job locking.


def start_scheduler() -> BackgroundScheduler:
    global _scheduler
    if _scheduler is not None:
        return _scheduler

    _scheduler = BackgroundScheduler(timezone="Europe/Amsterdam")

    def ical_job():
        db = SessionLocal()
        try:
            sync_all_feeds(db)
        except Exception:
            logger.exception("Scheduled iCal sync failed")
        finally:
            db.close()

    def afvalwijzer_job():
        from app.services.afvalwijzer_service import AfvalwijzerService

        db = SessionLocal()
        try:
            service = AfvalwijzerService(db)
            today = date.today()
            # Sunday at 2:00 AM → create tasks for the coming week (Mon–Sun)
            next_monday = today + timedelta(days=1)
            count = service.create_tasks_for_weeks([next_monday])
            logger.info("Afvalwijzer: %d taken aangemaakt voor week van %s", count, next_monday)
        except Exception:
            logger.exception("Afvalwijzer scheduled task creation failed")
        finally:
            db.close()

    def google_calendar_job():
        from app.services.google_sync_service import sync_all_google_calendars

        db = SessionLocal()
        try:
            sync_all_google_calendars(db)
        except Exception:
            logger.exception("Google Calendar sync failed")
        finally:
            db.close()

    # Poll every 5 minutes; each feed decides based on its own sync_interval_minutes.
    _scheduler.add_job(
        ical_job,
        "interval",
        minutes=5,
        id="ical_sync",
        replace_existing=True,
        max_instances=1,
    )

    # Sync Google Calendar feeds every 10 minutes.
    _scheduler.add_job(
        google_calendar_job,
        "interval",
        minutes=10,
        id="google_calendar_sync",
        replace_existing=True,
        max_instances=1,
    )

    # Every Sunday at 02:00 Europe/Amsterdam time create waste tasks for the coming week.
    _scheduler.add_job(
        afvalwijzer_job,
        "cron",
        day_of_week="sun",
        hour=2,
        minute=0,
        id="afvalwijzer_create_tasks",
        replace_existing=True,
        max_instances=1,
    )

    def ai_debug_purge_job():
        from app.services.ai_monitoring import purge_old_content

        db = SessionLocal()
        try:
            purge_old_content(db)
        except Exception:
            logger.exception("Removing old AI debug content failed")
        finally:
            db.close()

    # Remove AI debug content older than the retention period (REQ-BE-093), hourly so it never lingers a day.
    _scheduler.add_job(
        ai_debug_purge_job,
        "interval",
        hours=1,
        id="ai_debug_purge",
        replace_existing=True,
        max_instances=1,
    )

    def voice_data_purge_job():
        from app.services.voice import data as voice_data

        db = SessionLocal()
        try:
            count = voice_data.purge_expired(db)
            if count:
                logger.info("Voice data: %d expired recordings removed", count)
        except Exception:
            logger.exception("Removing expired voice data failed")
        finally:
            db.close()

    # REQ-BE-146: recordings past their retention period, checked hourly
    _scheduler.add_job(
        voice_data_purge_job,
        "interval",
        hours=1,
        id="voice_data_purge",
        replace_existing=True,
        max_instances=1,
    )

    def approval_midnight_job():
        from app.services.task_approval import complete_waiting_before_midnight

        db = SessionLocal()
        try:
            count = complete_waiting_before_midnight(db)
            if count:
                logger.info("Task approval: %d waiting tasks completed automatically", count)
        except Exception:
            logger.exception("Completing waiting tasks failed")
        finally:
            db.close()

    # REQ-BE-037: at midnight, and once at start-up to catch up a midnight the backend missed.
    _scheduler.add_job(
        approval_midnight_job,
        "cron",
        hour=0,
        minute=0,
        second=5,
        id="task_approval_midnight",
        replace_existing=True,
        max_instances=1,
        misfire_grace_time=3600,
    )
    _scheduler.add_job(
        approval_midnight_job,
        "date",
        id="task_approval_startup",
        replace_existing=True,
    )

    def guidance_job():
        from app.services import guidance

        db = SessionLocal()
        try:
            guidance.tick(db)
        except Exception:
            logger.exception("Task guidance tick failed")
        finally:
            db.close()

    def announcement_purge_job():
        from app.routers.guidance import purge_speech
        from app.services import guidance

        db = SessionLocal()
        try:
            guidance.purge_announcements(db)
            purge_speech(db)
        except Exception:
            logger.exception("Removing old announcements failed")
        finally:
            db.close()

    # REQ-BE-177 .. 184: timers, pauses, 'now', the follow-up chain and 'Om de beurt'
    _scheduler.add_job(guidance_job, "interval", seconds=30, id="task_guidance", replace_existing=True, max_instances=1)
    _scheduler.add_job(
        announcement_purge_job, "interval", hours=1, id="announcement_purge", replace_existing=True, max_instances=1
    )

    _scheduler.start()
    logger.info(
        "Scheduler started (iCal every 5 min, Google Calendar every 10 min, afvalwijzer every Sunday 02:00, "
        "AI debug cleanup hourly, waiting tasks at midnight)"
    )
    return _scheduler


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
