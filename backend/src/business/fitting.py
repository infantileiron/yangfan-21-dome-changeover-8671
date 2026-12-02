import numpy as np
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error
from sklearn.preprocessing import StandardScaler

from .helmert import HelmertEncoder
from .sample_checks import QUANTITIES


class ChangeoverModel:
    def __init__(self, training):
        self.encoder = HelmertEncoder(training)
        numeric = [[row[key] for key in QUANTITIES] for row in training]
        self.scaler = StandardScaler().fit(numeric)
        self.ranges = {
            key: (min(row[key] for row in training), max(row[key] for row in training))
            for key in QUANTITIES
        }
        self.training_targets = [row["measured_min"] for row in training]
        self.regression = Ridge(alpha=0.4).fit(self.matrix(training), self.training_targets)

    def coverage_gap(self, row):
        unknown = self.encoder.unknown_fields(row)
        outside = [
            QUANTITIES[key]
            for key, (minimum, maximum) in self.ranges.items()
            if row[key] < minimum or row[key] > maximum
        ]
        labels = [f"{label}未见" for label in unknown] + [f"{label}超训练范围" for label in outside]
        return "、".join(labels)

    def matrix(self, rows):
        quantities = self.scaler.transform([[row[key] for key in QUANTITIES] for row in rows])
        categories = np.asarray([self.encoder.encode(row) for row in rows])
        return np.hstack((quantities, categories))

    def predict(self, rows):
        if not rows:
            return []
        return [max(0.0, float(value)) for value in self.regression.predict(self.matrix(rows))]

    def evaluate(self, holdout):
        supported = [row for row in holdout if not self.coverage_gap(row)]
        if len(supported) < 8:
            raise ValueError("至少需要 8 条类别和数值均落在训练覆盖范围内的留出记录。")
        targets = [row["measured_min"] for row in supported]
        estimates = self.predict(supported)
        baseline = [float(np.median(self.training_targets))] * len(targets)
        return [
            {"label": "统一工时基线留出 MAE（分钟）", "value": round(mean_absolute_error(targets, baseline), 3)},
            {"label": "Helmert 模型留出 MAE（分钟）", "value": round(mean_absolute_error(targets, estimates), 3)},
            {"label": "纳入留出评估的记录", "value": len(supported)},
            {"label": "因覆盖不足排除的留出记录", "value": len(holdout) - len(supported)},
        ]
