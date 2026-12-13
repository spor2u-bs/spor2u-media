"""Gate for daily.yml: only run the pipeline once, within the 05:00-06:59
Sydney window. The workflow's cron fires twice (0 19 and 0 20 UTC) to cover
the AEST/AEDT shift across the year -- this makes sure only one of those
two firings, whichever lands inside the window, actually runs the pipeline.
"""

from agents import pipeline
from agents.common import DATA_DIR, get_logger, load_json, now_sydney, save_json, today_str

log = get_logger("run_daily")

QUEUE_PATH = DATA_DIR / "queue.json"


def main() -> None:
    now = now_sydney()
    if not (5 <= now.hour < 7):
        log.info("Sydney time is %s, outside the 05:00-06:59 window -- skipping", now.strftime("%H:%M"))
        return

    queue_data = load_json(QUEUE_PATH, {})
    if queue_data.get("pipeline_ran_date") == today_str():
        log.info("Pipeline already ran today (%s) -- skipping", today_str())
        return

    pipeline.run(until="approve")

    queue_data = load_json(QUEUE_PATH, {})
    queue_data["pipeline_ran_date"] = today_str()
    save_json(QUEUE_PATH, queue_data)


if __name__ == "__main__":
    main()
