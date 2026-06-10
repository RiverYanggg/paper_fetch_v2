# Paper Fetch Skill v2

Paper Fetch Skill v2 是一个面向 AI agent 的论文检索、下载和解析工具。它基于原 GitHub `paper-fetch-skill` 项目 clone 后二次开发，保留原项目的 DOI/URL/标题抓取、publisher provider、CLI/MCP/Skill 三种入口，并在此基础上增强了关键词检索、批量抓取、按论文分目录输出，以及 MinerU PDF 图片解析能力。

本仓库当前维护入口为：<https://github.com/RiverYanggg/paper_fetch_v2.git>

项目定位很明确：当你本机或机构环境本来就有合法访问权限时，把论文全文、Markdown、结构化元数据和图表资源整理成 agent 更容易消费的形式。它不绕过付费墙，也不保证每篇论文都能拿到全文；可用性取决于论文开放状态、publisher、凭据、本机网络和浏览器运行环境。

## 主要能力

- 单篇抓取：支持 DOI、论文 URL、标题查询。
- 关键词检索：支持 OpenAlex、Crossref 或二者合并检索候选论文。
- 批量下载：支持 query file 或关键词检索结果批量抓取，每篇论文独立文件夹。
- 全文解析：优先使用 publisher XML/HTML，失败时按 provider 规则尝试 PDF fallback。
- 图片保存：HTML/XML 路线可保存正文图片、图表和公式图片；PDF fallback 可接入 MinerU 解析图片。
- Agent 集成：提供 `paper-fetch-mcp` stdio MCP server 和 `skills/paper-fetch-skill/` 静态 skill。
- 结构化输出：支持 Markdown、JSON、both，以及 `search-results.jsonl` / `batch-results.jsonl` 汇总。

已内置的全文 provider 包括 arXiv、Elsevier、Springer/Nature、Wiley、Science、PNAS、IEEE、Copernicus、AMS、MDPI、Royal Society Publishing、Annual Reviews、PLOS、Oxford Academic、ACS、IOP 和 AIP。部分 provider 需要浏览器运行时或 API key。

## v2 新增重点

相比原始项目，本仓库重点补强了下面几类工作流：

- `--search-keyword` 主题检索入口：先用 OpenAlex/Crossref 检索候选，再调用已有抓取链路。
- `--search-source openalex|crossref|all`：支持多索引来源检索和去重。
- `--openalex-filter` / `--crossref-filter`：支持发布时间、类型等索引侧过滤条件。
- 批量输出结构：每篇论文写入 `<output-dir>/<index>_<query-slug>/`，避免多篇结果混在同一目录。
- 并发批量抓取：`--batch-concurrency 1..8`。
- MinerU PDF fallback：当 provider 只能拿到 PDF 时，可上传到 MinerU 解析 Markdown、JSON 和图片。
- Codex Skill/MCP 配置：整理了 skill 说明、环境变量模板和本机 Codex 调用链路。

## 安装

推荐使用 Python 3.11+ 的虚拟环境：

```bash
cd paper-fetch-skill
python3 -m venv .venv
.venv/bin/pip install -U pip
.venv/bin/pip install -e ".[dev]"
```

验证 CLI：

```bash
.venv/bin/paper-fetch --help
```

如果需要 Science/Wiley/PNAS/AMS/Annual Reviews/ACS/IOP/AIP/MDPI 等浏览器 provider，请确保 CloakBrowser/Playwright 运行环境可用。离线安装器、Windows/macOS/Linux 发行包和浏览器 preset 的细节见 [docs/deployment.md](docs/deployment.md)。

## 环境变量

复制模板并填写需要的凭据：

```bash
cp .env.example .env
```

常用配置：

```bash
# Crossref polite pool
CROSSREF_MAILTO="you@example.com"

# Elsevier XML/API 和 PDF fallback
ELSEVIER_API_KEY=""

# MinerU PDF fallback 图片解析
PAPER_FETCH_PDF_PARSER="mineru"
MINERU_API_TOKEN=""

# 浏览器 provider
CLOAKBROWSER_HEADLESS="true"
```

配置加载顺序支持项目本地 `.env`、`~/.config/paper-fetch/.env`、`PAPER_FETCH_ENV_FILE` 指定文件和进程环境变量。真实 `.env` 包含 token/key，不应提交；仓库只提交 `.env.example`。

完整环境变量说明见 [skills/paper-fetch-skill/references/environment.md](skills/paper-fetch-skill/references/environment.md)。

## 单篇抓取

```bash
.venv/bin/paper-fetch \
  --query "10.1038/s41586-026-10265-5" \
  --output-dir ./papers/nature-demo \
  --format both \
  --asset-profile body
```

输出通常包括：

- `<doi>.md`：Markdown 正文。
- `<doi>.both.json` 或 `<doi>.json`：结构化结果。
- `<doi>_assets/`：正文图片、图表、公式图片等。
- PDF fallback 源文件或 provider 调试产物，取决于 artifact 配置。

详细 CLI 行为见 [docs/cli.md](docs/cli.md)。

## 关键词检索 + 批量下载

