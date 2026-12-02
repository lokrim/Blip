from datetime import timedelta
from itertools import groupby
from operator import itemgetter
from zoneinfo import ZoneInfo

DISPLAY_TIME_ZONE = ZoneInfo("Asia/Kolkata")
UPTIME_WINDOW = timedelta(hours=24)
STALE_AFTER = timedelta(minutes=45)
CHECK_INTERVAL = timedelta(minutes=15)
FAILURE_REASONS = {
    "dns": "DNS lookup failed",
    "connection": "Connection failed or destination blocked",
    "timeout": "Request timed out",
    "certificate": "TLS certificate validation failed",
}


def chart_points(history):
    points = []
    previous = None
    for check in history:
        timestamp = check["checked_at"]
        if previous is not None and timestamp - previous >= 2 * CHECK_INTERVAL:
            gap = previous + CHECK_INTERVAL
            points.append({"x": int(gap.timestamp() * 1000), "y": None})
        points.append(
            {
                "x": int(timestamp.timestamp() * 1000),
                "y": None if check["status"] == "DOWN" else check["latency_ms"],
            }
        )
        previous = timestamp
    return points


def dashboard_sites(store, now):
    since = now - UPTIME_WINDOW
    sites = []
    for site_id, rows in groupby(
        store.dashboard_rows(since, now), key=itemgetter("id")
    ):
        checks = list(rows)
        latest = checks[-1]
        checked_at = latest["checked_at"]
        recent = [
            check
            for check in checks
            if check["checked_at"] and check["checked_at"] >= since
        ]
        successes = sum(check["status"] in {"UP", "SLOW"} for check in recent)
        http_status = latest["http_status"]
        category = latest["error_category"]
        reason = FAILURE_REASONS.get(category)
        if category == "http_status":
            reason = f"HTTP {http_status}"
        elif reason and http_status is not None:
            reason = f"{reason} after HTTP {http_status}"
        failure = None
        if latest["status"] == "DOWN":
            failure = {
                "http_status": http_status,
                "error_category": category,
                "latency_ms": latest["latency_ms"],
                "retry_outcome": latest["retry_outcome"],
            }
        sites.append(
            {
                "id": site_id,
                "url": latest["url"],
                "status": latest["status"] or "Pending",
                "checked_at": checked_at.astimezone(DISPLAY_TIME_ZONE)
                if checked_at
                else None,
                "stale": checked_at is not None and now - checked_at >= STALE_AFTER,
                "uptime": f"{100 * successes / len(recent):.2f}%" if recent else None,
                "reason": reason,
                "run_id": latest["run_id"],
                "failure": failure,
                "points": chart_points(recent),
                "has_success": successes > 0,
            }
        )
    return sites
