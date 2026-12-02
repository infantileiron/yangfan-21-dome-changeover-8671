# 星泊巡展·移动天象馆换场排班

用往场换场计时估算下一站布场窗口，找出应提早进场和先做测时的场次。

星泊巡展运营组 · 9 人，为学校、工艺馆和社区运行快装充气天象馆。运营组提前一天收各馆到货和开门时刻，布场员按记录更新穹顶、入口、地垫套件及搬运距离。旧表套用统一换场时长，班长再逐馆问进场条件和工时余量。

- 标准舱和双投大舱的整备工作量不同，统一工时把两类场次排在同一窗口。
- 场馆换用遮光长廊或双层护垫后，班长要从多份往场表中找可比工时。
- 首次套件或超远搬运可以拖延开馆，需要预先协商进场或现场测时。

**上游** 接收闭馆到开馆间的进场约定、布场清单、距离和人员数，以及过去从搬运开始到交给现场检查员的计时。

**下游** 运营员取按开馆时间排列的交接单。现场组按最晚布场时刻安排人手，协调员联络需提早进场的场馆。

## 业务接口

| 模块 | 接口 |
|---|---|
| 换场计时批 | `GET /api/datasets` 查询，`POST /api/datasets` 按内容哈希登记 CSV |
| 换场估算单 | `POST /api/runs` 提交异步计算，`GET /api/runs/{id}` 读取状态、结果和指标 |
| 开馆排班建议 | `GET /api/domain/changeover-dispatch/{run_id}` 提供下游结构化数据，`GET /api/runs/{id}/csv` 导出明细 |
| 场馆交接单 | `POST /api/runs/{id}/review` 复核签发，`GET /api/runs/{id}/handoff.csv` 导出已签发项目 |
| 到场计时台账 | `POST /api/timing-records` 收迟到/补录计时并触发估偏重算，`GET /api/timing-records` 查询 |
| 估偏复盘 | `GET /api/domain/estimate-bias` 读取最新成功版本，`GET /api/bias-versions` 查询重算版本 |
| 审计 | `GET /api/audit` 读取导入、计算、签发、退回记录 |

## 模型与输入

**Helmert 分类对比编码与岭回归**

按训练集中的穹顶包件、入口形式和地面铺设分别建立字典序类别。第 j 个 Helmert 列取前 j 类的相同负值与第 j+1 类的正值，使列向量零和且单位长度。搬运距离及人数使用训练集均值和标准差标准化，与类别对比共同输入 α=0.4 的岭回归。独立留出比较统一工时中位数基线。对新类别或超训练范围的待排数字保留时刻，转现场计时。预计工时与缓冲先相加并向上取整，再与开馆减进场的窗口相减。

| CSV 字段 | 含义 | 格式 |
|---|---|---|
| `sample_id` | 场次编号 | text |
| `split` | 记录用途 | 训练 / 留出 / 待排 |
| `venue` | 场馆 | text |
| `canopy` | 穹顶包件 | text |
| `entry` | 入口形式 | text |
| `floor` | 地面铺设 | text |
| `carry_m` | 搬运距离（米） | 0–400 |
| `crew` | 布场人数 | 1–18 |
| `access_minute` | 进场分钟（自当天零点） | 0–1438 |
| `doors_minute` | 开馆分钟（自当天零点） | 1–1439 |
| `measured_min` | 实测换场工时（分钟） | 5–300 · 可空 |

运行参数 `buffer_minutes` 默认 8，范围 0–45。预测工时加缓冲，向上取整得到场馆需留出的窗口。

数据不足或输入口径不成立时，任务返回 `failed` 及诊断信息。演示使用固定种子；可用数据版本 SHA-256、运行参数与依赖版本复现。

## 签发后估偏复盘

复核员签发后，到场补交的迟到或补录计时通过 `POST /api/timing-records` 登记，每次登记（含重复提交与连续补录）都生成一个新的异步重算版本，worker 按租约领取，失败最多重试 3 次。

