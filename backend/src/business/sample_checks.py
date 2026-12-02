from collections import Counter

CATEGORY_FIELDS = {
    "canopy": "穹顶包件",
    "entry": "入口形式",
    "floor": "地面铺设",
}
QUANTITIES = {"carry_m": "搬运距离", "crew": "布场人数"}


def split_observations(rows):
    groups = {"训练": [], "留出": [], "待排": []}
    venues = set()
    for row in rows:
        sample_id = row["sample_id"]
        if any(row[key] != int(row[key]) for key in ("crew", "access_minute", "doors_minute")):
            raise ValueError(f"{sample_id} 的布场人数、进场分钟和开馆分钟须为整数。")
        if row["doors_minute"] <= row["access_minute"]:
            raise ValueError(f"{sample_id} 的开馆时间须晚于可进场时间。")
        pending = row["split"] == "待排"
        if pending != (row["measured_min"] is None):
            raise ValueError(f"{sample_id} 只有待排场次可以留空实测换场分钟，待排记录不得填实测。")
        if pending:
            key = (row["venue"], row["doors_minute"])
            if key in venues:
                raise ValueError(f"{sample_id} 重复登记同一场馆的开馆时段。")
            venues.add(key)
        groups[row["split"]].append(row)
    training, holdout, candidates = groups.values()
    if len(training) < 24 or len(holdout) < 8 or not candidates:
        raise ValueError("至少需要 24 条训练记录、8 条留出记录和 1 个待排场次。")
    for key, label in CATEGORY_FIELDS.items():
        counts = Counter(row[key] for row in training)
        if len(counts) > 24:
            raise ValueError(f"训练集的{label}最多支持 24 个类别，请先统一包件台账。")
        if min(counts.values()) < 2:
            raise ValueError(f"训练集的{label}每个类别至少需要 2 次独立计时。")
    return training, holdout, candidates
