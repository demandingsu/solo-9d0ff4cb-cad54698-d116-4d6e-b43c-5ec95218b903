# 天文社亮斑甄别台（Flask + SQLite + Docker Compose）

天文社移开取景重拍后，需要分清照片里的亮斑是**相机坏点**还是**星点**。
本项目用一个 Flask 网页录入各照片相对首张的整数平移与亮斑像素坐标
（每份分析至多 **16** 个亮斑），用**最少的不同来源**解释全部亮斑，并枚举所有
最简解释对坏点来源投票：

- 出现在**每一套**最简解释中的坏点 → **建议遮蔽**；
- 只出现在**部分**最简解释中的坏点 → **待查**；
- 可凭**暗场照**或**星图**把某个来源标记为「必用」或「排除」后重算；
- 若某次标记会让某个亮斑失去全部解释，**自动退回该标记、不落库，保留原清单**；
- 所有记录保存在 SQLite，Docker Compose 一键启动。

## 1. 判定模型（与题目规则逐条对应）

设第 k 张照片相对首张的整数平移为 `t_k=(dx,dy)`，坐标约定为：

```
同一星点在本照片的像素坐标 p_k  满足  p_k - t_k = 首张参考坐标
```

每个亮斑观测 `(照片 k, x, y)` 只有两个候选来源：

| 来源 | 键 | 跨照片不变量 |
|---|---|---|
| 坏点 D（传感器坐标不变） | `D@(x, y)` | 录入像素坐标完全相同 |
| 星点 S（扣平移后不变） | `S@(x-dx, y-dy)` | 扣除平移后的坐标完全相同 |

把每个亮斑看成一条边，连接它的坏点顶点 `D@(x,y)` 与星点顶点 `S@(x-dx,y-dy)`：

- 选择一个来源 = 选择一个顶点；解释全部亮斑 = 覆盖所有边 = **顶点覆盖**；
- 最少来源数 = 二分图**最小顶点覆盖**大小；
- 因为亮斑 ≤ 16（边 ≤ 16），用 DFS + 位掩码 + 去重**枚举全部最小顶点覆盖**
  （极端情况下 16 个互不相干亮斑有 2^16=65536 套，仍为秒级）；
- 对每个坏点顶点统计它在多少套最简解释中出现：
  `票数 == 总套数` → 建议遮蔽；`0 < 票数 < 总套数` → 待查；`0 票` → 不采用。

标记即约束：`required` = 强制选入顶点，`excluded` = 强制剔除顶点。
若某条边两端都被剔除，该亮斑没有任何可用来源 → 求解器返回冲突，
Web 层在**同一个事务判断**中拒绝写入新标记并渲染/返回退回提示。

## 2. 目录结构

```
/workspace
├── app.py                     # 启动入口（python app.py，监听 0.0.0.0:8000）
├── requirements.txt           # 运行依赖（Flask 3.1.3）
├── requirements-dev.txt       # 测试依赖（pytest）
├── Dockerfile                 # python:3.12-slim 镜像
├── docker-compose.yml         # Compose 服务 + 命名卷 astro-data:/data
├── pytest.ini
├── scripts/
│   └── verify_demo.py         # 对运行中服务的 24 项端到端实测（纯标准库）
├── astro/
│   ├── solver.py              # 核心：建图、枚举全部最小覆盖、投票、冲突
│   ├── storage.py             # SQLite 表结构与读写（分析/照片/亮斑/标记）
│   ├── forms.py               # 三种提交格式解析与严格整数/上限校验
│   ├── web.py                 # Flask 应用工厂、页面路由、JSON API
│   ├── templates/             # base/index/new/detail/404（中文界面）
│   └── static/                # style.css、app.js（动态表单 + fetch 标记）
└── tests/
    ├── test_solver.py         # 求解器 9 组用例（含 2^16 枚举压测）
    └── test_web.py            # Flask 全流程 17 组用例
```

## 3. Docker Compose 启动（推荐交付方式）

```bash
# 在项目根目录（含 docker-compose.yml）
docker compose up --build -d
# 查看状态 / 日志
docker compose ps
docker compose logs -f astro-web
# 打开网页
open http://localhost:8000      # 或浏览器访问 http://<主机IP>:8000
```

- 容器内数据库路径 `ASTRO_DB=/data/astro.db`，由命名卷 `astro-data` 持久化，
  `docker compose down`（不加 `-v`）后记录保留；
