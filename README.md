# 海外短剧矩阵分发系统

面向海外短剧的 Facebook 矩阵分发平台：服务端负责剧集素材、主页账号、发布计划、运营策略与数据看板；客户端拆分为 **选剧程序** 与 **发布程序**，分别负责素材拉取上传和浏览器自动发布。

线上地址：<https://wp.1024byte.net>

---

## 架构

```mermaid
flowchart LR
    subgraph 上游
        A[上游短剧平台]
    end

    subgraph 中心机
        P[选剧程序 wangpai-pull.exe]
    end

    subgraph 云电脑
        R1[发布程序 wangpai-publish.exe]
        R2[发布程序 ...]
        RN[发布程序 ...]
    end

    subgraph Cloudflare
        W[Worker + Hono\nwp.1024byte.net]
        D[(D1 数据库)]
        S[(R2 素材与下载)]
        AI[Workers AI 文案]
    end

    A -->|登录拉取剧集/封面/前3集| P
    P -->|上传素材 + 登记剧集| W
    W --> D
    W --> S
    W --> AI
    W -->|下发发布任务| R1
    W -->|下发发布任务| R2
    W -->|下发发布任务| RN
    R1 -->|浏览器自动发布 Reel| FB[Facebook 主页]
    RN --> FB
```

- **服务端**：Cloudflare Workers + Hono，D1 存业务数据，R2 存封面/视频/客户端安装包，Workers AI 生成文案。
- **选剧程序**：部署在 1 台中心机器，登录上游拉取剧集素材并上传服务端，带上传状态与断点重试。
- **发布程序**：部署在多台云电脑，保留本地视频库、FB 主页管理、发布计划、Agent 自动发布、状态上报与运行日志。

---

## 功能一览

### 服务端

| 模块 | 说明 |
| --- | --- |
| 看板 | KPI、今日发布、发布计划概览、短链点击排行、素材缺口预警、机器状态（含 IP/在线/计划完成度）、客户端主页；全屏宽度、左右两屏翻页（按钮或方向键），180 秒自动局部刷新，支持全屏与字号缩放 |
| 剧集 | 素材列表、详情、多集视频、短链（剧集短链 + APP 短链）、文案 |
| 主页账号 | 仅管理 Facebook 主页与个人主页；按机器归属，支持批量同步 |
| 发布队列 | 人工计划、逐条发布/失败重试、发布到 Facebook |
| 运营计划 | 多套计划模板（阶段、时段、发布时区、全部/指定剧集），账号选择模板后每日自动生成次日任务；展示素材剩余与 7 天需求 |
| 发布策略 | 发布时段、每日上限、间隔抖动、新号限额、连续失败暂停与冷却、上报间隔，客户端不可覆盖 |
| 告警通知 | 群机器人 Webhook（飞书/钉钉/企微），机器离线超时、账号连续失败暂停时推送 |
| 操作审计 | 记录策略修改、模板增删改、账号计划暂停/恢复、手动发布、机器凭证管理等关键操作 |
| 运行日志 | 客户端日志上传，按机器/时间筛选，保留 30 天，自动清屏前强制上传 |
| 机器凭证 | 每台客户端独立 Token，同名机器不同实例注册返回 409，记录最近 IP |
| 下载页 | 发布程序/选剧程序安装包、`version.json` 自动更新清单 |
| 操作手册 | 内置使用与排障文档 |

### 客户端

| 程序 | 角色 | 主要能力 |
| --- | --- | --- |
| `wangpai-pull.exe` | 选剧 | 登录上游平台、拉取剧集/封面/前 3 集、自动上传服务端、上传状态与重试 |
| `wangpai-publish.exe` | 发布 | 本地视频库、FB 主页管理、发布计划、Agent 自动领取任务、Playwright 自动发布 Reel、状态上报、运行日志 |

客户端特性：

- 单文件 Python/Tkinter，PyInstaller onefile 打包。
- Playwright 持久化浏览器环境，每个主页可复用同一环境目录。
- 机器级凭证：首次用主 API Token 注册，换取独立机器 Token；重置后自动重新注册。
- 上传去重：上传前查询服务端同名同大小素材，命中则只补元数据、跳过文件传输，节省上行带宽。
- 日志：本地 `.state/logs/*.log` + `pending.jsonl`，批量上传成功后才清除待传队列；界面 2000 行自动清屏。
- 自动更新：按角色读取 `version.json` 的 `publish` / `pull` 条目。

---

## 目录结构

```
.
├── cf/                         # Cloudflare Worker 服务端
│   ├── src/
│   │   ├── index.ts            # 路由与 API
│   │   ├── data.ts             # 数据访问、策略、运营计划生成
│   │   ├── views.ts            # 服务端渲染页面与内置手册
│   │   ├── planner.ts          # AI 规划文案
│   │   └── auth.ts             # 会话、Token 与用户
│   ├── migrations/             # D1 迁移（0001–0018）
│   ├── scripts/upload-assets.mjs
│   ├── wrangler.jsonc
│   └── package.json
├── client/                     # Windows 客户端
│   ├── wangpai_client.py       # 单文件主程序
│   ├── entry_pull.py           # 选剧程序入口
│   ├── entry_publish.py        # 发布程序入口
│   └── requirements.txt
├── .gitignore
└── README.md
```

---

## 快速开始（服务端）

### 1. 准备

- Node.js 20+
- Cloudflare 账号，已登录 Wrangler：`npx wrangler login`
- 一个用于访问的域名（可选，也可先用 `workers.dev`）

### 2. 安装与创建资源

```bash
cd cf
npm install
npx wrangler d1 create wangpai_mvp
npx wrangler r2 bucket create wangpai-assets
```

