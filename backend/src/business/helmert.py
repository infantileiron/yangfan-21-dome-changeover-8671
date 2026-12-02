from math import sqrt

from .sample_checks import CATEGORY_FIELDS


class HelmertEncoder:
    """Maintain one ordered, orthonormal contrast matrix per training field."""

    def __init__(self, training):
        self.codes = {}
        for field in CATEGORY_FIELDS:
            levels = sorted({row[field] for row in training})
            self.codes[field] = {
                level: tuple(contrast(position, index) for index in range(1, len(levels)))
                for position, level in enumerate(levels)
            }

    def unknown_fields(self, row):
        return [CATEGORY_FIELDS[key] for key, codes in self.codes.items() if row[key] not in codes]

    def encode(self, row):
        return [value for field, codes in self.codes.items() for value in codes[row[field]]]

    def level_counts(self):
        return {CATEGORY_FIELDS[field]: len(codes) for field, codes in self.codes.items()}


def contrast(position, index):
    denominator = sqrt(index * (index + 1))
    if position < index:
        return -1 / denominator
    if position == index:
        return index / denominator
    return 0.0
