# nbaPlayer

用 Python 自动生成 NBA 球员生涯数据曲线：将数据接口和 pyecharts 集成到 Flask 中，生成球员逐赛季得分 / 篮板 / 助攻 / 抢断 / 失误曲线，并给出赛季数、生涯场均与得分巅峰赛季等概要数据。主数据源已升级为 NBA 官方 stats.nba.com（经开源库 nba_api），并新增趋势、巅峰窗口、稳定性与双人对比等分析功能。

## 功能

1. 现役球员：30 支球队的球员名单查询，以及任意现役球员常规赛 / 季后赛生涯曲线
2. 历史巨星：14 位退役球星（乔丹、科比、姚明等）的常规赛 / 季后赛生涯曲线
3. 生涯概要：赛季数、场均得分 / 篮板 / 助攻、得分巅峰赛季，曲线下方附逐赛季数据表
4. 图表支持缩放（dataZoom）、图例、十字线提示，可通过 `color` 参数设置背景色
5. 发现接口：`/api/teams` 与 `/api/players/retired` 返回全部支持的球队与退役球星
6. 官方数据源：按英文全名或球员 ID 查询现役 / 历史球员（`/nba/player2`），数据来自 stats.nba.com，不依赖网页结构；带 1 小时进程内缓存
7. 数据分析：得分趋势（斜率）、连续 3 季巅峰窗口、最大单季涨 / 跌幅、稳定性（变异系数）、五项指标生涯最高；双人对比页与接口（`/compare`、`/api/analysis/compare`）含按生涯年份对齐的得分折线与五维雷达图

## 快速开始

推荐使用 Python 3.12 并在虚拟环境中运行。

```bash
pip install -r requirements.txt
python run.py            # 默认监听 127.0.0.1:5800，可用 HOST/PORT 覆盖
```

本地调试可设置 `NBA_DEBUG=1`（默认关闭 DEBUG）。

## 接口一览

| 接口 | 说明 | 示例 |
| --- | --- | --- |
| `GET /` | 首页（含快速开始链接） |  |
| `GET /nba/team?name=湖人` | 某球队现役球员名单（JSON） | 返回 球员名 -> 虎扑球员页 slug |
| `GET /nba/player?player=lebronjames-650.html&game=0` | 现役球员生涯曲线页 | `player` 取自球队名单接口的返回值 |
| `GET /retire/player?retire=乔丹&game=1` | 退役球星生涯曲线页 |  |
| `GET /api/teams` | 全部支持的球队（JSON） | 30 支 |
| `GET /api/players/retired` | 全部支持的退役球星（JSON） | 14 位 |
| `GET /lineChart?result=<JSON>` | pyecharts 曲线配置（兼容旧客户端） | `result` 必须是合法 JSON |
| `GET /nba/player2?name=LeBron James&game=0` | 官方数据源球员曲线页（英文全名或 ID） | 覆盖现役与历史球员，页面含数据分析 |
| `GET /api/analysis/player?name=LeBron James&game=0` | 单人数据 + 概要 + 分析（JSON） | 分析含趋势/巅峰窗口/稳定性/生涯最高 |
| `GET /compare?player1=LeBron James&player2=Stephen Curry&game=0` | 双人对比页 | 得分折线（按生涯年份对齐）+ 五维雷达 + 对比表 |
| `GET /api/analysis/compare?player1=..&player2=..&game=0` | 双人对比（JSON） | 五项场均、差值、领先者与双方分析 |
| `GET /api/sources` | 数据源清单（JSON） | 各源的角色、覆盖范围与注意事项 |

参数：`game` 0 = 常规赛、1 = 季后赛（其他值会返回 400）；`color` 可选，如 `color=%23f5f5f5`。

`/lineChart` 成功时返回 application/json 格式的 ECharts 配置根对象。result 最多 65536 个字符，data_list 最多 100 个赛季对象。球员页由服务端直接嵌入图表配置，不再回传整个赛季表。

其他 JSON 响应包含 `code`、`data`、`message`。参数错误返回 HTTP 400，上游请求或格式异常返回 502。旧客户端应按 HTTP 状态处理错误。生涯概要对有记录的赛季等权平均，缺失不计入平均值，零值保留。

