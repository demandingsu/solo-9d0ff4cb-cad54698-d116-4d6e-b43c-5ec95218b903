# 天文社亮斑甄别台（Flask + SQLite + Docker Compose）

天文社移开取景重拍后，需要分清照片里的亮斑是**相机坏点**还是**星点**。
本项目用一个 Flask 网页录入各照片相对首张的整数平移与亮斑像素坐标，用**最少的不同来源**
解释全部亮斑，并在**连通组（共同候选来源组）因子化计数**的基础上对最简解释投票：

- 出现在**每一套**最简解释中的坏点 → **建议遮蔽**；
- 只出现在**部分**最简解释中的坏点 → **待查**；
- 点开任意待查坏点，可直接对照**两套完整的最简解释**：一套用该点、一套不用；
  两套都符合当前标记，且**选定点所在组之外的来源完全一致**；
- 可凭**暗场照**或**星图**把某个来源标记为「必用」或「排除」后重算；标记生效后
  已打开的对照随清单更新；该点不再待查时对照自动收起并显示新判定；
- 若某次标记会让某个亮斑失去全部解释，**自动退回该标记、不落库，保留原清单与对照**；
- 录入上限：整份分析最多 **48** 个亮斑；沿共同候选来源连成的每个组最多 **16** 个；
  总数超限报具体个数，组超限指出要拆分的组，**整份分析不入库**；
- JSON 接口对 **≤16** 个亮斑的分析仍返回原有完整结果（含全部最简解释），
  更大的分析只返回汇总与分组计数；
- 所有记录保存在 SQLite，Docker Compose 一键启动。

## 1. 判定模型与分组因子计数（与题目规则逐条对应）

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
- 对每个组（二分图连通分量，即「沿共同候选来源连成的组」）用 DFS + 位掩码 +
  去重枚举**本组全部最小顶点覆盖**；每组亮斑 ≤ 16，组内枚举上界为 2^16，确定性、纯标准库。

### 1.1 为什么按组乘积计数，而不是展开全部组合

不同组之间不共享任何来源，因此全局最简解释是各组本地最简解释的笛卡尔积。设第 g 组有
`c_g` 套本地最简解释、最小覆盖大小 `m_g`，某来源在本组有 `v_g` 票，则：

```
精确最少来源数 M = Σ_g m_g
精确解释总数   T = Π_g c_g                 （大整数，例如 48 个互斥亮斑 T = 2^48）
来源全局票数   V = v_g · Π_{h≠g} c_h = v_g · T / c_g
```

**统计、清单与对照都不展开跨组组合**：

- 详情页顶部直接给出精确的 `M`、`T`（千分位）与每个来源的全局 `票数/T`；
- 遮蔽/待查判定沿用原规则：`V == T` → 建议遮蔽；`0 < V < T` → 待查；`V == 0` → 不采用；
- 「最简解释清单」按组逐组列出本地解释（每组页面最多展开 100 套），不生成全局笛卡尔列表；
- 对照只在选定点所在组各取一套**含/不含该点**的本地解释，其余每组固定取同一套，
  拼出两套完整全局解释 —— 因此组外来源天然一致，且计算量与总组合数无关。

仅当亮斑总数 ≤ `16`（`FULL_RESULT_MAX_SPOTS`）时才物化全部全局覆盖，
以保持 JSON 原有完整结果与旧测试契约；更大的分析 `covers` 省略、只给汇总。

### 1.2 标记约束与冲突

`required` = 强制选入顶点（DFS 初始位掩码），`excluded` = 强制剔除顶点。
若某条边两端都被排除，该亮斑没有任何可用来源 → 求解器返回 `Conflict`
（定位到具体亮斑与两个候选键），Web 层在同一事务判断中拒绝写入并返回 409/整页退回。
标记只影响其所属组，分组求解天然隔离。

### 1.3 录入上限校验（写库之前）

