"""签发场次工时估偏的纯计算逻辑。

口径（与业务约定一一对应）：

* 只看复核员已签发（approve）且签发时带有工时估计的场次。
* 每场计时只取最高修订号；同号出现不同实测值视为缺测，同号同值取该值。
* 偏差 = 实测工时 − 签发时估计，正值为低估、负值为高估。
* 缺测用工时允许的最短/最长工时分别给出偏差上下界；区间一旦碰到零，
  该场（及向上汇总后的区间）不判定高估或低估。
* 各馆等权：先算馆内场均，再对场馆取平均。
"""
from collections import defaultdict

from src.business.profile import PROFILE

# 实测换场工时允许区间（分钟），缺测时用它构造偏差上下界。
_MEASURED = next(field for field in PROFILE["columns"] if field["key"] == "measured_min")
WORK_MIN = float(_MEASURED["min"])
WORK_MAX = float(_MEASURED["max"])

OBSERVED = "observed"
MISSING = "missing"
UNDER = "under"        # 实测 > 估计，低估了工时
OVER = "over"          # 实测 < 估计，高估了工时
UNRESOLVED = "unresolved"  # 偏差区间碰到零，不判方向


def _round(value):
    return round(float(value), 3)


def select_timing(records):
    """把一场的计时记录折叠成 (状态, 实测值或 None, 依据)。

    records 为该 sample_id 下的 (revision, measured_min) 序列。
    取最高修订号；同号异值算缺测，同号同值取该值。
    """
    if not records:
        return MISSING, None, {"reason": "未收到计时记录", "revision": None, "values": []}
    highest = max(revision for revision, _ in records)
    values = sorted({measured for revision, measured in records if revision == highest})
    basis = {"revision": highest, "values": values}
    if len(values) > 1:
        basis["reason"] = f"修订号 {highest} 存在不一致实测值，按缺测处理"
        return MISSING, None, basis
    basis["reason"] = f"取修订号 {highest} 的实测工时"
    return OBSERVED, values[0], basis


def session_bias(estimate, status, measured):
    """计算单场偏差（点值或上下界）及方向。"""
    if status == OBSERVED:
        point = _round(measured - estimate)
        direction = UNDER if point > 0 else OVER if point < 0 else UNRESOLVED
        return {
            "status": OBSERVED,
            "estimate_minutes": estimate,
            "measured_minutes": measured,
            "bias_minutes": point,
            "bias_lower": point,
            "bias_upper": point,
            "direction": direction,
        }
    lower = _round(WORK_MIN - estimate)
    upper = _round(WORK_MAX - estimate)
    direction = UNDER if lower > 0 else OVER if upper < 0 else UNRESOLVED
    return {
        "status": MISSING,
        "estimate_minutes": estimate,
        "measured_minutes": None,
        "bias_minutes": None,
        "bias_lower": lower,
        "bias_upper": upper,
        "direction": direction,
    }


def _average_interval(intervals):
    """等权平均若干 [下界, 上界] 区间。"""
    return _round(sum(lo for lo, _ in intervals) / len(intervals)), _round(
        sum(hi for _, hi in intervals) / len(intervals)
    )


def _direction(lo, hi):
    if lo > 0:
        return UNDER
    if hi < 0:
        return OVER
    return UNRESOLVED


