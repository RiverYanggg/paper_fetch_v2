# CLI 使用说明

这份文档是 `paper-fetch` 命令行行为的权威说明，重点解释主输出、artifact、资产下载和常见参数组合。

## 基本用法

```bash
paper-fetch --query "10.1186/1471-2105-11-421"
```

`--query` 可以是 DOI、论文 landing URL 或标题查询。CLI 默认会优先尝试全文；如果全文不可用，可能返回摘要或 metadata-only 结果。MDPI 的经典数字 URL（例如 `https://www.mdpi.com/2072-4292/18/10/1673`）会先按已知 ISSN 到 journal code 映射推导 DOI；MDPI DOI / DOI URL 也会在 provider 阶段反推对应的数字 article URL，再进入 MDPI CloakBrowser provider，避免解析阶段被 MDPI direct HTTP/CDN 403 阻断；未知 ISSN 仍按通用 landing URL 解析。

## 功能逻辑

CLI 的实际执行顺序是：

1. **解析输入**：`--query` 直接定位一篇论文；`--query-file` 读取多篇；`--search-keyword` 先用 OpenAlex/Crossref 生成候选。
2. **路由 provider**：根据 DOI、URL、元数据和探测信号选择 arXiv、Elsevier、Springer、Wiley 等 provider。
3. **获取全文**：优先结构化 XML 或 publisher HTML；不满足质量门控时尝试 PDF fallback；仍失败则降级为 abstract-only 或 metadata-only。
4. **下载资产**：HTML/XML 路线按 `--asset-profile` 保存正文图片、图表、公式图片和可识别补充材料；PDF fallback 默认保存 PDF 源文件。
5. **PDF 增强**：`.env` 中启用 `PAPER_FETCH_PDF_PARSER=mineru` 且配置 `MINERU_API_TOKEN` 时，成功的 PDF fallback 会上传 PDF 到 MinerU，下载结果 zip，解压 Markdown/JSON/图片，并把图片追加到最终 ArticleModel assets。
6. **写出结果**：单篇写主输出；批量模式为每篇论文建立独立目录，并写根目录 JSONL 汇总。

## 批量抓取

批量模式可以使用 `--query-file <path>`，文件中每行一个 DOI、论文 landing URL 或标题；空行和以 `#` 开头的注释行会被忽略。`--query`、`--query-file` 与 `--search-keyword` 互斥，必须三选一。

```bash
paper-fetch --query-file ./queries.txt --output-dir ./papers
```

批量模式不会把每篇正文打印到 stdout。每篇论文会先分配一个独立子目录 `<output-dir>/<index>_<query-slug>/`，再按 `--format` 写出主输出：

- `markdown`：`<output-dir>/<index>_<query-slug>/<doi-or-title>.md`
- `json`：`<output-dir>/<index>_<query-slug>/<doi-or-title>.json`
- `both`：`<output-dir>/<index>_<query-slug>/<doi-or-title>.both.json`

如果未提供 `--output-dir`，CLI 使用默认下载目录。默认汇总文件是 `<output-dir>/batch-results.jsonl`，可用 `--batch-results <path>` 覆盖。每行是一条 JSON 结果，包含 `index`、`query`、`status`、`doi`、`source`、`output_path`、`saved_markdown_path`、`warnings` 和 `error`。

```bash
paper-fetch --query-file ./queries.txt \
  --output-dir ./papers \
  --batch-concurrency 4 \
  --batch-results ./papers/results.jsonl
```

`--batch-concurrency` 默认是 `1`，允许范围是 `1..8`。单篇失败不会终止整批，失败条目会写入 JSONL 的 `error` 字段；全部成功退出码为 `0`，存在失败则为非零，并优先按 `no_access`、`rate_limited`、`ambiguous` 映射到 `3`、`4`、`2`。

### 关键词检索批量抓取

`--search-keyword <keyword>` 会先检索论文索引，再把候选 DOI、URL 或标题交给同一套批量抓取流程。默认检索源是 `openalex`，也可以用 `--search-source crossref|openalex|all` 指定来源；`all` 会合并 OpenAlex 与 Crossref 并按 DOI/标题去重。

```bash
paper-fetch --search-keyword "machine learning climate" \
  --search-source all \
  --search-limit 20 \
  --crossref-filter "from-pub-date:2024-01-01,type:journal-article" \
  --openalex-filter "from_publication_date:2024-01-01,type:article" \
  --output-dir ./papers \
  --batch-concurrency 3
```