| 规则 | 常量 | 违规输出 |
|---|---|---|
| 整份分析亮斑总数 | `MAX_TOTAL_SPOTS = 48` | `亮斑总数为 N 个，超过整份分析上限 48 个…`，JSON 带 `code=limit_exceeded` 与 `limit.total_spots` |
| 每个共同来源组 | `MAX_GROUP_SPOTS = 16` | `第 g 组含 N 个亮斑（#编号…），共同候选来源如 D@/S@… 被 k 个亮斑共用，超过每组 16…请把该组拆成…`，JSON 带 `limit.oversized_groups` |

校验在表单/JSON 解析阶段、`Storage.create_analysis` 之前完成，因此**违规时整份分析
（含照片、亮斑）一条记录都不会写入**；新建页 JS 也用同样的并查集口径做提交前拦截。

## 2. 目录结构

```
/workspace
├── app.py                     # 启动入口（python app.py，监听 0.0.0.0:8000）
├── requirements.txt           # 运行依赖（Flask 3.1.3）
├── requirements-dev.txt       # 测试依赖（pytest 9.2.0）
├── Dockerfile                 # python:3.12-slim 镜像（入口与本地运行完全一致）
├── docker-compose.yml         # Compose 服务 + 命名卷 astro-data:/data + 健康检查
├── pytest.ini
├── scripts/
│   ├── verify_demo.py         # 原有 24 项端到端实测（两条核心链路，纯标准库）
│   ├── verify_compare.py      # 本轮 52 项新功能实测（上限/因子计数/对照/更新/退回）
│   └── verify_ui_browser.js    # Puppeteer 真实浏览器 22 项 UI 实测（可配置路径）
├── docs/screenshots/          # 浏览器实测截图（对照面板、收起、冲突保留、48 组合等）
├── astro/
│   ├── solver.py              # 建图/并查集分组/组内 DFS 枚举/乘积投票/上限/对照构造
│   ├── storage.py             # SQLite 表结构与读写（分析/照片/亮斑/标记）
│   ├── forms.py               # 三种提交格式解析、严格整数、48/16 上限与分组校验
│   ├── web.py                 # Flask 工厂、页面路由、JSON API、对照接口、尺寸分级
│   ├── templates/
│   │   ├── base.html / index.html / new.html / detail.html / 404.html
│   │   └── _compare.html      # 两套解释对照面板的 Jinja 宏（无 JS 深链渲染）
│   └── static/
│       ├── style.css          # 含对照面板/分组清单/高亮等样式
│       └── app.js             # 动态表单+分组预检；对照 fetch 渲染；标记后就地刷新与对账
└── tests/
    ├── conftest.py
    ├── test_solver.py         # 求解器 8 组用例（含 2^16 枚举压测）
    ├── test_web.py            # Flask 全流程 20 组用例（已更新为 48/16 新上限）
    └── test_compare_limits.py # 本轮新增 19 组：分组/上限/乘积等价/对照/API/UI 数据
```

## 3. Docker Compose 启动（推荐交付方式）

```bash
# 在项目根目录（含 docker-compose.yml）
docker compose up --build -d
docker compose ps
docker compose logs -f astro-web
# 打开网页
open http://localhost:8000      # 或浏览器访问 http://<主机IP>:8000
```

- 容器内数据库路径 `ASTRO_DB=/data/astro.db`，由命名卷 `astro-data` 持久化；
  `docker compose down`（不加 `-v`）后记录保留；
- 内置 `GET /healthz` 健康检查（Compose 与 Dockerfile 均配置）；
- 停止：`docker compose down`；清除数据：`docker compose down -v`。

