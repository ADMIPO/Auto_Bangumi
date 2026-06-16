# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

AutoBangumi is an RSS-based automatic anime downloading and organization tool. It monitors RSS feeds from anime torrent sites (Mikan, DMHY, Nyaa), downloads episodes via qBittorrent, and organizes files into a Plex/Jellyfin-compatible directory structure with automatic renaming.

## Fork 信息（个人定制版）

这是 AutoBangumi 的**个人定制 fork**。

- **上游**：`EstrellaXD/Auto_Bangumi`（remote 名约定为 `upstream`）
- **定制分支**：`custom` —— 我的所有定制修改都在这里维护
- **更新策略**：定期 `rebase` 上游 `main`/release 分支来跟进官方更新

> ⚠️ **当前仓库尚未配置成上述结构**：`origin` 现在指向 `EstrellaXD/Auto_Bangumi`（即上游本身），没有 `upstream` remote，当前分支是 `main` 而非 `custom`。首次需先建立结构：
> 
> ```bash
> git remote rename origin upstream            # 把官方设为 upstream
> git remote add origin <我的 fork 地址>        # origin 指向自己的 fork
> git switch -c custom                          # 创建并切到 custom 分支
> git push -u origin custom
> ```

> 改动原则：保持**最小化、模块化**，尽量不大范围重写官方文件，以减少每次 rebase 的冲突面。新增逻辑优先放进新文件或独立函数，并在下方「已有定制修改」清单登记。

### 同步上游流程

```bash
git fetch upstream
# 审查上游变更（见下方"审查上游更新"约定）
git rebase upstream/main          # 或对应的 release 分支
# 解决冲突后重新构建镜像
docker compose build && docker compose up -d
```

### "审查上游更新"约定

当我要求 **"审查上游更新"** 时，对比 `custom..upstream/main`（`git log --oneline custom..upstream/main`、`git diff custom...upstream/main`），重点列出：

1. **与我已有定制修改冲突的 commit** —— 对照「已有定制修改」清单中登记的文件路径
2. **涉及 qB 交互（`module/downloader/`）和 RSS 解析（`module/rss/`、`module/parser/`）的变更**
3. **破坏性变更** —— DB 迁移（`schema_version` 自增）、配置项增删、API 契约变化、依赖大版本升级

## 部署环境

- **运行方式**：WSL2 (Ubuntu) + Docker。通过 `docker-compose` **本地构建**镜像（`image: my-ab:latest`），**不使用官方镜像**。
  - 仓库内**没有** `docker-compose.yml`（在宿主机本地维护，不入库以避免 rebase 冲突）。
- **持久化**：配置与数据通过 volume 挂载到宿主机 `./config`（→ `/app/config`）和 `./data`（→ `/app/data`）。
- **更新流程**：改完代码后 `docker compose build && docker compose up -d`。
- **下载器**：qBittorrent **5.2+**。⚠️ qB 5.x 的 WebUI API 认证行为与 4.x 不同（登录/Cookie 处理有变化），调试 qB 交互时优先怀疑认证层。相关代码见 `module/downloader/client/qb_downloader.py`。
- **网络**：容器需经**代理**访问外网 RSS 源；代理配置走 AutoBangumi 的 proxy 设置（`module/conf/`）。

## 已有定制修改

> 每次新增/修改定制功能后，在此登记：**文件路径 + 修改目的**。便于 rebase 时快速定位冲突点。改动后记得在回复中给出需要执行的重建/重启命令。