检索候选默认写入 `<output-dir>/search-results.jsonl`，可用 `--search-results <path>` 覆盖。每条候选会尽量包含 `source`、`matched_query`、`doi`、`title`、`year`、`open_access`、`abstract` 和 `landing_page_url`。抓取结果仍写入 `batch-results.jsonl`。

关键词检索不是全网穷举；召回质量取决于 OpenAlex / Crossref 索引和检索词。对中文主题、缩写、材料体系或方法族，建议先扩展成多组英文术语和具体成分/方法名称，再分批检索。

### 批量并行

批量抓取默认是串行执行，也就是 `--batch-concurrency 1`。当 `--batch-concurrency` 大于 `1` 时，CLI 会并行抓取多篇论文：

```bash
paper-fetch --query-file ./queries.txt \
  --output-dir ./papers \
  --batch-concurrency 4
```

上面的命令最多同时抓取 `4` 篇。每篇抓取会独立创建运行时上下文，避免跨任务共享 provider/runtime 状态；同一个 batch 会共享 HTTP transport，因此连接池、同 host 限流和请求缓存可以跨条目复用。JSONL 汇总仍由主线程写入，避免并发写文件。并行模式下 `batch-results.jsonl` 按任务完成顺序追加，不保证与输入文件顺序一致；需要还原输入顺序时使用每条记录里的 `index` 字段。

## 主输出

主输出是本次命令最终要给用户的结果正文或结构化结果。它由 `--format`、`--output` 和 `--output-dir` 共同决定。

- `--format markdown|json|both` 控制主输出格式，默认是 `markdown`。
- 未提供 `--output-dir` 且未显式传 `--output` 时，主输出打印到 stdout。
- 提供 `--output-dir <dir>` 且未显式传 `--output` 时，主输出写入该目录，不打印正文到 stdout。
- 显式 `--output -` 会强制打印到 stdout，即使同时提供 `--output-dir`。
- 显式 `--output <path>` 会把主输出写到该路径，`--output-dir` 不再接管主输出。

当 `--output-dir` 承接主输出时，默认文件名来自 DOI 或标题并经过安全化处理：

| 格式 | 主输出文件 |
| --- | --- |
| `markdown` | `<doi>.md` |
| `json` | `<doi>.json` |
| `both` | `<doi>.both.json` |

例如 DOI `10.1016/test` 会写成 `10.1016_test.md`。

## 输出格式

- `markdown`：AI 友好的 Markdown 正文，适合直接阅读或交给 agent。
- `json`：结构化 `ArticleModel` JSON，适合程序消费。
- `both`：JSON 对象，包含 `article` 和 `markdown` 两部分。

`both` 的形状是：

```json
{
  "article": {},
  "markdown": "..."
}
```

## 主输出与 Artifact

主输出是用户请求的最终结果；artifact 是为了阅读、复现、调试或引用资产而保存的副产物。

常见 artifact 包括：

- Markdown artifact：`<doi>.md`
- 资产目录：`<doi>_assets/`
- PDF fallback 源文件
- provider 原始 HTML/XML/PDF
- HTTP textual cache：`.paper-fetch-http-cache/`
- adapter cache 或调试 JSON sidecar
- 资产下载诊断

`--artifact-mode none` 只关闭 artifact，不关闭主输出。因此下面命令仍会写主输出：

```bash
paper-fetch --query "10.1016/test" --format json --output-dir ./papers --artifact-mode none
```

结果是：

```text
./papers/10.1016_test.json
```

不会额外保存 Markdown、资产或 provider 调试文件。

## Artifact 模式

CLI 默认：

```bash
--artifact-mode markdown-assets
--asset-profile body
```

`--artifact-mode markdown-assets` 保存 Markdown、按 `--asset-profile` 保存本地资产，并保留 PDF fallback 源文件；不会保存 provider 原始 HTML/XML、调试 JSON sidecar 或 HTTP textual cache。

如果 `.env` 中设置 `PAPER_FETCH_PDF_PARSER=mineru` 且提供 `MINERU_API_TOKEN`，PDF fallback 成功后会额外调用 MinerU 精准解析 API。解析结果 zip、解压后的 Markdown/JSON/图片会写入每篇论文目录下的 `mineru/`，图片会作为 `mineru_pdf` 资产追加进最终 Markdown/JSON 输出。

`--artifact-mode all` 保留完整调试 artifact，包括 provider HTML/PDF、辅助 artifact、HTTP textual cache 和调试 JSON sidecar 等。

`--artifact-mode none` 不保存 provider artifact 或资产；显式 `--output <path>`、`--save-markdown`，以及未显式 `--output` 时由 `--output-dir` 承接的主输出仍可写文件。

`--no-download` 是兼容旧参数，等价于 `--artifact-mode none`。