> **本开发沙箱内没有 docker/podman 二进制、没有 `/var/run/docker.sock`，且为非 root
> 账号，因此未能在沙箱内实际执行 `docker compose up --build`**；`docker-compose.yml`
> 已通过 YAML 解析校验，镜像构建内容仅 `requirements.txt + app.py + astro/`
> （新增的 `_compare.html` 与静态资源随 `COPY astro ./astro` 一起入镜像，无新增依赖）。
> 容器 CMD 与本地实测命令完全相同（`python app.py`），第 7 节的全部实测均在该同一入口
> 启动的真实 Flask 服务上完成。在有 Docker 的环境执行一次第 3 节命令即可完成交付确认。

本地直接运行（无 Docker 时）：

```bash
python3 -m pip install -r requirements.txt
python app.py
# 可用环境变量：ASTRO_DB=/path/astro.db PORT=8000 FLASK_SECRET_KEY=xxx
```

## 4. 网页使用流程（从详情页演示）

1. 首页点「新建分析」；填写标题与首张亮斑 `(x,y)`，「＋ 添加照片」加入重拍照片并填
   整数平移与坐标；可点「填入示例数据（3 照片 / 7 亮斑）」；计数器实时显示 `N / 48（每组 ≤ 16）`，
   提交前 JS 用并查集预检总数与每组规模，超限弹窗指出个数/组号且不提交。
2. 提交后进入**详情页**，顶部依次给出：亮斑总数、**精确最少来源数**、
   **精确最简解释总数（组数乘积，千分位）**、建议遮蔽数、待查数、已生效标记数；
   下方「计数口径」说明乘积/折算规则；每张来源卡片的票数为全局精确 `V/T`。
3. **待查坏点卡片**上有「🔀 对照两套完整解释（一套用该点 · 一套不用）」按钮：
   - 点击后（JS fetch；无 JS 时是 `?kind=D&x=&y=` 深链，服务端直接渲染同一面板）
     展开对照面板：方案 A（含选定点，选定点带标记与描边）与方案 B（不含，差异来源高亮），
     两列都是覆盖全部亮斑的**完整**最简解释，并附「组外保持一致的来源」绿色区块与
     本组差异明细；面板元信息显示所在组、组内亮斑编号、当前 `M/T` 与该点票数。
4. 在来源卡片上选证据（坏点默认暗场照、星点默认星图）并点「定为必用 · 重算」或
   「排除 · 重算」：
   - **成功**：页面用最新详情 HTML 就地重绘清单/统计/标记表（不整页重载）；
     若对照开着，自动按新标记重新取数渲染 —— 改的是其他组时，组外一致来源会随之变化；
     若被比较点已不再待查，对照收起为绿色提示条，说明新判定（如
     「当前判定为建议遮蔽（每套最简解释都需要）（1/1）」），并滚动高亮对应卡片。
   - **冲突（409）**：顶部出现红色退回横幅（含冲突亮斑与原因、未写入说明），
     **不替换详情 DOM、不重新拉取对照**，因此原清单与已打开的对照原样保留；
     无 JS 时表单走整页 409 退回页。
5. 「已生效标记」表/卡片可单条撤销或一键清除（JS 同样就地刷新并对账对照；
   无 JS 时为 303 整页跳转）；「全部最简解释清单」按组展开，≤16 斑还额外给出
   跨组组合后的全局前 100 套。

## 5. JSON API

