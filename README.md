# bilibili-comments-analysis（b站评论区成分分析器）

对 B 站**视频 / 动态**评论区做成分分析的本地工具。

目标不是"把评论爬下来"，而是回答几个问题：

- 评论的人是谁？（IP 属地、等级、性别、VIP、认证、粉丝牌成分）
- 大家在说什么？（热词、表情、复读、议题）
- 态度怎么样？（黑 / 白 / 灰、情绪、攻击性）
- 什么时候吵起来的？（时间线、爆发点）
- 最后产出一张可分享的报告图。

> 当前进度：**M4 基础能力**（DeepSeek 黑白灰、报告、基础 watch 增量）。
> 近似复读/水军、议题聚类、快照对比可继续加。

## 安全提醒

`real_request_response_example/request.md` 里包含完整的 `SESSDATA` / `bili_jct`，等同于账号登录凭证。

- 建议立刻在 B 站「退出所有设备」或改密，换一个**专用小号**重新取 Cookie。
- Cookie 放在 `.env`，不要提交、不要贴到 issue/聊天里。
- 工具不会打印 Cookie，也不会把它写进数据库；但抓包文件和 `.env` 需要你自己保管好。
- 本项目是个人研究工具。请低频、少量抓取，不要传播原始用户数据；分享报告时建议使用 `--anonymize`。

## 安装