## 资产下载

`--asset-profile` 只控制本地内容资产下载范围，不决定主输出是否写文件。

- `none`：不下载本地资产；不主动清除 Markdown 中已有或 provider 可解析出的远程图片链接。
- `body`：默认值，保存正文图片、图表、公式图片等。
- `all`：在正文资产之外，额外保存可识别的补充材料等相关资产。

当 artifact mode 或 `--no-download` 禁止资产落盘时，即使 `--asset-profile` 是 `body` 或 `all`，资产也不会保存。

MinerU PDF 图片解析只在 PDF fallback 路线生效，例如 `arxiv_pdf`、`springer_pdf`、`ieee_pdf` 等；HTML/XML 路线仍使用各 provider 的原生图片资产下载逻辑。

## `--save-markdown`

`--save-markdown` 是独立的 Markdown 保存步骤，只在实际拿到 full text 时写文件。

常见用途是主输出选择 JSON，但仍额外保存一份可阅读 Markdown：

```bash
paper-fetch --query "10.1016/test" \
  --format json \
  --output ./article.json \
  --output-dir ./papers \
  --save-markdown
```

如果主输出本身已经是 `--output-dir` 下的默认 Markdown 文件，CLI 会避免重复写同一个 Markdown。

## 常见命令

| 命令 | stdout | 主输出文件 | artifact / 资产 |
| --- | --- | --- | --- |
| `paper-fetch --query ...` | 打印 Markdown | 无显式主输出文件 | 拿到全文时在默认目录保存 Markdown/正文资产 |
| `paper-fetch --query ... --output-dir ./papers` | 不打印正文 | `./papers/<doi>.md` | 拿到全文时在 `./papers` 下保存正文资产 |
| `paper-fetch --query ... --format json --output-dir ./papers` | 不打印正文 | `./papers/<doi>.json` | 拿到全文时默认还保存 Markdown artifact 和正文资产 |
| `paper-fetch --query ... --format both --output-dir ./papers` | 不打印正文 | `./papers/<doi>.both.json` | 拿到全文时默认还保存 Markdown artifact 和正文资产 |
| `paper-fetch --query ... --output - --output-dir ./papers` | 打印 Markdown | 无默认主输出文件 | `./papers` 只用于 artifact/资产 |
| `paper-fetch --query ... --output ./result.md --output-dir ./papers` | 不打印正文 | `./result.md` | `./papers` 只用于 artifact/资产 |
| `paper-fetch --query ... --format json --output-dir ./papers --artifact-mode none` | 不打印正文 | `./papers/<doi>.json` | 不保存 artifact/资产 |
| `paper-fetch --query ... --output - --artifact-mode none` | 打印 Markdown | 无 | 不保存 artifact/资产 |
| `paper-fetch --query-file ./queries.txt --output-dir ./papers` | 不打印正文 | 每篇写入 `./papers/<index>_<query-slug>/`，另有 `batch-results.jsonl` | 拿到全文时在对应论文子目录下保存正文资产 |
| `paper-fetch --search-keyword ... --search-source all --output-dir ./papers` | 不打印正文 | 先写 `search-results.jsonl`，再按候选逐篇写入论文子目录，另有 `batch-results.jsonl` | 拿到全文时在对应论文子目录下保存正文资产 |

## 渲染选项

- `--include-refs none|top10|all` 控制 references 渲染范围。
- `--max-tokens full_text|<positive-int>` 控制 Markdown 渲染预算，默认是 `full_text`。

## 默认目录

未显式设置目录时，CLI 使用 `PAPER_FETCH_DOWNLOAD_DIR` 或用户数据目录下的 `paper-fetch/downloads`。如果用户数据目录创建失败，会退回 repo-local `live-downloads`。

`--output-dir` 会覆盖本次命令的落盘目录。

CLI 会在开始抓取前创建最终输出目录，包括显式 `--output-dir` 和 `PAPER_FETCH_DOWNLOAD_DIR` 指向的目录。如果该路径已存在但不是目录，命令会以普通错误退出。显式 `--output <path>` 只控制主输出文件，不会自动创建该文件的父目录。

## 错误输出

运行时抓取失败会把 JSON 写到 stderr，stdout 不输出正文。常见形状：

```json
{
  "status": "no_access",
  "reason": "...",
  "candidates": null
}
```

常见 exit code：

| exit code | 含义 |
| --- | --- |
| `0` | 成功 |
| `1` | 通用错误 |
| `2` | 查询歧义或 argparse 参数错误 |
| `3` | 无访问权限 |
| `4` | 被限速 |
