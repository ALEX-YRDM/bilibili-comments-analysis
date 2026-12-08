# bilibili-comments-analysis（b站评论区成分分析器）

对 B 站**视频 / 动态**评论区做成分分析的本地工具。

它想回答的不是“怎么把评论爬下来”，而是：

- 评论的人是谁？（IP 属地、等级、性别、VIP、认证、粉丝牌成分）
- 大家在说什么？（热词、表情、复读、议题）
- 态度怎么样？（黑 / 白 / 灰、情绪、攻击性）
- 什么时候吵起来的？（时间线、爆发点）
- 最后产出一张可分享的报告。

## 样例报告

<a href="examples/1-117694502339576-e28ecaeb.png">
  <img src="examples/1-117694502339576-e28ecaeb.png" alt="评论区成分分析报告示例" width="760">
</a>

示例为导出的长图报告，包含黑白灰、IP 地图、热词、用户成分、时间线和代表评论；点击可查看原图。

## 安装

需要 Python 3.11+ 和 [uv](https://docs.astral.sh/uv/)。

```bash
uv sync
```

`uv sync` 已经包含 Web UI、大模型客户端和报告导出的 Python 依赖。

如果要导出 PNG/PDF，再安装一次 Chromium（只装一次）：

```bash
uv run playwright install chromium
```

配置 `.env`：

```bash
cp .env.example .env
# 编辑 .env：
# BILI_COOKIE=...          登录 Cookie，用于 IP 属地；建议用专用小号
# DEEPSEEK_API_KEY=...     可选；不填可以先用 Mock
# DEEPSEEK_MODEL=deepseek-flash
```

检查登录与 WBI：

```bash
uv run bca whoami
```

> Cookie 是账号登录凭证，不要提交、不要外传。本项目是个人研究工具，请低频、少量抓取；分享报告时建议使用 `--anonymize`。

## 推荐：Web UI

```bash
uv run bca serve --open
```

默认地址：`http://127.0.0.1:8765`。也可以指定数据库：

```bash
uv run bca serve --db data/bca.db --open
```

UI 里可以：

- 粘贴链接抓取视频/动态评论
- 高级选项调整条数、排序、子评论、速率
- 查看已抓目标，点击选择
- 估算成本、执行黑白灰分类（DeepSeek / Mock / Ollama）
- 生成 HTML + PNG/PDF 报告，并在页面内预览
- 查看任务进度、日志，取消正在运行的任务

说明：

- UI **只监听 127.0.0.1**，没有登录鉴权，不要暴露到公网。
- Cookie 和 API key 不在 UI 里填写；修改 `.env` 后需要重启 `bca serve`。
- 没有 Cookie 时抓取仍可用，但 IP 属地会缺失；没有 DeepSeek key 时可以先用 Mock 看流程。
- 生成的文件在 `out/ui/`，报告 HTML 是自包含的。

## 命令行（CLI）

### 抓取

```bash
# 动态；默认只抓根评论
uv run bca fetch "https://t.bilibili.com/1279158775411900416" \
  --limit 2000 --mode time

# 视频（BV/av 都支持）
uv run bca fetch "https://www.bilibili.com/video/BV1xx411c7mD" \
  --limit 5000 --mode time

# 同时抓子评论（总上限 2000，每个 root 最多 100 条）
uv run bca fetch "<url>" --with-replies --reply-limit 2000 --reply-cap 100

# 中断后继续
uv run bca fetch "<url>" --resume
```

常用参数：

| 参数 | 默认 | 说明 |
|---|---|---|
| `--limit/-l` | 2000 | **根评论**上限；`0` = 不限 |
| `--mode/-m` | hot | `hot`=最热，`time`=最新 |
| `--with-replies` | off | 抓取子评论；不加则只抓根评论 |
| `--reply-cap` | 100 | 每个 root 的子评论上限；仅 `--with-replies` 时生效；`0`=不抓 |
| `--reply-limit` | 2000 | 子评论总上限；仅 `--with-replies` 时生效；`0`=不抓 |
| `--resume` | off | 从上次游标继续 |
| `--rate` | 1.0 | 每秒请求数；建议 ≤1.5 |

**关于递归层数：** B 站子评论接口返回同一 root 下的扁平列表，没有“只取 N 层”的参数，层级靠 `parent` 还原。所以不需要 `--depth`：默认只抓根评论，加 `--with-replies` 才抓子评论；抓 2 层和 5 层的请求成本一样。真正控制成本的是 `--reply-cap` / `--reply-limit`，报告里的“回复层级”会自动统计实际深度。

**关于子评论上限：** `--reply-cap` 是每个 root 的硬上限，`--reply-limit` 是所有 root 的总预算。默认 100 是为了避免单个高回复 root 吃掉全部请求；看整体氛围时 100~300 通常够用。子评论接口按时间返回，cap 取到的是前 N 条，不是按赞排序；`--reply-cap 0` 表示不抓，不是无限。

**关于采样：** `hot` 模式偏向高赞/可见/有争议的评论，`time` 模式偏向最新。两者都不是观众随机样本。做“整体氛围”时建议用 `time` 模式并明确样本量；做“神评”时用 `hot`。

### 黑 / 白 / 灰分类

```bash
# 先估算成本，不调用 API
uv run bca classify 11:418083023 --db data/bca.db --dry-run --force

# DeepSeek（需要在 .env 里设置 DEEPSEEK_API_KEY）
uv run bca classify 11:418083023 --db data/bca.db \
  --provider deepseek --batch 25 --concurrency 4

# 没有 key 时先跑通流程（关键词规则，仅用于演示）
uv run bca classify 11:418083023 --db data/bca.db --provider mock

# 本地 Ollama（OpenAI 兼容）
uv run bca classify 11:418083023 --db data/bca.db \
  --provider ollama --no-json-mode
```

分类是**一批 25 条评论一次请求**，默认最多 4 批并发；`--batch` / `--concurrency` 可调。结果按 `(rpid, content_hash, model, prompt_ver)` 缓存，重跑只处理新增/未分类评论。分类只发送评论文本（含父评论上下文），不发送昵称/mid。

> **注意 Token 费用消耗**：分类会调用大模型并按输入/输出 token 计费；建议先用 Web UI 的“估算成本”或 CLI 的 `--dry-run` 确认，再全量运行。

标签口径：

| 标签 | 含义 |
|---|---|
| `support`（白） | 支持、认同、维护、夸赞作者/内容 |
| `oppose`（黑） | 反对、批评、嘲讽、攻击作者/内容 |
| `neutral`（灰） | 中性陈述、提问、建议、玩梗 |
| `off_topic`（灰） | 与目标无关：聊其他选手/主播、广告、打卡 |
| `unclear`（灰） | 信息不足、反讽无法判断、纯表情/复读 |

人工修正某条评论：

```bash
uv run bca correct 326368420416 --stance oppose --sentiment -2 \
  --note "人工核对" --db data/bca.db
uv run bca correct 326368420416 --clear --db data/bca.db
```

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

`--png` 生成一张长图（默认隐藏“完整数据表”，保留图表和结论）；`--pdf` 生成 A3 打印版。HTML 自包含 ECharts 和地图数据，可以离线打开，也支持浅色/深色切换。

### 增量 watch

```bash
# 每 10 分钟抓最新 30 条根评论，点赞数也会更新
uv run bca watch "<url>" --interval 10m --limit 30

# 需要子评论时
uv run bca watch "<url>" --interval 10m --limit 30 \
  --with-replies --reply-limit 500 --reply-cap 100

# 测试用：只跑 2 轮
uv run bca watch --latest --db data/bca.db --interval 1s --rounds 2 --limit 5
```

### 其他命令

```bash
uv run bca targets --db data/bca.db   # 列出已抓目标
uv run bca whoami                     # 检查 Cookie / WBI
```

## 数据与增量

数据默认写入 `data/bca.db`（SQLite，WAL 模式），可用 `--db` 指定。

- 以 `rpid` 为主键 upsert；重复抓取会更新点赞/回复数，不会重复插入。
- `first_seen_at` / `last_seen_at` 记录评论生命周期；`runs` 表保留每轮抓取。
- 删除检测只在**完整翻到 `is_end` 且 mode=time 的非 resume 运行**里做，且只标根评论；watch 单轮有 `--limit`，不会误标删除。
- 子评论默认不随 watch 抓取（新回复通常挂在旧 root 下）；需要时加 `--with-replies`。
- `--resume` 从上次游标继续；已抓过的子评论 root 不会重复抓（除非尚未抓完）。

表结构见 [`src/bca/store/schema.sql`](src/bca/store/schema.sql)。

## 报告包含什么

- **概览**：评论总数、根/子评论、去重评论者、IP 覆盖率、平均长度、复读占比
- **立场**：黑白灰比例、极化指数/争议度、立场地图、立场时间线、白/黑代表评论
- **地域**：中国省图 + 世界地图，条数/人数切换；世界地图上不易辨认的国家/地区用橙色圆点标出
- **热词**：jieba 分词词云 + 精确计数表；表情/emoji 统计
- **用户成分**：等级、性别、大会员、官方认证、粉丝牌 Top、UP 主互动
- **时间线**：按小时/天聚合的根/子评论堆叠面积图；峰值
- **回复层级**：1 层 / 2 层 / 3 层 / 4 层 / 5+ 层分布
- **复读 / 刷屏**：精确重复文案 Top
- **方法与局限**：采样偏差、IP 口径、AI 标注误差、不可见评论、地图数据来源

图表旁都配有可核对的数据表；`--anonymize` 会把评论者昵称哈希。

## 安全提醒

- 使用**专用小号**获取登录凭证；因风控、B 站规则导致的账号问题，本项目不负责。
- Cookie 放在 `.env`，不要提交、不要贴到 issue/聊天里。
- 工具不会打印 Cookie，也不会把它写进数据库。
- 请低频、少量抓取，不要传播原始用户数据。

## 开发

```bash
uv sync --extra dev
uv run pytest
uv run ruff check .
```

测试默认只使用本地 fixtures，不会发真实请求。

## 路线图

- **M1** 抓取底座：WBI、目标解析、根/子评论、SQLite、断点、CLI ✅
- **M2** 统计与报告：IP 地图、热词、用户成分、时间线、HTML + PNG/PDF ✅
- **M3** LLM 分类：DeepSeek 批量、缓存、人工修正、黑白灰、立场地图/时间线 ✅
- **M4** 增量与增强：基础 watch ✅；Web UI ✅；近似复读/水军、议题聚类、快照对比待做

## 接口与限制

- 根评论：`/x/v2/reply/wbi/main`（WBI 签名，20 条/页，`pagination_reply.next_offset` 游标）
- 子评论：`/x/v2/reply/reply`（20 条/页，扁平列表）
- 视频信息：`/x/web-interface/view`
- 动态信息：`/x/polymer/web-dynamic/v1/detail`（从 `basic.comment_type` / `comment_id_str` 得到评论 type/oid）
- IP 属地：`reply_control.location`，只在登录 + 2022-07-25 之后的评论出现
- 风控：WBI 错误为 -403；-352/-412/-509 需要降速和退避。工具默认 1 req/s，不建议开高并发。

## License

[MIT](LICENSE) © 2026 yrdm

第三方资源（ECharts、地图数据等）按各自许可证；详见 [`src/bca/report/assets/README.md`](src/bca/report/assets/README.md)。
