"""Scheduled daily recap generation.

Runs as a background thread, checks once per minute if it's time
to generate recaps for the previous day.
"""

import logging
import os
import random
import string
import threading
from datetime import date, datetime, timedelta

from frigate.config import FrigateConfig
from frigate.const import CONFIG_DIR
from frigate.recap.recap import RecapGenerator

logger = logging.getLogger(__name__)


class RecapScheduler(threading.Thread):
    """Triggers daily recap generation at the configured time."""

    def __init__(
        self,
        config: FrigateConfig,
        stop_event=None,
        state_path: str = f"{CONFIG_DIR}/.recap_last_run",
    ):
        super().__init__(daemon=True, name="recap_scheduler")
        self.config = config
        self.stop_event = stop_event or threading.Event()
        self.state_path = state_path
        self._last_run_date = self._load_last_run()

    def _load_last_run(self):
        # remembered on disk so a restart after the scheduled time does not
        # generate the same day's recaps again
        try:
            with open(self.state_path) as f:
                return date.fromisoformat(f.read().strip())
        except (OSError, ValueError):
            return None

    def _save_last_run(self, day) -> None:
        try:
            tmp = self.state_path + ".tmp"
            with open(tmp, "w") as f:
                f.write(day.isoformat())
            os.replace(tmp, self.state_path)
        except OSError as e:
            logger.warning("recap: could not save last run date: %s", e)

    def run(self):
        recap_cfg = self.config.recap
        if not recap_cfg.enabled or not recap_cfg.auto_generate:
            logger.info("recap scheduler not enabled, exiting")
            return

        hour, minute = (int(x) for x in recap_cfg.schedule_time.split(":"))
        logger.info(
            "recap scheduler started, will run daily at %02d:%02d", hour, minute
        )

        while not self.stop_event.is_set():
            now = datetime.now()
            today = now.date()

            # run once per day once the scheduled time has passed; comparing
            # with >= means a slow loop or a restart later in the day cannot
            # skip the exact minute
            if (now.hour, now.minute) >= (hour, minute) and self._last_run_date != today:
                self._last_run_date = today
                self._save_last_run(today)
                self._generate_all()

            # wait until next minute, wake early on shutdown
            self.stop_event.wait(60)

    def _generate_all(self):
        recap_cfg = self.config.recap
        yesterday = datetime.now() - timedelta(days=1)
        start = yesterday.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=1)

        # figure out which cameras to process
        camera_names = (
            list(recap_cfg.cameras)
            if recap_cfg.cameras
            else list(self.config.cameras.keys())
        )

        logger.info(
            "auto-generating recaps for %d cameras (%s)",
            len(camera_names),
            start.strftime("%Y-%m-%d"),
        )

        for camera in camera_names:
            if camera not in self.config.cameras:
                logger.warning("recap: camera %s not found, skipping", camera)
                continue

            export_id = (
                f"{camera}_recap_"
                f"{''.join(random.choices(string.ascii_lowercase + string.digits, k=6))}"
            )

            generator = RecapGenerator(
                config=self.config,
                export_id=export_id,
                camera=camera,
                start_time=start.timestamp(),
                end_time=end.timestamp(),
                label=recap_cfg.default_label,
            )
            generator.start()

            logger.info("recap started for %s (export_id=%s)", camera, export_id)