把 `d1 create` 输出的 `database_id` 填入 `wrangler.jsonc`；按需修改 `routes` 中的自定义域。

### 3. 执行迁移

```bash
npm run db:migrate
```

### 4. 配置密钥

```bash
npx wrangler secret put ADMIN_EMAIL      # 首次启动创建管理员
npx wrangler secret put ADMIN_PASSWORD
npx wrangler secret put UPLOAD_TOKEN     # 也可作为初始管理员密码兜底
npx wrangler secret put SESSION_SECRET   # 会话签名密钥
```

> 本地开发可把这些变量写入 `cf/.dev.vars`（已被 `.gitignore` 排除）。

### 5. 部署

```bash
npm run typecheck
npm run deploy
```

部署完成后访问域名，使用 `ADMIN_EMAIL` / `ADMIN_PASSWORD` 登录。

---

## 快速开始（客户端）

### 源码运行

```bash
cd client
python -m pip install -r requirements.txt
python -m playwright install chromium

python entry_pull.py       # 选剧程序
python entry_publish.py    # 发布程序
```

### 配置

客户端顶部填写：

| 字段 | 说明 |
| --- | --- |
| 服务器地址 | 默认 `https://wp.1024byte.net` |
| API Token | 服务端用户的 Token；多台客户端共用同一个 |
| 机器名 | 必须唯一（默认取 `COMPUTERNAME`），同名不同实例会被服务端拒绝 |

首次保存后会注册机器并换取独立机器 Token，保存在本地 `.state/`（不入库）。

### 打包 exe

```bash
pyinstaller --noconfirm --onefile --windowed --name wangpai-pull entry_pull.py
pyinstaller --noconfirm --onefile --windowed --name wangpai-publish entry_publish.py
```

安装包与更新清单上传至 R2：

```
downloads/wangpai-pull.exe
downloads/wangpai-publish.exe
downloads/wangpai_client.py
downloads/version.json
```

`version.json` 结构：

```json
{
  "version": "2026-12-11.1",
  "notes": "更新说明",
  "publish": { "version": "2026-12-11.1", "notes": "...", "url": "/download/wangpai-publish.exe" },
  "pull": { "version": "2026-12-11.1", "notes": "...", "url": "/download/wangpai-pull.exe" }
}
```

---

## 发布策略与防封号

策略由服务端统一维护，客户端每 5 分钟同步，本地不可修改：

| 规则 | 默认值 | 作用 |
| --- | --- | --- |
| 发布时段 | `09:00-12:00,18:00-22:00` | 按账号模板时区解释，窗口外不派单 |
| 每日上限 | 2 条/账号 | 与阶段/新号限额取最小值 |
| 发布间隔 | 10–30 分钟随机 | 同一账号两条任务之间等待 |
| 新号限额 | 前 3 天每天 1 条 | 降低新号风控 |
| 失败暂停 | 连续 3 次，冷却 120 分钟 | 自动暂停账号 |
| 上报间隔 | 300 秒 | 状态上报不可关闭 |

任务下发时会同时校验：策略窗口、`scheduled_at`、当日已发、新号限额、账号是否暂停。

---

## 账号运营计划

- **多套模板**：每套定义阶段（如 `3:1,7:2,14:3,0:2`）、每日时段、发布时区、剧集范围（全部或指定多部）。
- **账号选择**：新账号自动关联默认模板；运营计划页可为账号切换模板并设置开始日期。
- **每日生成**：客户端轮询任务或打开运营计划页时，自动生成次日任务；按剧集顺序追更，优先续更最近发布的剧，已发内容跳过。
- **时区**：任务按模板时区排期（默认美东），统一存为北京时间；页面同时展示市场时间与北京时间。
- **人工优先**：人工计划先占用当日名额，自动计划自动扣减。

---

## 主要 API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/assets/upload` | 上传素材（需用户 API Token）；`reuse=1` 时仅复用已有对象并补元数据 |
| GET | `/api/assets/stat` | 查询服务端是否已有同名素材及大小（上传去重） |
| GET | `/api/agent/jobs` | 领取发布任务（需机器 Token） |
| POST | `/api/agent/bind` | 绑定账号到机器 |
| POST | `/api/agent/result` | 上报发布结果 |
| POST | `/api/client/register` | 用主 Token 换取机器 Token |
| GET | `/api/client/policy` | 拉取发布策略 |
| POST | `/api/client/report` | 状态上报（含角色、IP） |
| POST | `/api/client/logs` | 批量上传运行日志 |
| GET | `/api/stats` | 统计数据 |

---

## 安全说明

- 不要提交 `.dev.vars`、`client/config.json`、`.state/`、客户端 Token 或管理员密码。
- API Token 等同账号权限；泄露后在「设置」页重置，并同步更新所有客户端。
- 机器名必须唯一；服务端按机器隔离账号、任务、日志与状态。
- R2 中的素材与安装包按用户目录隔离（`assets/u<id>/`）。

---

## 开发约定

- 服务端 TypeScript 严格模式，提交前执行 `cd cf && npm run typecheck`。
- 数据库变更一律新增 `cf/migrations/00xx_*.sql`，不要改动已应用的迁移。
- 页面使用服务端渲染（`views.ts`），不引入前端框架；交互脚本保持原生 JS。
- 客户端保持单文件主程序，新增功能按 `APP_ROLE` 区分选剧/发布两种模式。

---

## 许可证

本项目采用 **GNU Affero General Public License v3.0**（`AGPL-3.0-only`），完整文本见 [LICENSE](LICENSE)。

允许使用、修改和分发；如果修改后的程序通过网络向用户提供服务，必须按 AGPL-3.0 向这些用户提供对应源代码。
