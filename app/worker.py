import logging
import os

from celery import Celery
from kombu.exceptions import OperationalError

from .config import setting
from .ingestion import run_job, runnable_jobs
from .store import database

celery = Celery("repolens", broker=os.getenv("REDIS_URL"))
celery.conf.update(
    task_ignore_result=True,
    worker_prefetch_multiplier=1,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    task_soft_time_limit=940,
    task_time_limit=970,
    broker_transport_options={"visibility_timeout": 1200, "socket_connect_timeout": 3, "socket_timeout": 3},
    beat_schedule={"recover-ingestion": {"task": "repolens.recover", "schedule": 60.0}},
)


@celery.task(name="repolens.ingest")
def ingest(job_id):
    run_job(job_id)


def dispatch(job_id):
    setting("REDIS_URL")
    try:
        ingest.apply_async(args=[job_id], retry=False)
    except (OperationalError, OSError):
        # The committed job is the outbox. Beat redelivers when the broker recovers.
        logging.getLogger(__name__).warning("Ingestion dispatch deferred for job %s", job_id)


@celery.task(name="repolens.recover")
def recover():
    for job in database().analysis_jobs.find(runnable_jobs(), {"_id": 1}).sort("updated_at", 1).limit(500):
        dispatch(job["_id"])
