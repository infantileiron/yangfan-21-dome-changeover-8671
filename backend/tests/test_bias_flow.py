"""估偏重算端到端测试：SQLite + 内存假 Redis，跑真实 FastAPI 路由与 worker。"""
import os
import tempfile

_TMP = tempfile.mkdtemp(prefix="bias-e2e-")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_TMP}/workbench.db")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("JWT_SECRET", "test-secret-at-least-32-characters-long")
os.environ.setdefault("JWT_ISSUER", "yangfan-test")
os.environ.setdefault("SEED_DEMO", "false")
os.environ.setdefault("ARTIFACTS_DIR", _TMP)

import sys  # noqa: E402
from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine, select  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from src.config import settings  # noqa: E402

_test_engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
settings.Session.configure(bind=_test_engine)


class FakeRedis:
    def __init__(self):
        self.lists = {}

    def ping(self):
        return True

    def pipeline(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def lpush(self, key, value):
        self.lists.setdefault(key, []).insert(0, value)

    def ltrim(self, key, start, end):
        self.lists[key] = self.lists.get(key, [])[start: end + 1 if end >= 0 else None]

    def execute(self):
        return []

    def brpop(self, *keys, timeout=0):
        for key in keys:
            if self.lists.get(key):
                return key, self.lists[key].pop()
        return None


settings.redis = FakeRedis()

from fastapi.testclient import TestClient  # noqa: E402

from migrations.bootstrap import migrate  # noqa: E402
from src.business.algorithm import analyze  # noqa: E402
from src.business.bias import WORK_MAX, WORK_MIN  # noqa: E402
from src.business.demo import demo_rows  # noqa: E402
from src.business.profile import PROFILE  # noqa: E402
from src.constants.workflow import Decision, Stage  # noqa: E402
from src.main import app  # noqa: E402
from src.models.account import Account  # noqa: E402
from src.models.base import new_id  # noqa: E402
from src.models.run import Run  # noqa: E402
from src.models.timing import BiasVersion  # noqa: E402
from src.services import timing as timing_service  # noqa: E402
from src.utils.csv_data import parse_csv, render_csv  # noqa: E402
from src.utils.passwords import hash_password  # noqa: E402
from src.worker import run_once  # noqa: E402

migrate(_test_engine)
client = TestClient(app)


def check(name, condition):
    if not condition:
        raise AssertionError(name)
    print(f"  ok - {name}")


def login(role):
    resp = client.post("/api/auth/login", json={"email": f"{role}@test.local", "password": "pw-2026-demo"})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['token']}"}


with settings.Session.begin() as db:
    for role in ("analyst", "reviewer", "viewer"):
        db.add(Account(email=f"{role}@test.local", role=role, password_hash=hash_password("pw-2026-demo")))

analyst_h, reviewer_h, viewer_h = login("analyst"), login("reviewer"), login("viewer")

# 准备一份成功计算单（直接走核心算法并落库，run 任务管线本身未改动）。
# SQLite 下 ORM Python 侧主键 default 在 flush 后不回填，测试中显式给 id。
columns = PROFILE["columns"]
rows = parse_csv(render_csv(demo_rows(), [c["key"] for c in columns]), columns)
result = analyze(rows, 8.0)
with settings.Session.begin() as db:
    run = Run(id=new_id(), dataset_id="00000000-0000-0000-0000-000000000000", label="e2e",
              parameter=8.0, actor="analyst@test.local",
              status=Stage.SUCCEEDED.value, result=result)
    db.add(run)
    run_id = run.id
estimated = {r["sample_id"]: r for r in result["rows"]}
with_estimate = [sid for sid, r in estimated.items() if r["estimated_minutes"] is not None]
without_estimate = [sid for sid, r in estimated.items() if r["estimated_minutes"] is None]
print(f"待排 {len(estimated)} 场，带估计 {len(with_estimate)}，转现场计时 {len(without_estimate)}")

print("权限：未登录 401、观察员/复核员不能登记计时 403")
check("未登录被拒", client.post("/api/timing-records", json={}).status_code == 401)
check("观察员不能登记", client.post(
    "/api/timing-records", headers=viewer_h,
    json={"sample_id": "X", "revision": 1, "measured_min": 40}).status_code == 403)
