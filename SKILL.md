---
name: factor-grouped-wrapper
description: Run resumable grouped greedy wrapper selection for large quantitative factor banks with CPU LightGBM, validation-period Pearson IC scoring, backward elimination, optional forward inclusion, frozen stage snapshots, and sealed out-of-sample FactorBacktest comparison. Use when an agent needs to reduce Alpha101/Alpha191 or other wide factor pools, add candidates from an external factor bank, resume an interrupted search, freeze original/backward/forward factor sets, or compare their OOS trading performance. Also use for Chinese requests such as 分组因子筛选、因子池淘汰、前向加入、后向删除、wrapper 因子选择或筛选后回测。
license: GPL-3.0-only
supported-runtimes: [cursor, claude-code, codex, hermes, openclaw]
metadata:
  organization: QuantSkills
  organization_url: https://github.com/quantskills
  repository: skill-factor-grouped-wrapper
  repository_url: https://github.com/quantskills/skill-factor-grouped-wrapper
  project_type: skill
  collection: factor-selection
  maintainer: X-Tech-group
quantSkills:
  schema_version: 2.1.0
  project_type: skill
  organization: quantskills
  organization_url: https://github.com/quantskills
  repository: skill-factor-grouped-wrapper
  repository_url: https://github.com/quantskills/skill-factor-grouped-wrapper
  license: GPL-3.0-only
  maintainer: X-Tech-group
  collection: factor-selection
  catalog:
    category: "02"
    subcategory: 02.factor-selection
  workflow:
    primary_stage: factor-screening
    workflow_stages: [factor-screening, modeling, backtesting, evaluation, reporting]
  tags:
    - factor-selection
    - grouped-wrapper
    - backward-elimination
    - forward-selection
    - lightgbm
    - pearson-ic
    - factor-backtest
  platforms:
    - claude-code
    - codex
    - openclaw
    - cursor
    - hermes
  status: active
  validation_level: runnable
  maintainer_type: community
  summary_zh: 使用 LightGBM 与验证期 Pearson IC 对大规模因子池执行可恢复的分组后向剔除和前向加入，并比较冻结集合的样本外回测。
  summary_en: Run resumable grouped backward elimination and forward inclusion with LightGBM validation Pearson IC, then compare frozen OOS backtests.
  license: GPL-3.0-only
  requires:
    - skill-factor-backtest
  interface:
    mode: structured
    envelope: {name: quantskills-envelope, version: 1.0.0}
    inputs:
      - {profile: factor-panel, version_range: ^1.0.0, required: true}
      - {profile: factor-panel, version_range: ^1.0.0, required: false}
      - {profile: market-bar, version_range: ^1.0.0, required: true}
    outputs:
      - {profile: factor-panel, version: 1.0.0}
      - {profile: evaluation-result, version: 1.0.0}
      - {profile: report-artifact, version: 1.0.0}
    adapters: [grouped-oos-factor-panel-v1]
---

# Factor Grouped Wrapper

Use this skill to select factor subsets by retraining a fixed CPU LightGBM model and scoring validation predictions with daily cross-sectional Pearson IC. Treat Backward elimination and Forward inclusion as independent modes that can also share one run. Call the external `factor-backtest` public CLI only for frozen OOS snapshots.

## Core Workflow

1. Read `references/input_schema.md` and validate the wide factor bank and FactorBacktest market-data root.
2. Copy `examples/config.yaml`, set the real data paths, and keep OOS dates sealed during development.
3. Run validation and build the reusable preprocessed cache:

```bash
python scripts/run_factor_grouped_wrapper.py --config /path/to/config.yaml validate
python scripts/run_factor_grouped_wrapper.py --config /path/to/config.yaml prepare-cache
```

4. Run grouped backward elimination. Compare all seed paths by validation Pearson IC, select one best pool A result, and resume by passing the existing run directory:

```bash
python scripts/run_factor_grouped_wrapper.py --config /path/to/config.yaml search-backward
python scripts/run_factor_grouped_wrapper.py --config /path/to/config.yaml search-backward --run-dir /path/to/run
```

5. Run optional Forward inclusion when `data.external_factor_bank` is configured and `selection.forward_enabled=true`. Start from the selected pool A when Backward has run, or from original A in standalone Forward mode:

```bash
python scripts/run_factor_grouped_wrapper.py --config /path/to/config.yaml search-forward --run-dir /path/to/run
```

6. Inspect development histories, then freeze all available snapshots: original A, Backward A*, and Forward final. Do not evaluate OOS before freezing:

```bash
python scripts/run_factor_grouped_wrapper.py --config /path/to/config.yaml freeze --run-dir /path/to/run
```

7. Run one OOS command. It refits every frozen snapshot on train plus validation and invokes `$factor-backtest` once per snapshot:

```bash
python scripts/run_factor_grouped_wrapper.py --config /path/to/config.yaml evaluate-oos --run-dir /path/to/run
```

8. Export one completed snapshot as closed DAG envelopes. Supply the exact input artifact references; optional supplied hashes must match the input files.

```bash
python scripts/run_factor_grouped_wrapper.py --config /path/to/config.yaml export-dag --run-dir /path/to/run --snapshot original_a --factor-panel /path/to/factor-panel.json --market-bar /path/to/market-bar.json --factor-panel-ref artifact://factor-panel --market-bar-ref artifact://market-bar --output-dir /path/to/exports
```

## Integrity Rules

- Fit search candidates only on the configured training period (2015-2021 in the public template) and rank them only on the configured validation period (2022 in the template).
- Keep LightGBM parameters, preprocessing, tradable universe, backtest parameters, and group assignments fixed while comparing candidates.
- Use `mean_ic` as the default optimization target and require `min_delta` before accepting a group change. Retain RankIC only as a diagnostic and late tie-break metric.
- Never tune on, rank candidates with, or repeatedly inspect the configured OOS period (2023 through 2026-01 in the template).
- Refuse OOS evaluation without `frozen_selection.json`; refuse overwriting an existing OOS evaluation unless `--force` is explicit.
- Invoke `skill-factor-backtest/scripts/run_factor_backtest.py`; do not import its internal engine.

## Output Contract

Use `pool_a_selection.json` as the Backward result, `pool_b_expansion.json` as the optional Forward result, and `final_factor_pool.json` as the final development result. `freeze` combines these files with the original eligible A factors from the cache manifest. When Forward is disabled or pool B is empty, write the final pool immediately from pool A. Treat `development_checkpoint.json`, per-seed states, histories, groups, and candidate directories as resumable internal evidence. Read `references/output_contract.md` before consuming these files programmatically.

The frozen selection contains every available stage snapshot. Combined Backward and Forward runs produce exactly three OOS signals and three FactorBacktest evaluations: original A, Backward A*, and Forward final. Backward-only or Forward-only runs produce two. Read `references/algorithm.md` and `references/factor-backtest-integration.md` before changing search or scoring behavior.

`export-dag` consumes `factor-panel@1.0.0` and `market-bar@1.0.0`, and may consume one additional `factor-panel@1.0.0` through `--external-factor-panel`; it emits `factor-panel@1.0.0`, `evaluation-result@1.0.0`, and `report-artifact@1.0.0`; it never emits `ranked-factor-set`. The optional panel is consumed only when supplied and must have an identical native descriptor, compatible one-to-one ticker mapping, and a disjoint record set. It accepts only daily lag-1/horizon-1 pipeline output, preserves the evaluation factor order in the descriptor, rejects incomplete snapshots, bad hashes/references, non-bijective ticker mappings, ambiguous market dates, duplicate predictions, and non-finite values.

## Project Status

Treat this repository as an X-Tech-group-maintained QUANTSKILLS Community Project. Interpret `runnable` as local tests and synthetic smoke validation only, not QUANTSKILLS certification, endorsement, investment advice, or production readiness.

## Research Risk Disclosure

Use only user-authorized factor banks and market data; the repository supplies no real market data. Research assumptions are that the configured daily `execution_lag=1`, `horizon=1`, fixed train/validation/OOS split, LightGBM parameters, and FactorBacktest settings remain appropriate for the research run. Parameters are the supplied YAML configuration and the fixed daily adapter contract. Limitations include one validation interval, greedy grouped selection, model and data sensitivity, and no guarantee that validation IC or OOS metrics persist. Keep the OOS seal and treat outputs only as research and education material; this is not investment advice, a return promise, or authorization to trade. The risk boundary excludes live execution, suitability assessment, and production validation.

## References

- `references/input_schema.md`: configuration fields, input schema, date alignment, preprocessing, and cache layout.
- `references/output_contract.md`: stable outputs, resumable evidence, and OOS comparison fields.
- `references/algorithm.md`: grouping, backward/forward search, acceptance, and sealed OOS rules.
- `references/factor-backtest-integration.md`: public CLI invocation and parsed metrics.
- `references/source_boundary.md`: allowed data sources, publication boundaries, and OOS integrity.
- `references/validation_notes.md`: tested behavior, limitations, and research-risk boundaries.