def build_bias_report(signed_sessions, timing_rows):
    """组装估偏复盘报告。

    signed_sessions: [{sample_id, venue, estimated_minutes, run_id, review_id, signed_at}]
        仅包含已签发且带工时估计的场次。
    timing_rows: [{sample_id, revision, measured_min, source, actor, created_at, ...}]
        计时台账的完整快照（含补录）。
    """
    ledger = defaultdict(list)
    for row in timing_rows:
        ledger[row["sample_id"]].append((int(row["revision"]), float(row["measured_min"])))

    sessions = []
    by_venue = defaultdict(list)
    for item in signed_sessions:
        status, measured, basis = select_timing(ledger.get(item["sample_id"], []))
        bias = session_bias(float(item["estimated_minutes"]), status, measured)
        session = {
            "sample_id": item["sample_id"],
            "venue": item["venue"],
            "run_id": item["run_id"],
            "review_id": item["review_id"],
            "signed_at": item["signed_at"],
            "source_records": len(ledger.get(item["sample_id"], [])),
            "timing_basis": basis,
            **bias,
        }
        sessions.append(session)
        by_venue[item["venue"]].append(session)

    venues = []
    for venue in sorted(by_venue):
        rows = by_venue[venue]
        lo, hi = _average_interval([(row["bias_lower"], row["bias_upper"]) for row in rows])
        point_rows = [row["bias_minutes"] for row in rows if row["status"] == OBSERVED]
        venues.append({
            "venue": venue,
            "session_total": len(rows),
            "observed_total": len(point_rows),
            "missing_total": len(rows) - len(point_rows),
            "bias_minutes": _round(sum(point_rows) / len(point_rows)) if point_rows else None,
            "bias_lower": lo,
            "bias_upper": hi,
            "direction": _direction(lo, hi),
            "sessions": sorted(rows, key=lambda row: row["sample_id"]),
        })

    if venues:
        overall_lo, overall_hi = _average_interval([(v["bias_lower"], v["bias_upper"]) for v in venues])
        point_venues = [v["bias_minutes"] for v in venues if v["bias_minutes"] is not None]
        overall = {
            "venue_total": len(venues),
            "session_total": len(sessions),
            "observed_total": sum(v["observed_total"] for v in venues),
            "missing_total": sum(v["missing_total"] for v in venues),
            "venues_with_observed": len(point_venues),
            "bias_minutes": _round(sum(point_venues) / len(point_venues)) if point_venues else None,
            "bias_lower": overall_lo,
            "bias_upper": overall_hi,
            "direction": _direction(overall_lo, overall_hi),
        }
    else:
        overall = {
            "venue_total": 0, "session_total": 0, "observed_total": 0,
            "missing_total": 0, "venues_with_observed": 0,
            "bias_minutes": None, "bias_lower": None, "bias_upper": None,
            "direction": UNRESOLVED,
        }

    sessions.sort(key=lambda row: (row["venue"], row["sample_id"]))
    return {
        "summary": _summary(overall),
        "overall": overall,
        "venues": venues,
        "sessions": sessions,
        "bounds": {"work_minutes_min": WORK_MIN, "work_minutes_max": WORK_MAX},
        "notes": [
            "偏差为实测工时减签发时估计：正值表示低估，负值表示高估。",
            "每场计时取最高修订号；同号异值按缺测处理，缺测用允许工时区间给出偏差上下界。",
            "偏差区间包含零时不判定高估或低估；汇总按各馆等权（先馆内场均，再跨馆平均）。",
        ],
    }


def _summary(overall):
    if overall["session_total"] == 0:
        return "暂无可复盘的已签发带工时估计场次。"
    direction = {UNDER: "整体倾向低估", OVER: "整体倾向高估", UNRESOLVED: "整体方向未定"}[overall["direction"]]
    point = overall["bias_minutes"]
    point_text = f"，实测点值场均偏差 {point:g} 分钟" if point is not None else ""
    return (
        f"{overall['venue_total']} 个馆、{overall['session_total']} 个已签发场次"
        f"（缺测 {overall['missing_total']} 场），偏差区间 "
        f"[{overall['bias_lower']:g}, {overall['bias_upper']:g}] 分钟，{direction}{point_text}。"
    )


def timing_digest(timing_rows):
    """计时依据快照的内容指纹，用于核对一次性切换前后的依据。"""
    import hashlib
    import json

    payload = [
        {
            "sample_id": row["sample_id"],
            "revision": int(row["revision"]),
            "measured_min": float(row["measured_min"]),
        }
        for row in timing_rows
    ]
    payload.sort(key=lambda item: (item["sample_id"], item["revision"], item["measured_min"]))
    blob = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()
