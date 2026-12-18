"""Celery task for Atlassian Personal Data Reporting (``app.integrations.jira_reporting``).

Runs hourly on the ``default`` queue. Each stored Jira account ID is reported at most
once per 7-day cycle, so most runs send nothing. A run that is rate limited or fails
marks nothing as reported, and the next hourly run tries again.
"""

from __future__ import annotations

import logging
import os
from dataclasses import asdict

from app.config import get_settings
from app.db.engine import create_app_engine
from app.integrations.jira_reporting import JiraAccountReporter
from app.integrations.service import IntegrationService
from app.logging_setup import configure_logging
from app.tasks.worker import celery_app

logger = logging.getLogger("eaios.tasks.integrations")

# One connection holds the run's advisory lock for the whole run (so two workers never
# report at once); the run's own transactions need a second one. With one connection
# every run timed out waiting for the pool (found live on 18 Dec 2026, after deploy).
POOL_SIZE = 2


@celery_app.task(name="app.tasks.integrations.report_jira_accounts")  # type: ignore[misc]
def report_jira_accounts() -> dict[str, int | bool]:
    configure_logging()
    settings = get_settings()
    engine = create_app_engine(os.environ["DATABASE_URL"], pool_size=POOL_SIZE)
    try:
        outcome = JiraAccountReporter(IntegrationService(engine, settings)).run()
    finally:
        engine.dispose()
    result = asdict(outcome)
    logger.info("jira_account_report", extra=result)
    return result
