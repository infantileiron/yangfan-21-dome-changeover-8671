from fastapi import APIRouter, Depends

from src.business.profile import PROFILE
from src.controllers import workspace
from src.routes.dependencies import analyst, current_account, reviewer
from src.schemas.requests import Import, ReviewRequest, RunRequest, TimingRequest
from src.services import audit, datasets, exports, reviews, runs, timing

router = APIRouter(dependencies=[Depends(current_account)])


@router.get("/profile")
def profile():
    return PROFILE


@router.get("/datasets")
def list_datasets():
    return datasets.list_datasets()


@router.post("/datasets")
def import_dataset(body: Import, account=Depends(analyst)):
    return datasets.ingest(body.name, body.csv, account.email)


router.add_api_route("/datasets/{dataset_id}", workspace.dataset_details, methods=["GET"])
router.add_api_route("/datasets/{dataset_id}/csv", workspace.dataset_csv, methods=["GET"])


@router.get("/runs")
def list_runs():
    return runs.list_runs()


@router.post("/runs", status_code=202)
def queue_run(body: RunRequest, account=Depends(analyst)):
    return runs.submit(body, account.email)


router.add_api_route("/runs/{run_id}", workspace.run_details, methods=["GET"])
router.add_api_route("/runs/{run_id}/csv", exports.download, methods=["GET"])
router.add_api_route("/runs/{run_id}/handoff.csv", exports.signed_download, methods=["GET"])


@router.post("/runs/{run_id}/review", status_code=201)
def review_run(run_id: str, body: ReviewRequest, account=Depends(reviewer)):
    return reviews.sign(run_id, body, account.email)


@router.post("/timing-records", status_code=202, summary="登记迟到或补录的实测工时并触发估偏重算")
def add_timing(body: TimingRequest, account=Depends(analyst)):
    return timing.ingest(body, account.email)


@router.get("/timing-records", summary="查询计时台账（含补录与冲突修订）")
def read_timing(sample_id: str | None = None):
    return timing.list_timing(sample_id)


@router.get("/bias-versions", summary="查询估偏重算版本")
def read_bias_versions():
    return timing.list_versions()


@router.get("/bias-versions/{version_no}", summary="读取指定复盘版本")
def read_bias_version(version_no: int):
    return timing.get_version(version_no)


router.add_api_route("/reviews", reviews.list_reviews, methods=["GET"])
router.add_api_route("/audit", audit.recent, methods=["GET"])