需要 Python 3.11+ 和 [uv](https://docs.astral.sh/uv/)。

```bash
uv sync --extra dev
cp .env.example .env
# 编辑 .env，填入 BILI_COOKIE（整条浏览器 Cookie 最好）
```

要导出 PNG/PDF、接 DeepSeek、用 Web UI，再装对应 extras：

```bash
uv sync --extra dev --extra export --extra llm --extra ui
uv run playwright install chromium
```

检查登录与 WBI：

```bash
uv run bca whoami
```

如果提示未登录，IP 属地会缺失，且更容易触发风控。

## 快速看效果（合成数据，不访问 B 站）

```bash
uv run python scripts/seed_demo.py
uv run bca classify 11:999 --db data/demo.db --provider mock
uv run bca report 11:999 --db data/demo.db --out out/demo.html --png --open

# 或者直接开 Web UI
uv run bca serve --db data/demo.db --open
```

本地已生成的 `out/demo-stance.html` / `out/demo-stance.png` 就是这套流程的示例（`out/` 不进 git）。

## 用法

### 抓取

```bash
# 动态
uv run bca fetch "https://t.bilibili.com/1279158775411900416" \
  --limit 2000 --mode hot

# 视频（BV/av 都支持）
uv run bca fetch "https://www.bilibili.com/video/BV1xx411c7mD" \
  --limit 5000 --mode time

# 抓根评论 + 子评论（子评论总上限 2000，每个 root 最多 100 条）
uv run bca fetch "<url>" --with-replies --reply-limit 2000 --reply-cap 100

# 中断后继续
uv run bca fetch "<url>" --resume

# 增量轮询：每 10 分钟抓最新 30 条根评论，点赞数也会更新
uv run bca watch "<url>" --interval 10m --limit 30

# 测试用：只跑 2 轮
uv run bca watch --latest --db data/bca.db --interval 1s --rounds 2 --limit 5
```

常用参数：

| 参数 | 默认 | 说明 |
|---|---|---|
| `--limit/-l` | 2000 | **根评论**上限；`0` = 不限 |
| `--mode/-m` | hot | `hot`=最热（mode=3），`time`=最新（mode=2） |
| `--with-replies` | off | 抓取子评论；不加则只抓根评论 |
| `--reply-cap` | 100 | 每个根评论最多抓多少条子评论；仅 `--with-replies` 时生效；`0`=不抓 |
| `--reply-limit` | 2000 | 子评论总上限；仅 `--with-replies` 时生效；`0`=不抓 |
| `--resume` | off | 从上次游标继续 |
| `--rate` | 1.0 | 每秒请求数；建议 <=1.5 |
| `--keep-raw` | off | 保存每条评论的原始 JSON（体积大） |

**关于"递归层数"：** B 站子评论接口返回同一 root 下的**扁平列表**，没有“只取 N 层”的参数；层级靠 `parent` 还原。因此不需要也不提供 `--depth`：默认只抓根评论，加 `--with-replies` 才抓子评论。抓 2 层和 5 层的请求成本一样，真正控制成本的是 `--reply-cap` / `--reply-limit`；报告里的“回复层级”会自动统计实际深度。

**关于子评论上限：** `--reply-cap` 是每个 root 的硬上限，`--reply-limit` 是所有 root 的总预算。默认 100 是为了避免单个高回复 root 吃掉全部请求；看整体氛围时 100~300 通常够用，想深挖某条 root 再单独调高。子评论接口按时间返回，cap 取到的是前 N 条，不是按赞排序。`--reply-cap 0` 表示不抓子评论，不是无限。

**关于采样：** `hot` 模式偏向高赞/可见/有争议的评论，`time` 模式偏向最新。两者都不是观众随机样本。做"整体氛围"时建议用 `time` 模式并明确样本量；做"神评"时用 `hot`。

### 生成报告

```bash
# 用 URL（会先解析一次目标）
uv run bca report "https://t.bilibili.com/1279158775411900416" \
  --out out/report.html --png --pdf --open

# 离线：直接用数据库里的 type:oid
uv run bca report 11:418083023 --db data/bca.db --out out/report.html

# 或者用最近一次抓取的目标
uv run bca report --latest --db data/bca.db --out out/report.html

# 分享前匿名化评论者昵称
uv run bca report --latest --anonymize --out out/shared.html
```

`--png` 会生成一张长图（默认隐藏“完整数据表”，保留图表和结论）；`--pdf` 生成 A3 打印版。
HTML 是自包含的（ECharts、地图 GeoJSON 都内嵌），可以离线打开；也支持浅色/深色切换。

### 黑 / 白 / 灰分类

```bash
# 先估算成本，不调用 API
uv run bca classify 11:418083023 --db data/bca.db --dry-run --force

# DeepSeek（需要在 .env 里设置 DEEPSEEK_API_KEY）
uv run bca classify 11:418083023 --db data/bca.db --provider deepseek --batch 25 --concurrency 4

# 没有 key 时先跑通流程（关键词规则，仅用于演示）
uv run bca classify 11:418083023 --db data/bca.db --provider mock

# 本地 Ollama（OpenAI 兼容；默认 http://localhost:11434/v1 + qwen3:8b）
uv run bca classify 11:418083023 --db data/bca.db --provider ollama --no-json-mode

# 只分类最近/最热的一部分；默认按点赞排序
uv run bca classify --latest --db data/bca.db --limit 1000 --order likes

# 人工修正某条评论；报告会优先使用修正
uv run bca correct 326368420416 --stance oppose --sentiment -2 --note "人工核对" --db data/bca.db
uv run bca correct 326368420416 --clear --db data/bca.db
```

分类结果按 `(rpid, content_hash, model, prompt_ver)` 缓存；重跑只处理新增/未分类的评论。
`--force` 会忽略缓存重新调用 API。分类只发送评论文本（含父评论上下文），不发送昵称/mid。

标签口径：

| 标签 | 含义 |
|---|---|
| `support`（白） | 支持、认同、维护、夸赞作者/内容 |
| `oppose`（黑） | 反对、批评、嘲讽、攻击作者/内容 |
| `neutral`（灰） | 中性陈述、提问、建议、玩梗 |
| `off_topic`（灰） | 与目标无关：聊其他选手/主播、广告、打卡 |
| `unclear`（灰） | 信息不足、反讽无法判断、纯表情/复读 |

报告会展示黑白灰比例、极化指数、争议度、立场地图、立场时间线、高频标签、白/黑代表评论。
AI 标注有误差，低置信度评论请结合原文；`bca correct` 可修正。

### Web UI

```bash
uv run bca serve --db data/bca.db --open
# 默认 http://127.0.0.1:8765
```

UI 里可以：

- 输入 URL 抓取（高级选项：条数、排序、深度、子评论上限、速率）
- 查看已抓目标
- 估算/执行黑白灰分类（DeepSeek / Mock / Ollama）
- 生成 HTML + PNG/PDF 报告，并在页面内预览

说明：

- UI **只监听 127.0.0.1**，没有登录鉴权，不要直接暴露到公网。
- Cookie 和 API key 不在 UI 里填写；改 `.env` 后需要重启 `bca serve`。
- 没有 Cookie 时抓取仍可用，但 IP 属地会缺失；没有 DeepSeek key 时可以先用 Mock 看流程。
- 生成的文件在 `out/ui/`，报告 HTML 是自包含的。

### 查看已抓目标

```bash
uv run bca targets
```

### 输出

数据默认写入 `data/bca.db`（SQLite，WAL 模式）。可用 `--db` 指定。

表结构见 [`src/bca/store/schema.sql`](src/bca/store/schema.sql)：

- `targets`：视频/动态元信息
- `comments`：评论（rpid 主键，`first_seen_at` / `last_seen_at` / `deleted_at`）
- `runs`：每次抓取
- `crawl_state`：游标/断点
- `reply_queue`：子评论抓取队列
- `classifications` / `corrections`：LLM 分类结果与人工修正（M3）

## 增量维护

- 以 `rpid` 为主键 upsert；重复抓取会更新点赞数、回复数等，不会重复插入。
- `first_seen_at` / `last_seen_at` 记录评论生命周期；`runs` 表保留每一轮抓取。
- `bca watch` 按时间序（mode=time，最新在前）反复抓第一页，适合跟踪实时新增评论和点赞变化。
- 删除检测只在**完整翻到 `is_end` 且 mode=time 的非 resume 运行**里做，且只标根评论；watch 单轮有 `--limit`、resume 只覆盖尾段，都不会误标删除。
- 子评论默认不随 watch 抓取（新回复通常挂在旧 root 下）；需要时加 `--with-replies --reply-limit N --reply-cap N`。
- `--resume` 会从上次游标继续；已经抓过的子评论 root 不会重复抓（除非尚未抓完）。

## 开发

```bash
uv run pytest
uv run ruff check .
```

测试默认只使用本地 fixtures（`real_request_response_example/response*.json`），不会发真实请求。

## 报告包含什么

- **概览**：评论总数、根/子评论、去重评论者、IP 覆盖率、平均长度、复读占比
- **立场**：黑白灰比例、极化指数/争议度、立场地图、立场时间线、白/黑代表评论
- **地域**：中国省图 + 世界地图，条数/人数切换；世界地图上不易辨认的国家/地区用橙色圆点标出；省份/海外 Top 表
- **热词**：jieba 分词词云 + 精确计数表；表情/emoji 统计
- **用户成分**：等级、性别、大会员、官方认证、粉丝牌 Top、UP 主互动
- **时间线**：按小时/天聚合的根/子评论堆叠面积图；峰值
- **回复层级**：1 层 / 2 层 / 3 层 / 4 层 / 5+ 层分布
- **复读 / 刷屏**：精确重复文案 Top；近似重复、水军评分在 M4
- **方法与局限**：采样偏差、IP 口径、AI 标注误差、不可见评论、地图数据来源

图表旁都配有可核对的数据表；`--anonymize` 会把评论者昵称哈希。

## 路线图

- **M1** 抓取底座：WBI、目标解析、根/子评论、SQLite、断点、CLI ✅
- **M2** 统计与报告：IP 地图、热词、用户成分、时间线、HTML + PNG/PDF ✅
- **M3** LLM 分类：DeepSeek 批量、缓存、人工修正、黑白灰、立场地图/时间线 ✅
- **M4** 增量与增强：基础 watch ✅；Web UI ✅；近似复读/水军、议题聚类、两次快照对比待做

## 接口与限制

- 根评论：`/x/v2/reply/wbi/main`（WBI 签名，20 条/页，`pagination_reply.next_offset` 游标）
- 子评论：`/x/v2/reply/reply`（20 条/页，扁平列表）
- 视频信息：`/x/web-interface/view`
- 动态信息：`/x/polymer/web-dynamic/v1/detail`（从 `basic.comment_type` / `comment_id_str` 得到评论 type/oid）
- IP 属地：`reply_control.location`，只在登录 + 2022-07-25 之后的评论出现
- 风控：WBI 错误为 -403；-352/-412/-509 需要降速和退避。工具默认 1 req/s，不建议开高并发。

## License

仅供个人学习/研究使用；请遵守 B 站用户协议与相关法律法规。