```bash
# 创建（JSON / 隐藏 data=JSON / 扁平表单三种形态；超限返回 400 + code=limit_exceeded）
curl -s -X POST http://localhost:8000/api/analyses \
  -H 'Content-Type: application/json' -d @payload.json

# 详情：≤16 斑 -> result/baseline 含完整 covers（与旧版同构，cover 项字段不变）；
#       >16 斑 -> result/baseline 只含汇总（无 covers），result.groups 为分组计数
curl -s http://localhost:8000/api/analyses/1

# 待查点两套对照（GET 或 POST 均可；kind/x/y 或兼容 source=D@(500,500)）
curl -s "http://localhost:8000/api/analyses/1/compare?kind=D&x=500&y=500"
curl -s -X POST http://localhost:8000/api/analyses/1/compare \
  -H 'Content-Type: application/json' -d '{"kind":"D","x":500,"y":500}'
# 返回关键字段：
#   pending=false 表示该点在当前标记下已不是待查（前端据此收起）；
#   with.sources / without.sources 为两套完整解释（含 key/label/in_selected_group/diff）；
#   outside_shared 为组外两套完全一致的来源；only_with/only_without/inside_shared 为差异明细。

# 标记（冲突 409，载荷含 conflict 与 current_result 汇总）
curl -s -X POST http://localhost:8000/api/analyses/1/markings \
  -H 'Content-Type: application/json' \
  -d '{"source_kind":"D","source_x":500,"source_y":500,"decision":"required","evidence":"dark"}'
curl -s -X DELETE http://localhost:8000/api/analyses/1/markings/2
```

`GET /api/analyses/<id>` 与创建响应中新增 `limits`：
`{"max_total_spots":48,"max_group_spots":16,"full_result_max_spots":16,"group_cover_page_cap":100}`。
标记成功/冲突响应里的 `result`/`current_result` 同样按 16 斑阈值分级。

页面路由（非 `/api`）保持不变：`POST /analyses`、`GET /analyses/<id>`
（支持 `?kind=&x=&y=` 对照深链）、`POST /analyses/<id>/markings`、
`POST /analyses/<id>/markings/<mid>/delete`、`POST /analyses/<id>/markings/clear`、
`POST /analyses/<id>/delete`。

## 6. 测试与实测记录（2026-12-07，本机 Python 3.11 + Flask 3.1.3 + 临时 SQLite）

### 6.1 自动化测试

```bash
PYTHONPATH=/tmp/pylibs:. python3 -m pytest -q
# 结果：47 passed
```

- `tests/test_solver.py`（8 组）：富样例分类、单斑歧义、必用/排除、共享星点强制双坏点、
  双端排除冲突、16 互斥亮斑枚举 2^16、空分析；
- `tests/test_web.py`（20 组）：页面/健康检查、创建与分类、待查转遮蔽、中文别名、
  冲突退回不入库、HTML 409 页、撤销/清除、扁平表单与 data-JSON、
  **49 总数超限（报 49/48 且不入库）、17 同组超限（指出第 1 组且不入库）、
  48 互斥斑返回汇总且 T=2^48、票数 2^47**、非整数/空亮斑/未知来源/删除；
- `tests/test_compare_limits.py`（19 组，新增）：48/16 常量与边界、49 违规结构、
  17 平行边组、16 共享组放行、组编号顺序、富样例因子计数不变、跨组票数乘积、
  25 组随机小图因子票数与物化覆盖逐票等价、对照两套完整性/组外一致/标记遵守/
  未知键/48 组合瞬时对照/16 边 56 套本地覆盖的连通树对照、对照 API（含别名与 POST）、
  标记后 `pending=false`、冲突载荷保留 current_result、深链面板、大分析页面千分位总数。

`python -m py_compile astro/*.py app.py` 与 `node --check astro/static/app.js` 均通过。

### 6.2 对运行中服务的端到端脚本（纯标准库）

```bash
python app.py &                      # 或 docker compose up
python3 scripts/verify_demo.py http://127.0.0.1:8000
# 结果：24/24 项断言通过（原有两条核心链路无回归）

python3 scripts/verify_compare.py http://127.0.0.1:8000
# 结果：52/52 项断言通过
```

`verify_compare.py` 实测关键输出：

