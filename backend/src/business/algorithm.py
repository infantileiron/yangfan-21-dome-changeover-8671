from .dispatch import dispatch_board, plan_venue
from .fitting import ChangeoverModel
from .sample_checks import split_observations


def analyze(rows, parameter):
    training, holdout, candidates = split_observations(rows)
    model = ChangeoverModel(training)
    metrics = model.evaluate(holdout)
    gaps = {row["sample_id"]: model.coverage_gap(row) for row in candidates}
    supported = [row for row in candidates if not gaps[row["sample_id"]]]
    predictions = dict(zip((row["sample_id"] for row in supported), model.predict(supported)))
    proposed = [
        plan_venue(row, predictions.get(row["sample_id"]), gaps[row["sample_id"]], parameter)
        for row in candidates
    ]
    board = dispatch_board(proposed)
    rejected = len(board["assignments"]["measure_first"])
    tight = len(board["assignments"]["request_earlier_access"])
    metrics.extend([
        {"label": f"训练集{label}类别数", "value": count}
        for label, count in model.encoder.level_counts().items()
    ])
    metrics.append({"label": "待排场次缓冲（分钟）", "value": parameter})
    return {
        "summary": f"{len(proposed)} 个场次，{tight} 个需提早进场，{rejected} 个需先计时。",
        "rows": board["rows"],
        "metrics": metrics,
        "notes": [
            "可排班场次按换场工时加缓冲后向上取整，进场缺口以整分钟计。",
            "覆盖检查逐字段执行。单列类别都见过的组合仍可能缺少联合样本。",
            "工时覆盖布场作业。场馆独立负责开馆前的现场检查。",
        ],
    }
