from fastapi import APIRouter, HTTPException

from src.config.settings import Session
from src.constants.workflow import Stage
from src.services import timing
from src.services.runs import require

from .dispatch import dispatch_board

router = APIRouter()


@router.get("/domain/changeover-dispatch/{run_id}", summary="按开馆时间生成移动天象馆排班和进场协商单")
def read_dispatch(run_id: str):
    with Session() as db:
        run = require(db, run_id)
        if run.status != Stage.SUCCEEDED.value or run.result is None:
            raise HTTPException(409, "成功计算后才能编制开馆交接单。")
        return {"run_id": run.id, **dispatch_board(run.result["rows"])}


@router.get("/domain/estimate-bias", summary="已签发场次工时估偏复盘（各馆等权，读取最新成功版本）")
def read_estimate_bias():
    # 重算期间此处照常返回上一成功版本；新版本成功后偏差范围与计时依据一次性切换。
    return timing.current_report()