```
[PASS] 49 亮斑创建返回 400；错误信息报出 49 与上限 48；code=limit_exceeded；超限未入库
[PASS] 17 亮斑同组返回 400；错误指出「第 1 组…17…上限 16…拆分」；oversized_groups[0].spot_count=17
[PASS] 48 互斥亮斑：result 无 covers、factorized=true、48 组；M=48、T=281474976710656=2^48
[PASS] D@(0,7000) 全局票数 140737488355328/281474976710656 = 2^47/2^48
[PASS] 48 组合下对照接口 200 且 <2s（实际 0.014s）；A/B 各 48 源、覆盖全部边；
       组外 47 源完全一致，对称差恰为该边两端
[PASS] 富样例 D@(500,500) 对照：A={D120,D500,S300}，B={D120,S300,S(490,505)}，
       组外一致恰为 D@(120,80)+S@(300,200)
[PASS] Mega 夹具（16 边连通树组，本地 56 套 × 32 个孤立单斑组）：
       M=40，T=240518168576 = 56 × 2^32，33 个组，汇总无 covers；
       树组待查点对照 0.021s，两套均覆盖 48 斑，对称差只落在树组内；
       孤立点对照对称差恰为该边两端、组外一致 39 源
[PASS] D500 暗场必用后对照 pending=false/status=recommended(1/1)，清单 T 收敛为 1；
       单斑双重排除 409，current_result 保留唯一 S 解释，被退回标记不入库
=== 新功能实测汇总 === 52/52 项断言通过
```

求解器直测性能（`python3 -I` 临时脚本，本机）：48 互斥斑 `solve` ≈ 0.005s、
`build_comparison` ≈ 0.001s；120 个随机 16 边图（含单连通组）组内枚举总计 0.14s
（最慢 3.3ms，最大本地套数 30；固定种子的 16 边随机树可达 56 套）。

### 6.3 真实浏览器 UI 实测（Puppeteer + Chromium 131）

```bash
# 沙箱内：npm i puppeteer（/tmp/uitest），下载 Chromium 与 Debian 运行库、中文字体后：
PUPPETEER_MODULE=/tmp/uitest/node_modules/puppeteer \
CHROME_BIN=/tmp/pupcache/chrome/linux-131.0.6778.204/chrome-linux64/chrome \
CHROME_LD_LIBRARY_PATH=/tmp/chromelibs/usr/lib/x86_64-linux-gnu:/tmp/chromelibs/lib/x86_64-linux-gnu \
FONTCONFIG_FILE=/tmp/fonts/fonts.conf SHOT_DIR=/tmp/shots \
node scripts/verify_ui_browser.js
# 结果：22/22 项断言通过（exit 0）
```

覆盖并留证（截图见 `docs/screenshots/`）：

- `compare_rich_two_covers.png`：点击 D@(500,500) 对照后，面板两列完整解释、
  选定点描边+标签、差异源高亮、绿色组外一致区块；
- `after_required_collapsed.png`：同一点暗场「必用」后，绿色收起提示显示新判定
  「建议遮蔽（…）（1/1）」，卡片迁入建议遮蔽区并带暗场必用徽标与高亮，
  统计变为 M=3/T=1/建议 2/待查 0/标记 1；
- `conflict_banner_compare_kept.png` / `conflict_panel_preserved.png`：
  双组样例中先排除另一组 D@(2,2)（对照自动更新为组外 `星点@(2,2)`、计数 2 套 1/2），
  再排除 S@(2,2) 触发 409；红色退回横幅出现，而 D@(1,1) 对照面板与更新后口径原样保留，
  API 确认仅 D2 排除一条标记入库；
- `large_48_compare_2p48.png`：48 互斥斑详情页统计显示 `281,474,976,710,656`，
  对照 A/B 各 48 芯片、票数 `140,737,488,355,328/281,474,976,710,656`、组外 47 源一致；
- `new_form_48_16.png` / `new_form_group17_guard.png`：新建页 48/每组 16 文案与计数器；
  动态凑 17 个同坐标亮斑后提交被前端拦截，弹窗指明「第 1 组…17…上限 16…拆分」且未跳转。

服务访问日志中除预期的 400/409 探测外全部为 200/201/303，无 Traceback。

