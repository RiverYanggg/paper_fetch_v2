---
name: paper-fetch-skill
description: "适用场景：按 DOI、URL 或标题抓取已知论文；按主题用 OpenAlex/Crossref 检索候选后批量下载解析；核验参考文献全文可用性；需要保存 Markdown、JSON、图片或 PDF/MinerU 解析结果。"
---

# 论文抓取技能

用这个技能把论文检索、下载、正文解析和图片保存交给 `paper-fetch`。它不绕过付费墙；全文能力取决于 provider、开放状态、凭据和本机合法访问环境。

## 能力边界

- 输入可以是 DOI、论文 URL、标题、参考文献列表，或主题关键词。
- 主题关键词先走 OpenAlex/Crossref 候选检索，再逐篇抓取；不要声称是全网穷举。
- 单篇适合 MCP；>=3 篇、主题检索、批量保存、需要复跑时优先建议 CLI。
- HTML/XML 路线可保存正文图片；PDF fallback 默认 text-only，若环境配置启用 `PAPER_FETCH_PDF_PARSER=mineru` 且配置 `MINERU_API_TOKEN`，会调用 MinerU 解析 PDF 图片。

## 执行纪律

1. 实际抓取前确认保存策略：是否保存、保存目录、图片范围（`none` / `body` / `all`）。
2. 若用户已明确保存策略，直接继续，不重复打断。
3. 对标题或歧义输入，先 resolve，再抓取唯一 DOI/URL。
4. 对批量任务，先建议 CLI，并说明用户仍可要求由当前代理继续。
5. 失败时报告 `status`、provider/source、warning/error，不要只说“没成功”。
6. 不要仅因为本地没有 PDF 或缓存文本文件，就断定论文不可读。

## Provider 特殊规则
- 对 `ProviderSpec.requires_browser_runtime=True` 的 provider（当前 `wiley`、`science`、`pnas`、`ams`、`annualreviews`、`acs`、`iop`、`aip`、`mdpi`），第一次抓取前用 `provider_status()` 确认 CloakBrowser runtime；浏览器链路首次失败时，排除明显配置错误后最多重试 `2` 次，优先绕过缓存，仍失败则明确说明失败发生在浏览器链路。

## 不适用场景

- 用户只要求泛泛推荐论文或撰写综述，但不需要下载、解析、核验或保存具体论文；此时不要启动批量抓取。
- 对话或工作区里已经有经过核验的完整论文文本，不需要再次抓取。

## 工作流

1. **保存策略**：映射为 `save_markdown`、`download_dir` / `markdown_output_dir`、`artifact_mode`、`strategy.asset_profile`。保存且下载正文图片时通常用 `artifact_mode="markdown-assets"`、`asset_profile="body"`。
2. **检索或定位**：主题任务读取 `references/search-workflow.md`；标题/歧义输入先 `resolve_paper(...)`；低成本可读性判断用 `has_fulltext(...)`；参考文献列表可先 `batch_check(...)`。
3. **CLI 分流**：批量任务建议 `paper-fetch --query-file ...`；主题任务建议 `paper-fetch --search-keyword ... --search-source all ...`。若用户坚持不用 CLI，再用 MCP 继续。
4. **抓取**：优先 MCP；重新抓取前先 `list_cached()` / `get_cached(doi)`，再调用 `fetch_paper(...)`。如保存 Markdown，返回结果主要看保存路径和质量诊断。浏览器 provider 首次抓取前用 `provider_status()`。
5. **复查结果**：说明 source、fulltext/metadata-only、保存路径、图片数量、warnings；批量任务复查 `search-results.jsonl` 和 `batch-results.jsonl`。

## 参考资料

- 当你需要提供方凭证、环境配置、下载目录、MinerU、浏览器 runtime 或 IEEE 访问边界时，读取 [`references/environment.md`](references/environment.md)。
- 当 MCP 不可用，或用户明确要求 shell 命令时，读取 [`references/cli-fallback.md`](references/cli-fallback.md)。
- 当用户给的是主题、自然语言方向、中文关键词、缩写或领域概念，且希望检索并批量下载论文时，读取 [`references/search-workflow.md`](references/search-workflow.md)。
- 当结果为 `ambiguous`、`no_access`、`rate_limited` 或仅有元数据时，读取 [`references/failure-handling.md`](references/failure-handling.md)。