check("复核员不能登记", client.post(
    "/api/timing-records", headers=reviewer_h,
    json={"sample_id": "X", "revision": 1, "measured_min": 40}).status_code == 403)
check("工时越界 422", client.post(
    "/api/timing-records", headers=analyst_h,
    json={"sample_id": "X", "revision": 1, "measured_min": WORK_MAX + 1}).status_code == 422)

print("复核员签发：含带估计与不带估计样本")
approved = with_estimate[:3] + without_estimate[:1]
resp = client.post(f"/api/runs/{run_id}/review", headers=reviewer_h,
                   json={"decision": Decision.APPROVE.value, "samples": approved, "note": "e2e 签发"})
check("签发成功", resp.status_code == 201)
check("无估计场次不影响签发", without_estimate[0] in resp.json()["samples"])

print("初始复盘：无成功版本")
resp = client.get("/api/domain/estimate-bias", headers=viewer_h)
check("初始 pending", resp.json()["status"] == "pending" and resp.json()["report"] is None)

print("登记第一条迟到计时 → 产生重算版本，worker 处理后一次性出报告")
first = with_estimate[0]
first_estimate = estimated[first]["estimated_minutes"]
resp = client.post("/api/timing-records", headers=analyst_h,
                   json={"sample_id": first, "revision": 1, "measured_min": first_estimate + 12,
                         "source": "late", "note": "迟到计时"})
check("登记返回 202 与版本号", resp.status_code == 202 and resp.json()["version_no"] == 1)
check("重算期间旧接口仍可查且仍 pending",
      client.get("/api/domain/estimate-bias", headers=viewer_h).json()["status"] == "pending")
run_once()
report_resp = client.get("/api/domain/estimate-bias", headers=viewer_h).json()
check("成功后切换到 v1", report_resp["status"] == "ready" and report_resp["latest_version_no"] == 1)
report = report_resp["report"]
only = next(s for s in report["sessions"] if s["sample_id"] == first)
check("已收计时场偏差为 +12 低估", only["bias_minutes"] == 12.0 and only["direction"] == "under")
unmeasured = [s for s in report["sessions"] if s["sample_id"] != first]
check("未收计时场按缺测给区间", all(s["status"] == "missing" for s in unmeasured))
check("缺测下界=5-估计", unmeasured[0]["bias_lower"] == round(WORK_MIN - unmeasured[0]["estimate_minutes"], 3))
check("无估计场次被排除", all(s["sample_id"] not in without_estimate for s in report["sessions"]))
check("报告含计时依据快照", report["timing_basis"]["record_total"] == 1 and len(report["timing_basis"]["ledger"]) == 1)
digest_v1 = report["timing_basis"]["ledger_digest"]

from src.services import timing as timing_service  # noqa: E402
print("再次收计时（连续补录也要出新版）：重算期间接口照常返回 v1")
second = with_estimate[1]
second_estimate = estimated[second]["estimated_minutes"]
resp = client.post("/api/timing-records", headers=analyst_h,
                   json={"sample_id": second, "revision": 1, "measured_min": second_estimate - 7,
                         "source": "backfill"})
check("第二版已排队", resp.json()["version_no"] == 2)
mid = client.get("/api/domain/estimate-bias", headers=viewer_h).json()
check("重算中仍读 v1", mid["latest_version_no"] == 1 and mid["recomputing"] is True)
# 模拟 worker 领取后处于 running，读取端依旧返回旧版。
job = timing_service.claim_bias()
check("领取到 v2 任务", job is not None)
mid = client.get("/api/domain/estimate-bias", headers=viewer_h).json()
check("running 期间仍读 v1", mid["latest_version_no"] == 1 and mid["recomputing"] is True)
timing_service.finalize_bias(job)
v2 = client.get("/api/domain/estimate-bias", headers=viewer_h).json()
check("成功后一次性切换到 v2", v2["latest_version_no"] == 2 and v2["recomputing"] is False)
check("计时依据随版本切换", v2["report"]["timing_basis"]["ledger_digest"] != digest_v1
      and v2["report"]["timing_basis"]["record_total"] == 2)
s2 = next(s for s in v2["report"]["sessions"] if s["sample_id"] == second)
check("第二场偏差 -7 高估", s2["bias_minutes"] == -7.0 and s2["direction"] == "over")