以湖人詹姆斯为例：先打开 `http://127.0.0.1:5800/nba/team?name=湖人` 拿到球员 slug，
再访问 `http://127.0.0.1:5800/nba/player?player=lebronjames-650.html&game=0` 查看曲线。

## 项目结构

```
├── run.py               # 启动入口（HOST/PORT 环境变量）
├── config/              # 配置（NBA_DEBUG=1 开启调试）
├── app/
│   ├── api/             # 路由与视图
│   ├── data/            # 数据源 provider 层（nba_api 官方数据源、缓存、字段映射）
│   ├── analysis.py      # 趋势/巅峰窗口/稳定性分析与双人对比、对比图
│   ├── forms/           # 参数校验（WTForms）
│   ├── spider/          # 虎扑 / stat-nba 抓取（legacy）、球队与球星映射、曲线与概要计算
│   └── templates/       # 首页、球员曲线页与双人对比页
└── requirements.txt
```

旧接口仍从虎扑 NBA 和 stat-nba 获取数据。上游页面结构变化时抓取可能失效。

## 数据源说明

选型调研（2026-11）结论：候选源逐一核查后，主数据源选 stats.nba.com + 开源库
[nba_api](https://github.com/swar/nba_api)（MIT、无需密钥、持续维护）——一次调用
即返回某球员常规赛与季后赛的逐赛季场均。其他候选未选原因：balldontlie 现已要求
注册密钥且逐赛季场均仅付费最高档提供；data.nba.net 已下线；Basketball Reference
限流 20 次/分钟且季后赛逐赛季需自行聚合（可作后续备选）；ESPN 非官方 JSON 无稳定性
承诺（可作兜底）。完整清单见 `GET /api/sources`。

使用注意：

- stats.nba.com **对部分机房 IP 段（云服务器）不响应**且有限流。在这类网络环境
  部署时，请把超时调大或配置代理，并善用缓存：
  - `NBA_API_TIMEOUT`：单次请求超时秒数（默认 30）
  - `NBA_API_PROXY`：代理地址（如 `http://127.0.0.1:7890`，默认不用）
  - `NBA_API_CACHE_TTL`：进程内缓存秒数（默认 3600）
- 上游不可用时新接口返回 502（与参数错误 400 区分）；球员英文名查不到返回 400。
- 中途换队的赛季，上游会返回多行（含 TOT 合计行），provider 已按赛季去重保留 TOT。

## 查询和统计约定

- 单人参数 `name` 和双人参数 `player1`、`player2` 均支持完整英文名或 NBA 球员 ID。忽略大小写、首尾空格和重音。只输入姓氏不会自动选择球员。
- 查无此人返回 400，重名返回 409 和 `data.candidates`。选定 ID 后可使用 `/api/analysis/player?name=2544&game=0` 或 `/compare?player1=2544&player2=201939&game=0`。上游不可用时返回 502，响应不包含内部异常详情。
- 没有季后赛记录时，单人查询仍返回 200，`data_list` 为空。缺失指标在 JSON 中为 `null`。任意一人整项指标缺失时，比较表保留，雷达图不显示。
- 五项场均是各赛季场均值的等权平均，未按出场数加权。对比折线从两人各自在该比赛类型的首个参赛季起算，缺季留空。斜率使用实际年份间隔。
- 涨跌幅只比较相邻赛季，没有上涨或下跌时省略对应字段。优先展示连续三季的巅峰窗口，找不到时使用连续两季，数据不足时省略。
- 双人查询先校验两位球员，再并行请求。同一进程中同一球员的并发请求共用缓存加载结果，`NBA_API_CACHE_TTL=0` 可关闭缓存。

## 离线回归测试

在项目根目录执行 `python -m pip check` 和 `python -m unittest discover -s tests -v`。测试使用模拟的外部数据，不需要访问篮球数据服务。开发服务器仅供本地调试。

GitHub Actions 在每个 PR 和推送至 `master` 时，用 Python 3.12 分别在 Windows 和 Ubuntu 执行依赖检查与离线测试。