- 内置 `GET /healthz` 健康检查；
- 停止：`docker compose down`；清除数据：`docker compose down -v`。

> 本开发沙箱内没有 docker 二进制 / 守护进程（也无 root 安装），因此
> **Docker 构建未在该沙箱内实际执行**；Compose YAML 已通过解析校验，
> 容器启动命令与本地直接运行 `python app.py` 完全一致（见下节实测）。

## 4. 本地直接运行（无 Docker 时）

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python app.py
# 访问 http://localhost:8000
# 可用环境变量覆盖：ASTRO_DB=/path/astro.db PORT=8000 FLASK_SECRET_KEY=xxx
```

## 5. 网页使用流程

1. 首页点「新建分析」；
2. 填写标题；首张照片平移固定 `(0,0)`，填写其亮斑 `(x,y)`；
   点「＋ 添加照片」加入重拍照片，逐张填整数 `dx,dy` 与亮斑坐标；
   可点「填入示例数据（3 照片 / 7 亮斑）」快速体验；计数器实时显示 `N/16`；
3. 提交后进入结果页：
   - 顶部统计：亮斑数、最少来源数、最简解释套数、建议遮蔽数、待查数；
   - **🟦 建议遮蔽**：全票坏点卡片，显示传感器坐标、对应亮斑、`v/T` 票数；
   - **🟨 待查**：部分票坏点卡片；
   - **⭐ 星点来源**：全部星点候选及得票；
   - 每张来源卡片可选证据（暗场照 / 星图 / 人工判断）并点
     「定为必用 · 重算」或「排除 · 重算」；
   - 标记后页面即时重算（JS fetch，失败有就地退回横幅；禁用 JS 时走整页表单 409）；
   - 「已生效标记」表可逐条撤销或一键清除，恢复原始清单；
   - 页面还提供录入数据 D/S 坐标核对表、全部最简解释列表（前 100 套）、
     未加标记的原始清单对照。
4. 冲突退回示例：对一个单亮斑歧义点先排除坏点（清单变为星点唯一解释），
   再排除其星点端点 → 页面显示红色冲突框，说明哪个亮斑失去全部解释，
   新标记不入库，清单保持不变。

## 6. JSON API（供脚本 / 评测对接）

```bash
# 创建分析（也接受表单扁平字段 photo_<p>_dx / spot_<p>_<s>_x 或隐藏 data=JSON）
curl -s -X POST http://localhost:8000/api/analyses \
  -H 'Content-Type: application/json' -d @payload.json

# 查看完整结果（含分类、票数、全部最简解释、冲突信息）
curl -s http://localhost:8000/api/analyses/1

# 标记来源：kind 取 D(坏点)/S(星点)，decision 取 required/excluded，
# evidence 取 dark/starmap/manual（也接受 坏点/星点、必用/排除、暗场/星图 等别名）
curl -s -X POST http://localhost:8000/api/analyses/1/markings \
  -H 'Content-Type: application/json' \
  -d '{"source_kind":"D","source_x":500,"source_y":500,
       "decision":"required","evidence":"dark"}'
# 冲突时 HTTP 409：{"ok":false,"error":"conflict","conflict":{...},"current_result":{...}}

curl -s -X DELETE http://localhost:8000/api/analyses/1/markings/2
```

页面路由（非 `/api`）同样可用：`POST /analyses/<id>/markings`（表单）、
`POST /analyses/<id>/markings/<mid>/delete`、
`POST /analyses/<id>/markings/clear`、`POST /analyses/<id>/delete`。

## 7. 测试与实测记录

### 自动化测试

```bash
pip install -r requirements-dev.txt
pytest -q
# 结果：26 passed
```

覆盖：富样例分类（D@(120,80) 全票建议、D@(500,500) 1/2 待查、
S@(300,200) 星点全票）、单亮斑歧义、必用后待查转遮蔽、排除后强制另一类来源、
双端排除冲突、16 个互斥亮斑枚举 65536 套、超限/非整数/空亮斑校验、
JSON 与扁平表单创建、HTML 409 退回页、标记撤销/清除/删除等。

### 对运行中服务的端到端实测

```bash
python app.py &            # 或 docker compose up
python3 scripts/verify_demo.py http://127.0.0.1:8000
# 结果：24/24 项断言通过
```

实测关键输出（2026-12-07，本机 Flask 3.1.3 + 临时 SQLite）：

```
链路 A：初始最少来源=3，最简解释=2 套
  初始建议遮蔽坏点=[(120, 80)]
  初始待查坏点=[(500, 500)]（投票：['D@(500,500) 1/2']）
  [PASS] D@(500,500) 已转入建议遮蔽
  重算：最简解释=1 套；建议遮蔽=[(120, 80), (500, 500)]；待查=[]