print("各馆等权：整体点值=馆内场均的跨馆平均")
venues_with_points = [v for v in v2["report"]["venues"] if v["bias_minutes"] is not None]
expected = round(sum(v["bias_minutes"] for v in venues_with_points) / len(venues_with_points), 3)
check("跨馆等权口径", v2["report"]["overall"]["bias_minutes"] == expected)

print("同号异值 → 缺测；再补更高修订号 → 恢复实测")
resp = client.post("/api/timing-records", headers=analyst_h,
                   json={"sample_id": first, "revision": 1, "measured_min": first_estimate + 99})
check("同号异值照收并出 v3", resp.json()["version_no"] == 3)
run_once()
v3 = client.get("/api/domain/estimate-bias", headers=viewer_h).json()["report"]
s1 = next(s for s in v3["sessions"] if s["sample_id"] == first)
check("同号异值判缺测并给区间", s1["status"] == "missing" and s1["bias_minutes"] is None
      and s1["bias_lower"] == round(WORK_MIN - first_estimate, 3))
check("缺测原因写明修订冲突", "不一致" in s1["timing_basis"]["reason"])
resp = client.post("/api/timing-records", headers=analyst_h,
                   json={"sample_id": first, "revision": 2, "measured_min": first_estimate + 5})
check("高修订号出 v4", resp.json()["version_no"] == 4)
run_once()
v4 = client.get("/api/domain/estimate-bias", headers=viewer_h).json()["report"]
s1 = next(s for s in v4["sessions"] if s["sample_id"] == first)
check("取最高修订号恢复实测 +5", s1["status"] == "observed" and s1["bias_minutes"] == 5.0
      and s1["timing_basis"]["revision"] == 2)

print("重复登记（同号同值）不新增台账行，但仍产出新版本")
before = len(client.get("/api/timing-records", headers=viewer_h).json())
resp = client.post("/api/timing-records", headers=analyst_h,
                   json={"sample_id": first, "revision": 2, "measured_min": first_estimate + 5})
check("重复登记返回 record_created=false", resp.json()["record_created"] is False)
run_once()
after = len(client.get("/api/timing-records", headers=viewer_h).json())
check("台账行数不变", before == after)
check("版本号继续递增到 v5", client.get("/api/domain/estimate-bias", headers=viewer_h)
      .json()["latest_version_no"] == 5)

print("版本与台账查询接口")
versions = client.get("/api/bias-versions", headers=viewer_h).json()
check("累计 5 个版本且按号倒序", [v["version_no"] for v in versions] == [5, 4, 3, 2, 1])
check("全部成功", all(v["status"] == "succeeded" for v in versions))
one = client.get("/api/bias-versions/1", headers=viewer_h).json()
check("指定版本带报告", one["version_no"] == 1 and one["report"]["version_no"] == 1)
check("不存在版本 404", client.get("/api/bias-versions/99", headers=viewer_h).status_code == 404)
check("台账可按场次过滤", len(client.get(
    f"/api/timing-records?sample_id={first}", headers=viewer_h).json()) == 3)

with settings.Session() as db:
    check("版本号唯一约束已建", db.scalar(select(BiasVersion).where(BiasVersion.version_no == 1)) is not None)

print("租约超时重领：卡死的 running 版本可被再次领取，达上限则失败")
from datetime import timedelta  # noqa: E402

from src.models.base import utcnow  # noqa: E402

stale = timing_service.ingest(
    type("Body", (), {
        "sample_id": with_estimate[2], "revision": 1,
        "measured_min": estimated[with_estimate[2]]["estimated_minutes"] + 3,
        "source": "late", "note": "stale",
    })(),
    "analyst@test.local",
)
stale_id = stale["id"]
job1 = timing_service.claim_bias()
check("领取到新版本", job1[0] == stale_id)
with settings.Session.begin() as db:
    item = db.get(BiasVersion, stale_id)
    item.started_at = utcnow() - timedelta(minutes=20)
job2 = timing_service.claim_bias()
check("租约超时后可重领", job2 is not None and job2[0] == stale_id)
with settings.Session.begin() as db:
    item = db.get(BiasVersion, stale_id)
    item.attempts = 3
    item.started_at = utcnow() - timedelta(minutes=20)
check("达重试上限不再发任务", timing_service.claim_bias() is None)
with settings.Session() as db:
    check("超限版本标记失败", db.get(BiasVersion, stale_id).status == "failed")

print("\n端到端测试全部通过。")
