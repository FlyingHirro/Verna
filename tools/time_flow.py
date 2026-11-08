import time
import threading
from tools import execution_control
from datetime import datetime
from zoneinfo import ZoneInfo
from tools.toolkit_support import schema, prop, result

SCHEMA = schema("time_flow", "Current date, time and weekday in an IANA timezone, or sleep for N seconds (maximum 60).", {
    "action": prop(enum=["now", "sleep"]), "timezone": prop(description="Default local timezone; example America/Cuiaba"),
    "seconds": prop("number", minimum=0, maximum=60),
}, ["action"])


def run(args):
    if args["action"] == "now":
        now = datetime.now(ZoneInfo(args["timezone"])) if args.get("timezone") else datetime.now().astimezone()
        return result({"datetime": now.isoformat(), "weekday": now.strftime("%A"), "timezone": str(now.tzinfo)})
    if args["action"] == "sleep":
        seconds = float(args["seconds"])
        if not 0 <= seconds <= 60:
            raise ValueError("seconds must be between 0 and 60")
        start = time.monotonic()
        execution_control.wait(threading.Event(), seconds)
        return result({"slept_seconds": time.monotonic() - start})
    raise ValueError("unknown action")
