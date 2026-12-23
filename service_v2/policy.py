from datetime import time
from zoneinfo import ZoneInfo

TIMEZONE = ZoneInfo("Asia/Tehran")
SCHEDULE = (
    (time(7, 0), "robotics_industry"),
    (time(9, 0), "aerospace"),
    (time(11, 0), "industrial_ai"),
)


def recover_status(status):
    # A process restart cannot know whether Telegram accepted an in-flight send.
    return "publish_uncertain" if status == "publishing" else status


def callback_action(data):
    action, separator, article_id = (data or "").partition(":")
    if not separator or action not in {"approve", "reject"} or not article_id:
        return None
    return action, article_id
