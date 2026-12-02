"""估偏纯计算口径测试：不依赖数据库与外部服务。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.business.bias import (  # noqa: E402
    MISSING,
    OBSERVED,
    OVER,
    UNDER,
    UNRESOLVED,
    WORK_MAX,
    WORK_MIN,
    build_bias_report,
    select_timing,
    timing_digest,
)


def check(name, condition):
    if not condition:
        raise AssertionError(name)
    print(f"  ok - {name}")


def session(sample_id, venue, estimate):
    return {
        "sample_id": sample_id, "venue": venue, "estimated_minutes": estimate,
        "run_id": "run-1", "review_id": "rev-1", "signed_at": "2026-12-01T00:00:00",
    }


def timing(sample_id, revision, measured):
    return {"sample_id": sample_id, "revision": revision, "measured_min": measured}


print("select_timing: 最高修订号 / 同号异值缺测 / 同号同值取值")
status, measured, basis = select_timing([(1, 40.0), (2, 45.0), (2, 45.0)])
check("取最高修订号 2 的值", status == OBSERVED and measured == 45.0 and basis["revision"] == 2)
status, measured, basis = select_timing([(1, 40.0), (3, 45.0), (3, 50.0)])
check("同号异值判缺测", status == MISSING and measured is None and "不一致" in basis["reason"])
status, measured, basis = select_timing([])
check("无计时判缺测", status == MISSING and measured is None)
status, measured, basis = select_timing([(2, 45.0), (1, 99.0), (1, 88.0)])
check("低修订号冲突不影响最高号取值", status == OBSERVED and measured == 45.0)

print("build_bias_report: 实测减签发估计，正低估负高估")
signed = [session("S1", "甲馆", 30.0), session("S2", "甲馆", 30.0)]
records = [timing("S1", 1, 40.0), timing("S2", 1, 25.0)]
report = build_bias_report(signed, records)
s1 = next(row for row in report["sessions"] if row["sample_id"] == "S1")
s2 = next(row for row in report["sessions"] if row["sample_id"] == "S2")
check("S1 偏差 +10 低估", s1["bias_minutes"] == 10.0 and s1["direction"] == UNDER)
check("S2 偏差 -5 高估", s2["bias_minutes"] == -5.0 and s2["direction"] == OVER)
venue = report["venues"][0]
check("馆内点值场均 2.5", venue["bias_minutes"] == 2.5)
check("整体点值场均（单馆等权）2.5", report["overall"]["bias_minutes"] == 2.5)

print("build_bias_report: 缺测区间碰到零不判方向")
signed = [session("S3", "乙馆", 100.0)]
report = build_bias_report(signed, [])
s3 = report["sessions"][0]
check("缺测下界=5-100", s3["bias_lower"] == WORK_MIN - 100.0)
check("缺测上界=300-100", s3["bias_upper"] == WORK_MAX - 100.0)
check("区间含零方向未定", s3["direction"] == UNRESOLVED and s3["bias_minutes"] is None)
check("馆与整体均未定", report["overall"]["direction"] == UNRESOLVED)
check("允许区间写入报告", report["bounds"]["work_minutes_min"] == WORK_MIN)

print("build_bias_report: 缺测区间整体在正侧可判低估")
signed = [session("S4", "丙馆", 2.0)]
report = build_bias_report(signed, [])
s4 = report["sessions"][0]
check("下界 3>0 判低估", s4["bias_lower"] == 3.0 and s4["direction"] == UNDER)

print("build_bias_report: 各馆等权（先馆内场均，再跨馆平均）")
# 甲馆两场均值 20，乙馆一场 25；等权 = (20+25)/2 = 22.5，而非按场次的 21.67
signed = [
    session("A1", "甲馆", 30.0), session("A2", "甲馆", 30.0),
    session("B1", "乙馆", 40.0),
]
records = [
    timing("A1", 1, 45.0), timing("A2", 1, 55.0), timing("B1", 1, 65.0),
]
report = build_bias_report(signed, records)
jia = next(v for v in report["venues"] if v["venue"] == "甲馆")
yi = next(v for v in report["venues"] if v["venue"] == "乙馆")
check("甲馆场均 20", jia["bias_minutes"] == 20.0)
check("乙馆场均 25", yi["bias_minutes"] == 25.0)
check("跨馆等权 22.5", report["overall"]["bias_minutes"] == 22.5)

print("build_bias_report: 缺测以区间参与等权汇总，点值只统计实测场次")
# 甲馆：一场 +10 实测，一场缺测（估计 100 -> [-95,200]）
# 馆内：点值 10；区间 [(-95+10)/2, (200+10)/2] = [-42.5, 105]
signed = [session("A1", "甲馆", 30.0), session("A2", "甲馆", 100.0), session("B1", "乙馆", 30.0)]
records = [timing("A1", 1, 40.0), timing("B1", 1, 30.0)]
report = build_bias_report(signed, records)
jia = next(v for v in report["venues"] if v["venue"] == "甲馆")
check("甲馆点值仅取实测场", jia["bias_minutes"] == 10.0 and jia["observed_total"] == 1 and jia["missing_total"] == 1)
check("甲馆区间下界 -42.5", jia["bias_lower"] == -42.5)
check("甲馆区间上界 105", jia["bias_upper"] == 105.0)
check("甲馆区间含零未定", jia["direction"] == UNRESOLVED)
check("整体缺测计数", report["overall"]["missing_total"] == 1 and report["overall"]["observed_total"] == 2)

print("build_bias_report: 空输入")
report = build_bias_report([], [])
check("空报告场次为零", report["overall"]["session_total"] == 0 and report["venues"] == [])

print("timing_digest: 同内容同指纹、异内容异指纹")
a = [timing("S1", 1, 40.0), timing("S1", 2, 41.0)]
b = [timing("S1", 2, 41.0), timing("S1", 1, 40.0)]
c = [timing("S1", 1, 40.0), timing("S1", 2, 42.0)]
check("顺序无关同指纹", timing_digest(a) == timing_digest(b))
check("值不同指纹不同", timing_digest(a) != timing_digest(c))

print("\n纯计算口径测试全部通过。")
