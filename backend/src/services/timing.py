import logging
from datetime import timedelta

from fastapi import HTTPException
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.business.bias import WORK_MAX, WORK_MIN, build_bias_report, timing_digest
from src.config.settings import Session, redis
from src.constants.workflow import Decision
from src.models.base import new_id, utcnow
from src.models.review import Review
from src.models.run import Run
from src.models.timing import BiasVersion, TimingRecord
from src.services.audit import record

logger = logging.getLogger(__name__)
BIAS_WAKE_KEY = "workbench:bias-wake"
BIAS_LEASE = timedelta(minutes=10)
MAX_ATTEMPTS = 3


def ingest(body, actor):
    """登记一条迟到/补录计时，并触发一次估偏重算。

    补录照收：同场次同修订号同值不重复建账；同号异值原样保留，
    重算时按缺测处理。任何登记都会生成一个新的重算版本。
    """
    if not WORK_MIN <= body.measured_min <= WORK_MAX:
        raise HTTPException(422, f"实测换场工时须在 {WORK_MIN:g}–{WORK_MAX:g} 分钟之间。")
    with Session.begin() as db:
        entry, created = _save_record(db, body, actor)
        version = _save_version(db, entry.id, actor)
        record(db, actor, "timing_received" if created else "timing_duplicate", body.sample_id)
        record(db, actor, "bias_recompute_queued", version.id)
        payload = {
            "id": version.id, "version_no": version.version_no,
            "trigger_record_id": entry.id, "status": version.status,
            "record_created": created, "created_at": version.created_at.isoformat(),
        }
    try:
        with redis.pipeline() as commands:
            commands.lpush(BIAS_WAKE_KEY, version.id)
            commands.ltrim(BIAS_WAKE_KEY, 0, 99)
            commands.execute()
    except RedisError:
        logger.warning("Redis bias wake failed for %s. Worker will poll.", version.id)
    return payload


def _save_record(db, body, actor):
    existing = db.scalar(
        select(TimingRecord).where(
            TimingRecord.sample_id == body.sample_id,
            TimingRecord.revision == body.revision,
            TimingRecord.measured_min == body.measured_min,
        )
    )
    if existing is not None:
        return existing, False
    entry = TimingRecord(
        sample_id=body.sample_id, revision=body.revision, measured_min=body.measured_min,
        source=body.source, actor=actor, detail={"note": body.note},
    )
    try:
        with db.begin_nested():
            db.add(entry)
            db.flush()
    except IntegrityError:
        dup = db.scalar(
            select(TimingRecord).where(
                TimingRecord.sample_id == body.sample_id,
                TimingRecord.revision == body.revision,
                TimingRecord.measured_min == body.measured_min,
            ).with_for_update()
        )
        if dup is None:
            raise
        return dup, False
    return entry, True


def _save_version(db, trigger_id, actor):
    for _ in range(3):
        next_no = (
            db.scalar(select(BiasVersion.version_no).order_by(BiasVersion.version_no.desc()).limit(1)) or 0
        ) + 1
        version = BiasVersion(
            version_no=next_no, trigger_record_id=trigger_id, actor=actor, status="queued"
        )
        try:
            with db.begin_nested():
                db.add(version)
                db.flush()
            return version
        except IntegrityError:
            continue
    raise HTTPException(409, "复盘版本登记冲突，请稍后重试。")


def list_timing(sample_id=None):
    with Session() as db:
        statement = select(TimingRecord).order_by(
            TimingRecord.sample_id, TimingRecord.revision.desc(), TimingRecord.created_at
        )
        if sample_id:
            statement = statement.where(TimingRecord.sample_id == sample_id)
        return [_timing_view(item) for item in db.scalars(statement)]


def list_versions():
    with Session() as db:
        rows = db.scalars(select(BiasVersion).order_by(BiasVersion.version_no.desc(), BiasVersion.id.desc()))
        return [_version_view(item) for item in rows]


def get_version(version_no):
    with Session() as db:
        version = db.scalar(select(BiasVersion).where(BiasVersion.version_no == version_no))
        if version is None:
            raise HTTPException(404, "复盘版本不存在。")
        return _version_view(version, include_report=True)