| 文件路径                                      | 修改目的                | 重建命令                         |
| ----------------------------------------- | ------------------- | ---------------------------- |
| module/downloader/client/qb_downloader.py | 兼容 qB 5.2+ 登录返回 204 |  |
| Dockerfile | 本地构建自带前端：新增 `webui-builder` 阶段 `pnpm build` 生成 `dist`，并写入 `module/__version__.py`（默认 `VERSION=custom`）。否则本地 `docker compose build` 缺 dist/版本号，main.py 走 DEV_VERSION 分支只重定向 `/docs`，WebUI 不显示。另：从上游 `pyproject.toml` 抽取 `BASE_VERSION` 一并写入 `__version__.py`（rebase 自动跟进），供版本迁移检查使用 | `docker compose build && docker compose up -d` |
| module/conf/config.py | 新增 `BASE_VERSION` 导入（缺失时回落 `VERSION`），配合下方 version_check | `docker compose build && docker compose up -d` |
| module/update/version_check.py | `VERSION` 为非 SemVer 定制串（如 `custom`）时，迁移判断回落到 `BASE_VERSION`（上游基线 SemVer），保留跨版本迁移触发语义、避免 `semver.parse('custom')` 崩溃 | `docker compose build && docker compose up -d` |
| module/manager/catchup.py（新文件） | 向后补全 + 弃坑检测：周期性走搜索接口找回滑出 RSS 窗口的剧集（随 `eps_complete` 开关启用，12h 一次）；番剧 14 天无新种子时经通知渠道推送弃坑预警。状态存 `data/catchup_state.json`。阈值为模块顶部常量。**补全种子无条件入种子表**（与 refresh_rss 一致）：登记信息来自搜索 feed、与 .torrent 抓取无关，故 `add_all` 不再受 `add_torrent` 返回值门控——qB 按 hash 判定重复（返回 False）时仍记账，否则该 URL 永不入库、每轮被反复空跑且不计入弃坑/越界统计。单测 `test/test_catchup.py` | `docker compose build && docker compose up -d` |
| module/core/sub_thread.py | rss_loop 中挂载 `catch_up_and_stall_check()` 钩子（2 行） | `docker compose build && docker compose up -d` |
| module/manager/collector.py | 修复合集不显示在首页的 bug：原 `if update(): add()` 逻辑反了，新收集番剧从不写入 bangumi 表；顺带给合集种子回填 `bangumi_id`。**可考虑提交上游** | `docker compose build && docker compose up -d` |
| module/parser/analyser/season_rollover.py（新文件） | 季度翻转检测：字幕组连续编号（如 S1E14 但 TMDB 显示 S1 只有 13 集）时翻转到正确季度并设置 episode_offset。在 RSS 建档与磁链解析入口调用。单测 `test/test_season_rollover.py` | `docker compose build && docker compose up -d` |
| module/rss/analyser.py | 在 torrents_to_data / torrent_to_data 建档时调用 apply_season_rollover（2 处 + import） | `docker compose build && docker compose up -d` |
| module/database/bangumi.py | 去重季度感知：_is_duplicate / find_semantic_duplicate 加入 season 比较（S2 不再被合并进 S1 条目）；match_torrent 集数范围路由：同长度匹配时按解析集数判定归属（续季条目偏移后集数 <1 则回旧条目，否则优先高季度），v2 等变体回退 torrent_parser 解析。**可考虑提交上游** | `docker compose build && docker compose up -d` |
| module/parser/analyser/offset_detector.py | 集数越界且存在后续季时给出具体的季度/集数偏移建议（原来只记录原因不给建议）；新增 `min_seen_episode` 参数与 `action` 字段——条目内已有本季范围内集数时建议 `split`（拆分续季新条目）而非条目级偏移。**可考虑提交上游** | `docker compose build && docker compose up -d` |
| module/core/offset_scanner.py | 不再硬编码 parsed_episode=1，改为从 torrent 表解析该番已见集数范围（max 供越界检测、min 供拆分判定）喂给检测器，并把建议 action 存库。**可考虑提交上游** | `docker compose build && docker compose up -d` |
| module/manager/season_split.py（新文件） | 季度拆分执行器：条目中途跨季（如金牌得主 S1E1-13 + 连续编号 14-15）时新建续季条目（season=目标季、episode_offset=-边界），溢出集种子改挂新条目（DB bangumi_id + qB ab 标签/保存路径，文件由下一轮重命名归位），旧条目清 needs_review；边界优先用扫描器建议，否则重查 TMDB；续季海报从溢出集的 Mikan homepage 重新解析（fetch_split_poster），失败回落旧海报。配套：models/bangumi.py + database/combine.py 加 `suggested_action` 列（迁移 v10，含清旧标记触发重扫）、database/bangumi.py set/clear_needs_review 存取 action、api/bangumi.py 加 `POST /api/v1/bangumi/split/{id}`、qb_downloader.py 加 torrents_remove_tags。单测 `test/test_season_split.py` | `docker compose build && docker compose up -d` |
| webui：types/bangumi.ts、api/bangumi.ts、components/ab-edit-rule.vue、i18n/*.json、test/mocks/api.ts（均小改） | 季度拆分前端：`suggested_action === 'split'` 时编辑框警示条的「自动检测」换成「拆分新季」按钮（避免误应用条目级偏移），成功后刷新列表 | `docker compose build && docker compose up -d` |
| module/manager/magnet.py（新文件） | 磁链解析任务流：暂停加入 qB 临时分类 `BangumiMagnet` → 等元数据（120s 超时，失败删种）→ 解析文件列表得覆盖集数 → 冲突检测 → new/complete/replace 执行（complete 用 filePrio 跳过已有集；replace 删旧规则+被覆盖集的种子和文件）。整季 RSS 的替换/补全也在此实现 | `docker compose build && docker compose up -d` |
| module/api/magnet.py（新文件）+ module/api/__init__.py | 磁链任务流 REST API（/api/v1/magnet/*），__init__ 注册路由（2 行） | `docker compose build && docker compose up -d` |
| webui：api/magnet.ts、store/magnet.ts、components/ab-magnet-jobs.vue、types/magnet.ts（均新文件）；components/ab-add-rss.vue、pages/index.vue、i18n/*.json（小改） | 磁链入口（添加框「RSS 订阅/磁力链接」页签，面向整季/多文件合集磁链；RSS 框粘贴磁链自动切到磁链页签）、右下角解析状态条（解析中/完成可点击/失败点击消失）、确认对话框（新建/替换/补全）；整季 RSS 收集冲突时footer 切换为替换/补全按钮 | `docker compose build && docker compose up -d` |
| webui：unocss.config.ts、package.json、pnpm-lock.yaml | 修复 Docker 构建失败：UnoCSS presetIcons 原配置 `cdn: 'https://esm.sh/'` 在构建期联网拉图标，容器无外网必挂。改为本地安装 `@iconify-json/carbon`、`@iconify-json/simple-icons`（devDependencies）并移除 cdn 配置，图标构建完全离线 | `docker compose build && docker compose up -d` |

## Development Commands

### Backend (Python)

```bash
# Install dependencies
cd backend && uv sync

# Install with dev tools
cd backend && uv sync --group dev

# Run development server (port 7892, API docs at /docs)
cd backend/src && uv run python main.py

# Run tests (testpaths=src/test, asyncio_mode=auto, so async tests need no decorator)
cd backend && uv run pytest
cd backend && uv run pytest src/test/test_xxx.py -v  # run specific test
cd backend && uv run pytest -m "not e2e"             # skip e2e tests (require Docker)

# Linting and formatting
cd backend && uv run ruff check src
cd backend && uv run black src

# Add a dependency
cd backend && uv add <package>

# Add a dev dependency
cd backend && uv add --group dev <package>
```

### Frontend (Vue 3 + TypeScript)

```bash
cd webui

# Install dependencies (uses pnpm, not npm)
pnpm install

# Development server (port 5173)
pnpm dev

# Build for production
pnpm build

# Type checking
pnpm test:build

# Unit tests (Vitest, happy-dom)
pnpm test

# Component development (Storybook on port 6006)
pnpm storybook

# Linting and formatting
pnpm lint
pnpm lint:fix
pnpm format
```

### 本地直接运行（不经 Docker，用于快速调试）

适合在 WSL 里直接跑后端验证逻辑，无需每次构建镜像：

```bash
cd backend && uv sync --group dev          # 装好依赖（含 dev 工具）
cd backend/src && uv run python main.py     # 完整后端，端口 7892，启动时会检查下载器连接

# 仅调试 UI / API（跳过下载器连接检查，无需 qB 在线）：
cd backend/src && uv run python dev_server.py
```

- 本地运行时配置默认落在 `backend/src/config/`，数据库在 `backend/src/data/data.db`（Docker 里则是挂载的 `/app/config`、`/app/data`）。
- `module/__version__.py` 在仓库中不存在，本地缺失时 `config.py` 回落为 `VERSION="DEV_VERSION"`（`backend/dev.sh` 也会自动生成它）。
- 前端需联调时另开终端 `cd webui && pnpm dev`（5173），通过 Vite 代理打到 7892。

### Docker

本地构建并运行（个人定制流程用 `docker compose`，下方为等价的原始命令）：

```bash
docker build -t my-ab:latest .
docker run -p 7892:7892 \
  -v ./config:/app/config -v ./data:/app/data \
  -e PUID=1000 -e PGID=1000 -e TZ=Asia/Shanghai \
  my-ab:latest
```

**Dockerfile 构建流程要点**（多阶段，基于 Alpine + `uv`）：

1. **builder 阶段**：`ghcr.io/astral-sh/uv:0.5-python3.13-alpine`。先只 `COPY pyproject.toml uv.lock` 再 `uv sync --frozen --no-dev`，把依赖装进 `/app/.venv` —— 这一层只在 lockfile 变化时失效，所以**改源码不会重装依赖**。之后才 `COPY backend/src ./src`。
2. **runtime 阶段**：`python:3.13-alpine`，装 `bash/su-exec/tini/tzdata`，从 builder 拷入 `.venv` 和源码。创建 `ab` 用户（uid/gid 911）。
3. **启动**：`ENTRYPOINT tini -- /entrypoint.sh`。`entrypoint.sh` 按 `PUID/PGID` 改 `ab` 用户、`chown` 后用 `su-exec` 降权执行 `python main.py`。
4. 暴露 `7892`，声明 `VOLUME ["/app/config", "/app/data"]`。
5. 默认环境变量：`PUID=1000 PGID=1000 UMASK=022 TZ=Asia/Shanghai`。

> 改了 `pyproject.toml`/`uv.lock` 才会触发依赖层重建；只改 Python 源码时 build 很快。

## Architecture

```
backend/src/
├── main.py                 # FastAPI entry point, mounts API at /api
├── module/
│   ├── api/               # REST API routes (v1 prefix)
│   │   ├── auth.py        # Authentication endpoints
│   │   ├── bangumi.py     # Anime series CRUD
│   │   ├── rss.py         # RSS feed management
│   │   ├── config.py      # Configuration endpoints
│   │   ├── program.py     # Program status/control
│   │   └── search.py      # Torrent search
│   ├── core/              # Application logic
│   │   ├── program.py     # Main controller, orchestrates all operations
│   │   ├── sub_thread.py  # Background task execution
│   │   └── status.py      # Application state tracking
│   ├── models/            # SQLModel ORM models (Pydantic + SQLAlchemy)
│   ├── database/          # Database operations (SQLite at data/data.db); dual sync+async engines
│   ├── rss/               # RSS parsing and analysis
│   ├── downloader/        # qBittorrent integration
│   │   └── client/        # Download client implementations (qb, aria2, tr)
│   ├── searcher/          # Torrent search providers (Mikan, DMHY, Nyaa)
│   ├── parser/            # Torrent name parsing, metadata extraction
│   │   └── analyser/      # TMDB, Mikan, OpenAI parsers
│   ├── manager/           # File organization and renaming
│   ├── notification/      # Notification plugins (Telegram, Bark, etc.)
│   ├── mcp/               # MCP server (SSE) mounted at /mcp; tools.py, resources.py, security.py
│   ├── update/            # Cross-version upgrade & data migration on startup
│   ├── checker/           # Health/connectivity checks (downloader, network)
│   ├── conf/              # Configuration management, settings
│   ├── network/           # HTTP client utilities
│   ├── utils/             # Shared helpers (bangumi_data, image cache, json_config)
│   └── security/          # JWT authentication + WebAuthn passkeys

webui/src/
├── api/                   # Axios API client functions
├── components/            # Vue components (basic/, layout/, setting/)
├── pages/                 # Router-based page components
├── router/                # Vue Router configuration
├── store/                 # Pinia state management
├── i18n/                  # Internationalization (zh-CN, en-US)
└── hooks/                 # Custom Vue composables
```

## Key Data Flow

1. RSS feeds are parsed by `module/rss/` to extract torrent information
2. Torrent names are analyzed by `module/parser/analyser/` to extract anime metadata
3. Downloads are managed via `module/downloader/` (qBittorrent API)
4. Files are organized by `module/manager/` into standard directory structure
5. Background tasks run in `module/core/sub_thread.py` to avoid blocking

## 关键模块定位（定制改动高频区）

| 关注点          | 主要文件                                                                                                                    | 说明                                                                                                                           |
| ------------ | ----------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| **RSS 解析**   | `module/rss/engine.py`、`module/rss/analyser.py`                                                                         | 拉取 RSS、解析条目、生成下载任务。`analyser` 把 RSS item 交给 parser 提取番剧信息                                                                    |
| **种子名解析**    | `module/parser/title_parser.py`、`module/parser/analyser/raw_parser.py`                                                  | 从种子标题正则解析出番名/季/集/字幕组；`analyser/` 下还有 tmdb/mikan/bgm/openai 等增强解析器                                                            |
| **重命名 / 整理** | `module/manager/renamer.py`、`collector.py`、`torrent.py`                                                                 | 计算目标路径、重命名、整理到 Plex/Jellyfin 结构                                                                                              |
| **qB 交互**    | `module/downloader/client/qb_downloader.py`                                                                             | qBittorrent WebUI API 客户端（⚠️ qB 5.x 认证差异在此）。抽象层 `module/downloader/download_client.py`；其它客户端 `aria2_/tr_/mock_downloader.py` |
| **下载路径**     | `module/downloader/path.py`                                                                                             | 下载/保存路径计算                                                                                                                    |
| **通知**       | `module/notification/manager.py` + `module/notification/plugin/`（`telegram/bark/server_chan/slack/wecom`）+ `providers/` | 各渠道插件，`manager` 负责分发                                                                                                         |
| **配置**       | `module/conf/`（含 proxy、下载器、RSS 等设置）                                                                                     | 改配置项时注意 rebase 冲突与 DB 迁移                                                                                                     |

## Code Style

- Python 3.13 (`requires-python >=3.13`). Black (88 char lines), Ruff (E, F, I rules; E501 and F401 ignored, max-complexity 10)
- TypeScript: ESLint + Prettier
- Run formatters before committing

## Git Branching

- `main`: Stable releases only
- `X.Y-dev` branches: Active development (e.g., `3.2-dev`)
- Bug fixes → PR to current released version's `-dev` branch
- New features → PR to next version's `-dev` branch

## Releasing a Beta Version

1. Update version in `backend/pyproject.toml`
2. Update `CHANGELOG.md` with the new version heading
3. Commit and push to the dev branch
4. Create and push a tag with the version name (e.g., `3.2.0-beta.4`):
   
   ```bash
   git tag 3.2.0-beta.4
   git push origin 3.2.0-beta.4
   ```
5. The CI/CD workflow (`.github/workflows/build.yml`) detects the tag contains "beta", uses the tag name as the VERSION string, generates `module/__version__.py`, and builds the Docker image

The VERSION is injected at build time via CI — `module/__version__.py` does not exist in the repo. At runtime, `module/conf/config.py` imports it or falls back to `"DEV_VERSION"`.

## Database Migrations

Schema migrations are tracked via a `schema_version` table in SQLite. To add a new migration:

1. Increment `CURRENT_SCHEMA_VERSION` in `backend/src/module/database/combine.py`
2. Append a new entry to the `MIGRATIONS` list: `(version, "description", ["SQL statements"])`
3. Migrations run automatically on startup via `run_migrations()`

## Notes

- Documentation and comments are in Chinese
- Uses SQLModel (hybrid Pydantic + SQLAlchemy ORM)
- `module/database/engine.py` exposes both a sync `engine` and an async `async_engine`/`async_session_factory` (aiosqlite); newer code paths are async
- `backend/src/dev_server.py` runs a minimal app that skips the downloader check for UI-only testing
- External integrations: qBittorrent API, TMDB API, OpenAI API, WebAuthn/passkeys, MCP (SSE server at `/mcp/sse`, local-network restricted)
- Version tracked in `/config/version.info` (for cross-version upgrade detection)
