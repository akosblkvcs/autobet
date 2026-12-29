"""Service wiring: one event loop running the control plane and the pipeline."""

import asyncio
import signal
from functools import partial

import structlog
import uvicorn

from autobet.bookmaker import Bookmaker
from autobet.config import Settings
from autobet.parser import build_claude, build_vocabulary, parse_tip, read_leg
from autobet.pipeline import PipelineState, run_pipeline
from autobet.policy import Integrations
from autobet.storage import Store
from autobet.telegram import Telegram
from autobet.web import build_app

log = structlog.get_logger(__name__)


class _ManagedServer(uvicorn.Server):
    """A uvicorn server whose signals are owned by the service loop."""

    def install_signal_handlers(self) -> None:
        """Do nothing; :func:`run_service` handles SIGINT/SIGTERM centrally."""


def _stopping() -> asyncio.Event:
    """Create an event that is set when the service should stop."""
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()

    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    return stop


async def _report_setup(settings: Settings, store: Store, missing: list[str]) -> None:
    """Warn when sign-in is off or integrations are missing."""
    if not settings.auth_required:
        admin = await store.users.development_admin()
        log.warning("auth_disabled", acting_as=admin.email)

    if missing:
        log.warning(
            "integrations_missing",
            keys=missing,
            fix=f"set them at http://{settings.http_host}:{settings.http_port}"
            "/admin/settings, then restart",
        )


async def _start_telegram(telegram: Telegram, store: Store) -> None:
    """Connect to Telegram and record the chats it watches."""
    await telegram.start()

    for chat_id, title in telegram.watched.items():
        await store.channels.save(chat_id, title)

    log.info("service_configured", channels=telegram.channels)


async def run_service(settings: Settings) -> None:
    """Run the Telegram client, the bet placer and the control plane."""
    store = await Store.connect(settings.database_url, settings.encryption_key)
    integrations = await store.config.integrations()
    missing = [name for name in Integrations.model_fields if not getattr(integrations, name)]
    await _report_setup(settings, store, missing)

    state = PipelineState()
    telegram = None if missing else Telegram(settings, integrations, store)
    claude = None if missing else build_claude(integrations.claude_api_key)
    vocabulary = build_vocabulary(settings)

    if telegram is not None and not vocabulary:
        log.warning(
            "vocabulary_missing",
            path=str(settings.market_families),
            fix="make index && make markets",
        )

    if telegram is not None:
        await _start_telegram(telegram, store)

    server = _ManagedServer(
        uvicorn.Config(
            build_app(settings, store, state, telegram),
            host=settings.http_host,
            port=settings.http_port,
            log_config=None,
            access_log=False,
        )
    )

    stop = _stopping()

    http = asyncio.create_task(server.serve(), name="http")
    running = [http]

    if telegram is not None and claude is not None:
        parse = partial(parse_tip, claude=claude, vocabulary=vocabulary)
        bookmaker = Bookmaker(store, partial(read_leg, claude=claude))
        running.append(
            asyncio.create_task(
                run_pipeline(telegram.messages(), store, state, bookmaker, parse),
                name="pipeline",
            )
        )

    def report(task: asyncio.Task[None]) -> None:
        """Report a task's failure and stop the service if it failed."""
        if not task.cancelled() and task.exception() is not None:
            log.error("task_failed", task=task.get_name(), exc_info=task.exception())

        stop.set()

    for task in running:
        task.add_done_callback(report)

    log.info("service_started", http=f"http://{settings.http_host}:{settings.http_port}")

    # Wait for a signal to stop the service, or for one of the tasks to end.
    await stop.wait()

    log.info("service_stopping")

    # The server is asked to stop, and finishes the requests it already has.
    server.should_exit = True

    for task in running[1:]:
        task.cancel()

    await asyncio.gather(*running, return_exceptions=True)

    if telegram is not None:
        await telegram.stop()

    if claude is not None:
        await claude.close()

    await store.close()

    log.info("service_stopped", processed=state.processed)
