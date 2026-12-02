# Project Veritas — Implementation Status

This report compares the current Django prototype with the [Project Veritas design whitepaper](https://github.com/JeffBZhao/Project-Veritas-Design). It describes code that is present in this repository, not a claim that the proposed social or psychological effects have been demonstrated.

## ✅ Implemented & Demo-Ready

| Capability | Current implementation | Core files |
|---|---|---|
| Long-form argument parsing | With an OpenAI API key configured, the analysis service requests a structured argument graph with premises, conclusions, parent links, levels, and `AND`/`OR` groups. The result is normalized and stored. | `topics/ai_utils.py`, `topics/models.py`, `topics/views/analysis.py` |
| Interactive argument graph | The analysis page lays out grouped arguments with ELK.js, draws directed edges, styles `AND` and `OR` groups differently, and lets readers follow a node to an existing discussion or start a topic from it. | `topics/templates/topics/analysis_detail.html`, `topics/views/analysis.py` |
| Topic-linked status and visual propagation | Argument nodes can be matched to same-language topics. Their current support/opposition counts and moderation status are displayed in the graph; browser-side logic propagates a falsified premise through `AND`/`OR` groups for visual explanation. This is a lightweight prototype rule, not a validated measure of consensus. | `topics/ai_utils.py`, `topics/views/analysis.py`, `topics/templates/topics/analysis_detail.html` |
| Procedural freeze and jury prototype | Topic moderation motions can freeze a topic after a fixed threshold. Eligible jurors are selected using the shared dynamic reputation threshold and conflict filters; the vote endpoint rechecks trial status and the daily three-vote limit. Verdicts, reputation changes, and audit records are represented in the application. | `topics/models.py`, `topics/views/court.py`, `topics/tests_jury.py` |
| Local graph demo fixture | `insert_logic_demo.py` seeds a public analysis with a hand-authored DAG, sample linked topics, and argument nodes so the graph can be viewed without calling an AI service. | `insert_logic_demo.py`, `logicbuilder_demo_article.txt` |

## 🚧 Partially Implemented / Prototype

- **AI analysis is provider-dependent.** Live long-form analysis uses OpenAI (`gpt-4o-mini`) and requires `OPENAI_API_KEY`. Without a key, the current fallback is a one-node placeholder; the seeded demo is not evidence that AI parsing ran successfully.
- **Community “consensus” is a simple display heuristic.** A mapped topic is classified from support and opposition counts/status, then the graph propagates that state in the browser. There is no validated consensus estimator, uncertainty model, minimum sample rule, or persisted recomputation of the article-level conclusion.
- **Topic matching is not semantic in the research sense.** Current argument-to-topic matching uses same-language token overlap. Cross-language similarity instead depends on stored embeddings and the `find_wormholes` management command; it has not been validated at scale.
- **The main topic network and the argument graph are separate visualizations.** The topic network uses vis-network; the argument graph uses ELK.js. Both are loaded from public CDNs, so rendering requires network access. Styling, accessibility, large-graph behavior, and offline asset delivery need further testing.
- **Jury governance is centralized prototype code.** Assignment and audit models exist, but the application runs through a conventional Django database. “Demo verified” is not real-person verification, and the code does not establish Sybil resistance or decentralized governance.
- **Cross-language “wormholes” are an experimental utility, not a production feature.** The model and command exist, but the matching requires embeddings and relies on fixed thresholds and a pairwise scan.
- **Test coverage is early-stage.** The Django tests and jury flow tests pass locally, but provider-backed analysis, browser behavior, concurrency, abuse resistance, and research outcomes are not comprehensively tested.

## 📋 Open for Research & Collaboration (Roadmap)

1. **Operationalize the research question.** Build a controlled A/B testing sandbox for alternative discussion structures and moderation cues; define outcomes for perceived polarization, false polarization, deliberation quality, and consensus calibration before drawing efficacy claims.
2. **Make consensus and propagation auditable.** Specify who can vote, the evidence and quorum rules, uncertainty handling, appeals, update history, and how AND/OR conclusions change when linked topics change.
3. **Evaluate the matching pipeline.** Compare lexical matching and embedding-based matching across languages, establish human-labeled benchmarks, and study false matches and missed matches.
4. **Design privacy-preserving identity and Sybil resistance.** The whitepaper’s real-person verification tracks are not implemented. Any identity or uniqueness mechanism needs a separate privacy, consent, threat-model, and ethics review.
5. **Complete governance and decentralization research.** Test juror selection, conflicts of interest, review/appeal paths, collusion resilience, and audit integrity under realistic adversarial conditions. Current records and decisions remain under one application’s control.
6. **Prepare a reproducible research deployment.** Add documented configuration, privacy/retention policies, consent flows, synthetic datasets, experiment logging, reproducible deployment, and locally managed frontend assets.

## Verification Notes

Validated in the repository’s existing Python 3.11.9 virtual environment:

- `python manage.py check` — passed.
- `python manage.py test topics` — 35 tests passed, including 13 business-rule regression tests.
- `python manage.py check` — passed with no system-check issues.
- `python manage.py makemigrations --check --dry-run` — no pending migrations.
- `python -m pip check` — no broken requirements.
- `python manage.py check --deploy` — reports six deployment warnings under the current local development settings. Do not treat this configuration as production-ready.

The local `.env` and `db.sqlite3` are ignored and are not tracked in the current Git history. The SQLite database contains local account/session/application rows and must remain private. The code settings still include an explicitly insecure development fallback secret; configure a strong `DJANGO_SECRET_KEY` and production security settings before deployment. `requirements.txt` is pinned, but includes a Google Auth development pre-release and has not been validated through a clean, networked install.