## 7. 已实现 / 已验证 / 余项

### 已实现（本轮改动）

- **因子化求解器**（`astro/solver.py`）：并查集连通分组；组内 DFS 枚举全部受约束
  最小覆盖；精确乘积解释总数与全局票数（大整数）；≤16 物化全局覆盖保兼容，
  >16 只保留汇总/分组；新增 `check_limits`/`LimitViolation` 与 `build_comparison`
  两套完整对照构造（组外固定同一选择）。
- **新上限与报错**（`forms.py` + `web.py` + 前端）：总数 48、每组 16；
  总数违规报个数、组违规给出组号/亮斑编号/共用来源与拆分建议；结构化 JSON 细节；
  解析阶段拒绝、整份不入库；新建页 JS 同口径预检与实时计数。
- **详情页对照体验**（`detail.html` + `_compare.html` + `app.js` + `style.css`）：
  精确统计条与计数口径；待查卡片对照按钮；双列完整解释 + 组外一致 + 差异明细；
  标记成功后就地重绘清单并刷新已开对照；点不再待查即收起并高亮新卡片；
  409 冲突不动 DOM，清单与对照保留；撤销/清除同样就地刷新；无 JS 深链/整页回退齐备。
- **JSON 分级与对照 API**：≤16 返回原完整结果（cover 字段形状不变），>16 仅汇总+分组；
  新增 `/api/analyses/<id>/compare`（GET/POST，`kind/x/y` 与 `source=D@(x,y)` 别名）；
  响应附 `limits`；标记/冲突载荷按同样规则分级。
- **测试与实测资产**：47 个 pytest 全绿；`verify_demo.py` 24/24 无回归；
  新增 `verify_compare.py` 52/52；新增 `scripts/verify_ui_browser.js` 真实浏览器 22/22；
  关键截图归档于 `docs/screenshots/`；README 全面更新。

### 已验证

- 47 passed；两个 HTTP 端到端脚本合计 76 项断言通过；真实 Chromium UI 22 项通过；
- 大量组合：2^48（48 单斑组）与 56×2^32（16 边连通树 + 32 孤立组）下，
  计数精确、对照正确且为毫秒级，未展开跨组笛卡尔积；
- 改标记后的三条路径（被比较点转遮蔽→收起；他组标记→对照更新；冲突→保留）
  均在真实浏览器中操作并截图确认；
- Compose YAML 解析通过；Python/JS 语法检查通过；所有页面/静态/API 在运行服务上实测。

### 余项 / 环境限制

- **未在本沙箱实际执行 `docker compose up --build`**：环境无 docker/podman 二进制、
  无 daemon socket、非 root 且无法安装运行时；Compose/Dockerfile 未改启动契约，
  已用与 CMD 相同的 `python app.py` 完成全部功能与浏览器实测。请在有 Docker 的环境
  执行 `docker compose up --build -d` 做一次构建确认（预期直接成功）。
- 浏览器实测使用自行下载的 Chromium 131 + 抽取的 Debian 运行库 + 文泉驿字体，
  且受限容器中新无头模式崩溃、改用 `--headless=old --single-process`；
  常规桌面/CI 环境用标准 Puppeteer（`npm i puppeteer` 后
  `node scripts/verify_ui_browser.js`）即可，脚本已支持环境变量覆盖路径与模式。
- 仍使用 Flask 内置开发服务器（题目网页/Compose 场景足够）；高并发生产可加 gunicorn
  并把 CMD 改为 `gunicorn -w 1 -t 60 --bind 0.0.0.0:8000 app:app`（SQLite 低频写入单 worker）。
- 未实现照片图片/暗场图/星图文件解析；「暗场照/星图」仍作为标记**证据类型**录入，
  来源坐标由人工填齐，符合题目给定数据入口。
- 本轮未做 git 提交（按约定仅在用户明确要求时提交）；工作区改动均在当前分支工作树中。
