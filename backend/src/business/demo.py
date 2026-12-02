from random import Random

CANOPIES = {"四米便携舱": 0, "五米标准舱": 7, "六米双投舱": 15}
ENTRIES = {"直开门": 0, "遮光短廊": 4, "遮光长廊": 10}
FLOORS = {"整幅地垫": 0, "拼片地垫": 6, "双层护垫": 11}


def demo_rows():
    rng = Random(291121)
    rows = []
    for split, prefix, count in (("训练", "T", 108), ("留出", "H", 30)):
        for index in range(count):
            canopy = rng.choice(tuple(CANOPIES))
            entry = rng.choice(tuple(ENTRIES))
            floor = rng.choice(tuple(FLOORS))
            distance, crew = rng.randrange(5, 81), rng.randint(2, 6)
            if index in {0, 1}:
                distance = (5, 80)[index]
            duration = (
                28 + CANOPIES[canopy] + ENTRIES[entry] + FLOORS[floor]
                + 0.3 * distance - 3 * (crew - 3) + rng.gauss(0, 0.7)
            )
            rows.append(sample(
                f"XB-{prefix}{index + 1:03}", split, f"历史场馆{index % 12 + 1:02}",
                canopy, entry, floor, distance, crew, 390, 600, round(duration, 2),
            ))
    pending = [
        ("石阶小学", "四米便携舱", "直开门", "整幅地垫", 20, 4, 450, 495),
        ("鹭浦工艺馆", "六米双投舱", "遮光长廊", "双层护垫", 60, 2, 502, 560),
        ("向黎图书馆", "七米联拼舱", "直开门", "整幅地垫", 22, 5, 550, 640),
        ("松坳社区站", "五米标准舱", "遮光短廊", "拼片地垫", 115, 3, 580, 670),
        ("棋川少年宫", "五米标准舱", "遮光短廊", "拼片地垫", 34, 4, 630, 700),
        ("玉渡校史馆", "四米便携舱", "遮光短廊", "拼片地垫", 30, 3, 690, 743),
    ]
    for index, venue in enumerate(pending, 1):
        rows.append(sample(f"XB-P{index:02}", "待排", *venue, None))
    return rows


def sample(sample_id, split, venue, canopy, entry, floor, carry, crew, access_at, opens_at, duration):
    return {
        "sample_id": sample_id, "split": split, "venue": venue,
        "canopy": canopy, "entry": entry, "floor": floor,
        "carry_m": carry, "crew": crew, "access_minute": access_at,
        "doors_minute": opens_at, "measured_min": duration,
    }
