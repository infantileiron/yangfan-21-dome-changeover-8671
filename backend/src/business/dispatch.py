from math import ceil


def hhmm(minute):
    value = int(minute)
    hour, minute = divmod(value, 60)
    return f"{hour:02}:{minute:02}"


def plan_venue(row, estimate, gap, buffer_min):
    access = int(row["access_minute"])
    opens = int(row["doors_minute"])
    available = opens - access
    needed = ceil(estimate + buffer_min) if estimate is not None else None
    slack = available - needed if needed is not None else None
    if needed is None:
        action = "先现场计时"
    elif slack < 0:
        action = "协商提早进场"
    else:
        action = "按窗口排班"
    latest = opens - needed if needed is not None else None
    return {
        "sample_id": row["sample_id"], "venue": row["venue"],
        "access_at": hhmm(access), "doors_at": hhmm(opens),
        "window_minutes": available,
        "estimated_minutes": round(estimate, 2) if estimate is not None else None,
        "required_minutes": needed, "slack_minutes": slack,
        "latest_setup_at": hhmm(latest) if latest is not None and latest >= 0 else None,
        "coverage_gap": gap or None, "decision": action,
    }


def dispatch_board(rows):
    buckets = {
        "measure_first": "先现场计时",
        "request_earlier_access": "协商提早进场",
        "ready_to_schedule": "按窗口排班",
    }
    rows = sorted(rows, key=lambda row: (row["doors_at"], row["venue"], row["sample_id"]))
    return {
        "rows": rows,
        "assignments": {
            code: [row["sample_id"] for row in rows if row["decision"] == label]
            for code, label in buckets.items()
        },
        "advance_access_minutes": {
            row["sample_id"]: -row["slack_minutes"] for row in rows if row["decision"] == "协商提早进场"
        },
    }