- **计时依据**：计时只增不改。同场次取最高修订号；同修订号出现不同实测值按缺测处理，同号同值取该值。重算报告的 `timing_basis` 保存整份台账快照与内容指纹。
- **偏差口径**：偏差 = 实测工时 − 签发时估计，正值为低估、负值为高估。缺测用工时允许区间（5–300 分钟）分别构造偏差上下界；区间碰到零则该场及汇总都不判高估或低估。
- **各馆等权**：先算馆内场均偏差，再对场馆取平均；缺测以区间参与平均，点值场均只统计有实测的场次。
- **只复盘有估计的已签发场次**：转现场计时（`estimated_minutes` 为空）的签发样本不纳入。
- **一次性切换**：重算期间 `GET /api/domain/estimate-bias` 照常返回上一成功版本（无成功版本时返回 `pending`），版本成功后偏差范围与计时依据随新版本原子切换；`recomputing` 标明是否有更新版本在算。历史版本可经 `GET /api/bias-versions/{version_no}` 回看。

## 启动

```bash
cp .env.example .env
docker compose up -d --build --wait
curl -fsS http://127.0.0.1:19500/healthz
```

API `http://127.0.0.1:19500`，OpenAPI 入口 `/docs`，数据库端口 `18000`（loopback）。
网关、FastAPI、计算 worker、PostgreSQL 16、Redis 均由 Compose 管理。SQLAlchemy 负责持久化，scikit-learn/NumPy 与 SciPy 用于计算。

默认演示账号的邮箱为 `analyst@demo.local`、`reviewer@demo.local` 和 `viewer@demo.local`，统一密码 `Yangfan-demo-2026`。

| 角色 | 权限 |
|---|---|
| 分析员 `analyst` | 导入 CSV、提交计算、读取结果与导出 |
| 复核员 `reviewer` | 检查业务结果、签发或退回复核 |
| 观察员 `viewer` | 读取数据、计算、交接与审计 |

```bash
curl -fsS http://127.0.0.1:19500/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email":"analyst@demo.local","password":"Yangfan-demo-2026"}'
```

携带返回的 `token`，以 `Authorization: Bearer <token>` 访问业务接口。

## 演示班次

种子数据 `星泊_跨馆布场窗口_2026-11-29.csv` 的文件可从数据版本接口导出。

1. 06:45 星泊装台班导出星泊_跨馆布场窗口_2026-11-29.csv。
2. 06:50 运营员核对 108 条训练、30 条留出计时及 6 个待排场次。
3. 06:55 调度员填入 8 分钟缓冲并提交计算。
4. 07:00 复核员比较历史统一工时基线与模型留出误差。
5. 07:08 核对 XB-P02 鹭浦工艺馆的布场不足，通知提前开门。
6. 07:12 将 XB-P03 的七米联拼舱及 XB-P04 的超远搬运列入现场计时。
7. 07:15 签发 XB-P01 石阶小学窗口，下载盖有复核员记录的 CSV。

## 维护

- 在容器内重播 seed，执行 `docker compose exec -T backend python -m scripts.seed_demo`。同内容只登记一次。
- 本地开发可安装 `backend/requirements.txt`，进入 `backend/` 后为 API 与 worker 设置相同的数据库和 Redis 连接，再分别运行 `uvicorn src.main:app` 和 `python -m src.worker`。
- `backend/src/business` 存放数据生成、核心算法和业务交接，`models/routes/services` 管理存储、认证、任务和复核，`scripts/seed_demo.py` 与 `migrations` 负责初始化。
- `BACKEND_PORT`、`DB_PORT` 控制本机端口，`SEED_DEMO` 控制启动演示数据，`DB_PASSWORD` 和 `JWT_SECRET` 配置连接与签名。部署时使用独立签名密钥及数据库密码，并关闭演示数据。
- `Role`、`Stage`、`Decision` 位于 `src/constants/workflow.py`，用于 JWT、运行响应和复核接口。
- 停止本项目用 `docker compose down`，保留数据库与计算产物命名卷。

本项目采用 MIT 许可，详见 LICENSE。