```bash
.venv/bin/paper-fetch \
  --search-keyword "low density steel" \
  --search-source all \
  --search-limit 20 \
  --openalex-filter "from_publication_date:2020-01-01,type:article" \
  --crossref-filter "from-pub-date:2020-01-01,type:journal-article" \
  --output-dir ./papers/low-density-steel \
  --batch-concurrency 3 \
  --asset-profile body \
  --format both
```

批量模式下，输出目录会按论文拆分：

```text
papers/low-density-steel/
  search-results.jsonl
  batch-results.jsonl
  0001_10.1000_example/
    10.1000_example.md
    10.1000_example.both.json
    10.1000_example_assets/
  0002_some-title/
    ...
```

需要注意：关键词检索不是“全网穷举下载”。当前逻辑是先查询 OpenAlex/Crossref 索引生成候选，再逐篇调用 provider 抓取全文。召回质量取决于索引覆盖、检索词设计、过滤条件、论文开放状态和你本机合法访问权限。对中文主题、缩写、材料体系或方法族，建议先扩展成多组英文术语、同义词和具体材料成分名称，再分批检索。

## MinerU PDF 图片解析

当 HTML/XML 全文不可用但 PDF fallback 成功时，可以启用 MinerU，把 PDF 解析成 Markdown/JSON/图片：

```bash
PAPER_FETCH_PDF_PARSER="mineru"
MINERU_API_TOKEN="你的 MinerU API Token"
```

启用后，命中 `arxiv_pdf`、`springer_pdf`、`ieee_pdf` 等 PDF 路线的论文，会在对应论文目录下生成：

```text
mineru/
  <data_id>/
    mineru-result.zip
    extracted/
      full.md
      images/
      ...
```

MinerU 解析出的图片会以 `mineru_pdf` asset 追加到最终 ArticleModel 和 Markdown 资产列表。MinerU Access Key ID / Secret Access Key 不是当前 extract API 路线使用的凭据；当前代码需要的是 `MINERU_API_TOKEN`。

## Codex / Agent Skill 集成

本仓库提供静态 skill：

```text
skills/paper-fetch-skill/
  SKILL.md
  references/
  agents/openai.yaml
```

安装到 Codex 并注册 MCP 的典型命令：

```bash
PATH="$PWD/.venv/bin:$PATH" \
  bash scripts/install-codex-skill.sh \
  --register-mcp \
  --env-file "$PWD/.env"
```

也可以手动注册 MCP：

```bash
codex mcp add \
  --env PAPER_FETCH_ENV_FILE="$PWD/.env" \
  paper-fetch -- \
  "$PWD/.venv/bin/python" -X utf8 -m paper_fetch.mcp.server
```

注册后，Codex 可以通过 MCP 调用 `provider_status`、`fetch_paper`、`batch_check` 等工具；静态 skill 会告诉 agent 何时应使用论文抓取链路，以及批量任务何时应优先建议 CLI。

## 输出与失败语义

常见结果状态：

- `fulltext`：成功获得全文 Markdown。
- `abstract_only`：只获得摘要。
- `metadata_only`：只获得基础元数据。
- `no_access`：当前 provider 或本机环境没有可用全文访问。
- `ambiguous`：标题/自然语言输入无法唯一定位。
- `rate_limited`：被平台限流。

失败时请优先查看 `batch-results.jsonl` 中的 `status`、`source`、`warnings` 和 `error`。批量抓取不会因为单篇失败而停止；失败条目会保留在 JSONL 汇总中。

## 项目结构

```text
src/paper_fetch/          核心 CLI、provider、workflow、MCP server
skills/paper-fetch-skill/ Codex/agent 静态 skill
docs/                     CLI、部署、provider、架构说明
references/               provider/API 规则参考
tests/                    单元测试、集成测试、fixture
scripts/                  安装、构建、验证脚本
```

## 开发与测试

安装开发依赖后运行重点测试：

```bash
.venv/bin/python -m unittest \
  tests.unit.test_config \
  tests.unit.test_mineru \
  tests.unit.test_cli \
  tests.unit.test_search \
  tests.integration.test_skill_template.StaticSkillTests \
  tests.unit.test_human_docs_drift
```

注意：部分 live/provider/browser 测试依赖网络、publisher 状态、API key 或浏览器运行环境；本地 smoke 成功不代表所有 provider 在所有网络环境下都稳定可用。

## 合规边界

- 不绕过付费墙。
- 不提交 `.env`、token、API key、浏览器 profile、抓取产物或论文批量下载目录。
- 对 publisher 内容的可下载性和复用权限，应遵守平台条款、机构授权和论文许可。
- MinerU 解析会上传 PDF 到第三方服务；只对你有权处理的 PDF 启用。

## 来源说明

本仓库是在原 GitHub `paper-fetch-skill` 项目基础上 clone 后二次开发的 v2 版本。原项目的 provider、解析规则、离线安装、测试 fixture 和文档体系仍是本仓库的重要基础；v2 主要围绕检索、批量抓取、PDF 图片解析和 agent skill 使用体验做增强。若你继续从原上游同步代码，建议先对比 `src/paper_fetch/cli.py`、`src/paper_fetch/search.py`、`src/paper_fetch/mineru.py`、`src/paper_fetch/config.py`、`skills/paper-fetch-skill/` 和相关测试。

许可证见 [LICENSE](LICENSE)。
