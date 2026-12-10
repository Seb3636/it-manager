import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select

from .db import session
from .models import Job
from .services import lego, monitor
from .services.alerts import evaluate_certs

log = logging.getLogger("itm.scheduler")
scheduler = AsyncIOScheduler(timezone="Europe/Berlin", job_defaults={"coalesce": True, "max_instances": 1,
                                                                        "misfire_grace_time": 300})


def job_key(job_id: int) -> str:
    return f"job-{job_id}"


def sync_job(job: Job):
    key = job_key(job.id)
    if scheduler.get_job(key):
        scheduler.remove_job(key)
    if job.enabled and (job.trigger or "cron") == "cron":
        from .services.runner import run_job
        scheduler.add_job(run_job, CronTrigger.from_crontab(job.cron, timezone="Europe/Berlin"),
                          args=[job.id], id=key, name=job.name)


def remove_job(job_id: int):
    if scheduler.get_job(job_key(job_id)):
        scheduler.remove_job(job_key(job_id))


def next_run(job_id: int):
    j = scheduler.get_job(job_key(job_id))
    return j.next_run_time if j else None


def start():
    scheduler.add_job(monitor.poll_all_ssh, "interval", seconds=monitor.SSH_INTERVAL, id="ssh-poll")
    scheduler.add_job(monitor.check_agent_timeouts, "interval", seconds=20, id="agent-timeout")
    scheduler.add_job(monitor.prune_metrics, "cron", hour=4, minute=10, id="prune")
    scheduler.add_job(lego.renew_due, "cron", hour="3,15", minute=17, id="cert-renew")
    scheduler.add_job(evaluate_certs, "interval", hours=1, id="cert-alerts")
    from .services import network
    scheduler.add_job(network.poll_due, "interval", seconds=15, id="netdev-poll")
    scheduler.add_job(network.prune_metrics, "cron", hour=4, minute=20, id="netdev-prune")
    from .services import mail
    scheduler.add_job(mail.send_reminders, "interval", minutes=10, id="mail-reminders")
    scheduler.add_job(mail.send_digests, "interval", minutes=1, id="mail-digests", max_instances=1, coalesce=True)
    scheduler.add_job(mail.prune_log, "cron", hour=4, minute=30, id="mail-log-prune")
    from .services.runner import online_sweep
    scheduler.add_job(online_sweep, "interval", seconds=20, id="online-jobs")
    from .services import checks
    scheduler.add_job(checks.run_due, "interval", seconds=15, id="host-checks")
    scheduler.add_job(checks.cool_triggers, "interval", seconds=60, id="trigger-cooldown")
    from .services import webproxy
    scheduler.add_job(webproxy.sweep, "interval", minutes=5, id="webproxy-sweep")
    from .services import vbrowser
    scheduler.add_job(vbrowser.sweep, "interval", minutes=2, id="vbrowser-sweep")
    from .services import backuplog
    scheduler.add_job(backuplog.check_all, "interval", minutes=15, id="backuplog")
    from .services import webscan
    scheduler.add_job(webscan.scan_due, "interval", minutes=30, id="webscan")

    from .services import breachwatch
    scheduler.add_job(breachwatch.check_due, "interval", hours=6, id="breachwatch", max_instances=1, coalesce=True)
    from .services import hyperv
    scheduler.add_job(hyperv.poll_all, "interval", seconds=20, id="hyperv-poll", max_instances=1, coalesce=True)
    from .services import veeam
    scheduler.add_job(veeam.poll_all, "interval", seconds=60, id="veeam-poll", max_instances=1, coalesce=True)
    from datetime import datetime, timedelta
    from .services import update
    scheduler.add_job(update.poll, "interval", hours=1, id="update-check", max_instances=1, coalesce=True,
                      next_run_time=datetime.now() + timedelta(seconds=45))
    scheduler.add_job(checks.prune, "cron", hour=4, minute=40, id="host-checks-prune")
    with session() as db:
        from .models import BackupJob
        for bj in db.scalars(select(BackupJob)).all():
            try:
                sync_backup_job(bj)
            except Exception as e:  # noqa: BLE001
                log.error("Backup-Job %s konnte nicht geplant werden: %s", bj.name, e)
        for job in db.scalars(select(Job)).all():
            try:
                sync_job(job)
            except Exception as e:  # noqa: BLE001
                log.error("Job %s konnte nicht geplant werden: %s", job.name, e)
    scheduler.start()


# ------------------------------------------------------------------ backup jobs
def _bkey(job_id: int) -> str:
    return f"backup-{job_id}"


def sync_backup_job(job):
    from .services.backup import run_job as run_backup
    if scheduler.get_job(_bkey(job.id)):
        scheduler.remove_job(_bkey(job.id))
    if job.enabled and job.cron:
        scheduler.add_job(run_backup, CronTrigger.from_crontab(job.cron, timezone="Europe/Berlin"),
                          args=[job.id], id=_bkey(job.id), name=f"Backup {job.name}")


def remove_backup_job(job_id: int):
    if scheduler.get_job(_bkey(job_id)):
        scheduler.remove_job(_bkey(job_id))


def next_run_backup(job_id: int):
    j = scheduler.get_job(_bkey(job_id))
    return j.next_run_time if j else None
