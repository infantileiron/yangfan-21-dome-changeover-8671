import logging
import time
from pathlib import Path

from redis.exceptions import RedisError

from src.config.settings import redis
from src.services.executor import claim, execute
from src.services.runs import WAKE_KEY
from src.services.timing import BIAS_WAKE_KEY, claim_bias, finalize_bias

HEARTBEAT = Path("/tmp/worker-heartbeat")


def run_once():
    job = claim()
    if job:
        execute(job)
        return True
    bias_job = claim_bias()
    if bias_job:
        finalize_bias(bias_job)
        return True
    return False


def work():
    logging.basicConfig(level=logging.INFO)
    while True:
        try:
            HEARTBEAT.touch()
            if run_once():
                continue
            try:
                # 任一队列有信号即唤醒；唤醒后同时轮询两张任务表，避免漏单。
                redis.brpop(WAKE_KEY, BIAS_WAKE_KEY, timeout=1)
            except RedisError:
                time.sleep(1)
        except Exception:
            logging.exception("Worker loop error")
            time.sleep(2)


if __name__ == "__main__":
    work()