def current_report():
    """读取端只取最新成功版本；重算期间继续返回旧版（一次性切换）。"""
    with Session() as db:
        version = db.scalar(
            select(BiasVersion).where(BiasVersion.status == "succeeded")
            .order_by(BiasVersion.version_no.desc()).limit(1)
        )
        pending = db.scalar(
            select(BiasVersion).where(BiasVersion.status.in_(("queued", "running")))
            .order_by(BiasVersion.version_no.desc()).limit(1)
        )
        if version is None:
            return {"status": "pending", "latest_version_no": None,
                    "recomputing": pending is not None, "report": None}
        return {
            "status": "ready",
            "latest_version_no": version.version_no,
            "recomputing": pending is not None and pending.version_no > version.version_no,
            "report": version.report,
        }


def collect_signed_sessions(db):
    """已签发（approve）且带工时估计的场次，附签发时的估计快照。"""
    reviews = db.scalars(select(Review).where(Review.decision == Decision.APPROVE.value))
    sessions = []
    for review in reviews:
        run = db.get(Run, review.run_id)
        if run is None or run.result is None:
            continue
        rows = {row["sample_id"]: row for row in run.result["rows"]}
        for sample_id in review.samples:
            row = rows.get(sample_id)
            if row is None or row.get("estimated_minutes") is None:
                continue
            sessions.append({
                "sample_id": sample_id,
                "venue": row["venue"],
                "estimated_minutes": float(row["estimated_minutes"]),
                "run_id": run.id,
                "review_id": review.id,
                "signed_at": review.created_at.isoformat(),
            })
    return sessions


def claim_bias():
    """领取一个待重算版本，沿用 run 任务的租约与重试语义。"""
    with Session.begin() as db:
        candidate = db.scalar(
            select(BiasVersion).where(BiasVersion.status == "queued")
            .order_by(BiasVersion.version_no).limit(1).with_for_update(skip_locked=True)
        )
        if candidate is None:
            cutoff = utcnow() - BIAS_LEASE
            candidate = db.scalar(
                select(BiasVersion).where(
                    BiasVersion.status == "running", BiasVersion.started_at < cutoff
                ).order_by(BiasVersion.version_no).limit(1).with_for_update(skip_locked=True)
            )
        if candidate is None:
            return None
        if candidate.attempts >= MAX_ATTEMPTS:
            candidate.status = "failed"
            candidate.error = "复盘重算多次中断，请重新登记计时触发新版本。"
            candidate.finished_at = utcnow()
            record(db, "worker", "bias_recompute_failed", candidate.id)
            return None
        candidate.status = "running"
        candidate.lease = new_id()
        candidate.started_at = utcnow()
        candidate.attempts += 1
        return candidate.id, candidate.lease


def finalize_bias(job):
    version_id, lease = job
    with Session.begin() as db:
        version = db.get(BiasVersion, version_id)
        if version is None or version.lease != lease or version.status != "running":
            return
        sessions = collect_signed_sessions(db)
        timing = [
            _timing_view(row)
            for row in db.scalars(select(TimingRecord).order_by(TimingRecord.created_at, TimingRecord.id))
        ]
        try:
            report = build_bias_report(sessions, timing)
        except Exception:
            logger.exception("Bias recompute %s failed", version_id)
            version.status = "failed"
            version.error = "估偏重算失败，请检查计时与签发数据。"
            version.finished_at = utcnow()
            record(db, "worker", "bias_recompute_failed", version_id)
            return
        report["version_no"] = version.version_no
        report["timing_basis"] = {
            "record_total": len(timing),
            "ledger_digest": timing_digest(timing),
            "ledger": timing,
        }
        version.report = report
        version.status = "succeeded"
        version.error = None
        version.finished_at = utcnow()
        record(db, "worker", "bias_recompute_succeeded", version_id)


def _timing_view(item):
    return {
        "id": item.id,
        "sample_id": item.sample_id,
        "revision": item.revision,
        "measured_min": item.measured_min,
        "source": item.source,
        "actor": item.actor,
        "note": item.detail.get("note", "") if item.detail else "",
        "created_at": item.created_at.isoformat(),
    }


def _version_view(item, include_report=False):
    view = {
        "id": item.id,
        "version_no": item.version_no,
        "trigger_record_id": item.trigger_record_id,
        "status": item.status,
        "error": item.error,
        "attempts": item.attempts,
        "actor": item.actor,
        "created_at": item.created_at.isoformat(),
        "started_at": item.started_at.isoformat() if item.started_at else None,
        "finished_at": item.finished_at.isoformat() if item.finished_at else None,
    }
    if include_report:
        view["report"] = item.report
    return view
