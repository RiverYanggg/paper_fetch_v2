# Search Workflow

Use this reference when the user gives a topic, Chinese keyword, abbreviation, method family, material family, or natural-language research direction and asks to find, download, parse, or save related papers.

## Goal

Turn a broad topic into a reviewed candidate set, then use `paper-fetch` for batch downloading and parsing. Do not claim this is exhaustive web search; it searches scholarly indexes first, then fetches publisher/arXiv full text when access allows.

Each fetched paper is written to its own `<output-dir>/<index>_<query-slug>/` directory. The batch root contains `search-results.jsonl` and `batch-results.jsonl`.

## Query Expansion

Before running a large batch, expand the topic into 5-20 search strings:

- Translate Chinese terms into likely English scholarly terms.
- Expand abbreviations into possible full names and keep quoted abbreviation variants.
- For methods, include neighboring method names and common synonyms.
- For materials, include composition systems, phase/family names, alloy shorthand, and application terms.
- Prefer precise phrases over single broad words.

Examples:

- `OPD蒸馏`: `OPD distillation`, `"OPD" distillation`, `osmotic pressure distillation`, `osmotic distillation`, `membrane distillation OPD`.
- `轻合金钢`: `lightweight steel`, `low-density steel`, `Fe-Mn-Al-C steel`, `Fe-Mn-Al-C alloy`, `Al-added advanced high strength steel`, `medium manganese steel`.

## CLI Pattern

For a direct first pass:

```bash
paper-fetch --search-keyword "<expanded query>" \
  --search-source all \
  --search-limit 50 \
  --output-dir ./papers/<topic-slug> \
  --batch-concurrency 3 \
  --asset-profile body
```

If PDF fallback images matter and MinerU is configured in the runtime environment, keep the same command. PDF fallback items will get a `mineru/` directory containing the result zip, extracted `full.md`, JSON files, and images.

Use filters when the user asks for time/type constraints:

```bash
paper-fetch --search-keyword "<expanded query>" \
  --search-source all \
  --crossref-filter "from-pub-date:2021-01-01,type:journal-article" \
  --openalex-filter "from_publication_date:2021-01-01,type:article" \
  --output-dir ./papers/<topic-slug>
```

For multiple expanded queries, run searches into separate temporary output dirs or build one `queries.txt` from their `search-results.jsonl` files, then run:

```bash
paper-fetch --query-file ./papers/<topic-slug>/queries.txt \
  --output-dir ./papers/<topic-slug> \
  --batch-concurrency 3 \
  --asset-profile body
```

## Review

After the run, inspect:

- `search-results.jsonl`: candidate source, matched query, DOI, title, year, open access, abstract.
- `batch-results.jsonl`: fetch status, output path, warnings, error reason.
- Generated `.md` files and asset directories: confirm whether full text and figures were actually saved.

Report counts for searched candidates, attempted downloads, successful full text, outputs with local assets, and failures grouped by reason.