链路 B：
  第一步排除坏点 D@(200,200) 成功；唯一解释为星点 S@(200,200)
  冲突请求响应 status=409
  冲突说明: 亮斑 #1 照片1「首张」像素(200,200) 的两个候选来源
            坏点 D@(200,200) 与 星点 S@(200,200) 均不可用，该亮斑失去全部解释。
  [PASS] 被退回的 S 排除未入库（仍只有 D 排除一条标记）
  [PASS] 原清单保留：唯一解释仍是 S@(200,200)
  [PASS] HTML 表单冲突返回 409 且页面提示退回/未写入
  [PASS] 撤销 D 排除后恢复原始 2 套解释与 D@(200,200) 待查
=== 实测汇总 === 24/24 项断言通过
```

服务器访问日志中除预期的 `409` 冲突探测外全部为 200/201/303，无异常堆栈；
`node --check astro/static/app.js` 与 `python -m compileall` 均通过；
`docker-compose.yml` 已通过 YAML 解析。

## 8. 已实现 / 已验证 / 未完成

### 已实现

- Flask 网页：记录列表、动态新建表单（多照片、每照片多亮斑、16 上限计数、
  示例填充、无 JS 扁平字段回退）、中文结果页（统计、建议遮蔽、待查、
  星点来源、坐标核对表、全部解释、原始清单对照、标记管理）。
- 核心算法：二分图最小顶点覆盖 + 全部最小覆盖 DFS 枚举 + 坏点全票/部分票分类，
  支持必用/排除约束下重算与冲突定位；纯标准库、确定性、无外部服务。
- SQLite 持久化：`analyses / photos / spots / markings` 四表、外键级联、
  来源标记唯一约束与 upsert、按分析存取。
- 标记事务语义：先在「旧标记 + 新标记」上求解，冲突即 409/400 整页退回，
  绝不写入被拒绝的标记；支持单条撤销、全部清除、删除分析。
- JSON API + 表单双协议、中文别名、健康检查、Dockerfile、docker-compose.yml
  （命名卷持久化、健康检查、端口 8000）。
- 自动化测试 26 项与实机端到端脚本 24 项断言。

### 已验证

- `pytest`：26 passed（求解器 + Flask 客户端全流程，含两条要求的核心链路）。
- 真实启动 `python app.py`（Flask 3.1.3）后运行 `scripts/verify_demo.py`：
  **24/24 通过**，实测到「待查 D@(500,500) 暗场必用 → 建议遮蔽」与
  「双重排除冲突 → 409 退回、不入库、原清单保留」，并覆盖 HTML 表单 409 页面。
- 所有页面/静态资源/健康检查在运行服务上均返回 200；JS 与 Python 语法检查通过；
  Compose YAML 解析通过。

### 未完成 / 环境限制

- **未在本机实际执行 `docker compose up --build`**：该沙箱没有 docker/podman
  二进制与 `/var/run/docker.sock`，且无 root 安装运行时；Docker 配置按标准
  python:3.12-slim + Flask 验证过的同一入口编写，需在有 Docker 的环境执行一次
  构建确认（命令见第 3 节）。
- 未做真实浏览器点击/截图测试（环境无浏览器）；前端逻辑经 `node --check`、
  测试客户端与 curl 端到端覆盖，fetch 冲突横幅的 DOM 路径未在真实浏览器中目测。
- 运行的是 Flask 内置开发服务器（题目要求的网页/Compose 场景足够）；
  若要高并发生产部署，可在 `requirements.txt` 增加 gunicorn 并把
  CMD 改为 `gunicorn -w 1 -t 60 --bind 0.0.0.0:8000 app:app`
  （SQLite 写入低频，单 worker 即可）。
- 未实现照片图片上传/暗场图/星图文件本身的解析；「暗场照/星图」在本系统中
  作为标记**证据类型**录入，来源坐标仍由人工从照片中填齐，符合题目给定的数据入口。
