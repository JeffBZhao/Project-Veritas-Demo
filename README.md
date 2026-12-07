# Project Veritas

> **A guardian of the deliberative process, not an arbiter of truth.**

Project Veritas is an early-stage, MIT-licensed prototype inspired by the [Project Veritas Design Whitepaper v1.1](https://github.com/JeffBZhao/Project-Veritas-Design), a design document by **JeffBZhao** published under **CC BY 4.0**. The whitepaper and this codebase have separate licenses: the design document's CC BY 4.0 license does not replace the code's [MIT License](./LICENSE).

[Implementation status and verification details](./IMPLEMENTATION_STATUS.md)

## Core Philosophy & Problem Statement

Social platforms commonly organize public discussion around posts, nested comments, traffic, and outrage. That structure can fragment arguments and make disagreement appear broader or more hostile than it is, contributing to **false polarization**.

Project Veritas explores replacing **Traffic & Outrage** with **Logical Topology**: claims become reusable topics, reasons are connected to the claims they support or challenge, and the structure of an argument can be inspected rather than buried in a thread. Its design philosophy is:

- **Structure instead of adjudicating content through centralized moderation.**
- **Economic constraints instead of routine takedowns** as a proposed way to discourage low-effort repetition and abuse.
- **Decentralized procedural justice instead of an authoritative truth arbiter**, through accountable community review and appeal.

These are design principles and research hypotheses, not demonstrated outcomes. The current implementation is a conventional Django application with prototype versions of some mechanisms; it does not establish that the platform is decentralized, Sybil-resistant, or effective at reducing polarization.

## System Architecture & Mechanism Design

The table summarizes the whitepaper's mechanism system and what this repository currently implements. For implementation evidence and limitations, see [IMPLEMENTATION_STATUS.md](./IMPLEMENTATION_STATUS.md).

| Mechanism | Status | Design and current implementation |
|---|---|---|
| **1. Everything is a Topic — a flat, atomic argument network** | **Prototype** | Topics and explicit support, opposition, and extension relations make arguments reusable outside nested comment threads. Users can respond with a reason or link an existing argument. The current application is not a fully comment-free or decentralized network. |
| **2. AP & Reputation Economy** | **Prototype** | Daily action points and reputation affect some actions, rewards, and jury eligibility. Vote records have a database uniqueness constraint; voting requires confirmation of its 1 AP cost and possible reputation loss if the supported topic is found in violation, and already-voted controls are disabled. The whitepaper proposes making reuse much cheaper than creating new arguments; current costs and reputation rules are application-level heuristics, not a validated anti-spam economy. |
| **3. Tiered Proof-of-Personhood** | **Design Spec / Roadmap** | The whitepaper proposes parallel privacy-first zero-knowledge personhood (for example, World ID) and third-party KYC, retaining only a verification token and anti-duplicate hash. Neither track is implemented. “Demo Verified” is a local demo flag, not identity verification; anonymous participation and permissions do not yet follow the proposed trust model. |
| **4. Dynamic Nebula Graph & Ghost State** | **Prototype** | The topic page renders a bounded graph with support/opposition links, topic sizing, and cross-language links. Some frozen/disproven states and evidence levels appear elsewhere in the interface. The full nebula visualization, consistent translucent ghost rendering, and all relation styles are not complete. |
| **5. Cross-Language “Parallel Universes” & “Wormholes”** | **Prototype** | Topics are language-tagged and feeds are language-filtered. A management command compares stored embeddings and can create cross-language `WormholeLink` records. Matching depends on available embeddings and fixed thresholds; quality and scale have not been evaluated. |
| **6. AI Gatekeeper & Quota Controls** | **Prototype** | Site-configured OpenAI text diagnostics and embeddings, plus optional user-paid OpenRouter analysis, are present. A per-user daily site-AI quota applies when a user does not supply an OpenRouter key. Provider access requires configuration, fallback behavior is limited, and quotas are not yet a full verification-tier policy. AI outputs are advisory heuristics, not neutral or authoritative judgments. |
| **7. Decentralized Blind Jury & Recusal** | **Prototype** | Reputation-based juror eligibility, random assignment, anonymized juror labels, voting, verdicts, audit records, and recusal from public review for case participants are represented in code. The workflow is centrally operated; high-objection escalation and the whitepaper's full decentralized review design are not complete. |
| **8. Evidence Grading System** | **Prototype** | Topics can carry a self-reported evidence level; the interface labels levels and folds some weak-evidence cards by default. Source verification, independent grading, and the complete evidence hierarchy and weighting rules remain unimplemented. |
| **9. Long-Form Logic Dissection — a practical entry module** | **Prototype** | The logic lab is a bridge from complex long-form text to the topic network. It compiles positively directed `claims` and `inferences` into the graph; ELK.js renders it, and matched in-site topics can drive a simple visual status cascade. Users can connect OpenRouter via OAuth PKCE for model analysis; the model catalog is fetched dynamically and completed reports record the model used. The English demo is pre-seeded, not AI-generated. Matching is heuristic, and the cascade is not a validated consensus or truth model. |
| **10. Governance Boundary** | **Design Spec / Roadmap** | The whitepaper separates recognition or participation incentives for code contributors from judicial authority. This project has no implemented contributor-governance or incentive system establishing that boundary. |

The prototype therefore demonstrates selected interaction patterns, not the complete whitepaper. In particular, personhood verification, operational decentralization, complete jury escalation, and empirical evaluation remain open work.

## Additional Implemented Safeguards & Features

- **Vote safeguards:** A database uniqueness constraint prevents duplicate votes per user and topic. The vote endpoint checks eligibility and AP in a transaction; the confirmation prompt explains the 1 AP cost, irreversible vote, and possible reputation penalty if the topic is found in violation. Previously voted buttons are visibly disabled.
- **Nested sub-argument progress bars:** Topic detail pages show each upgraded child topic's active support-versus-opposition total as a green/red bar within its parent discussion. These are descriptive vote counts, not a truth score.
- **Privacy-first regional activity:** Post activity records a two-character country-code value, not an IP address. Profiles display distinct regions seen in the last six months; a neutral amber label indicates multiple regions. This is a coarse activity signal, not verified location or identity.
- **Pioneer launch phase:** `SitePhaseConfig` provides a configurable `PIONEER`/`NORMAL` setting and topic/user milestone targets. Pioneer-phase AP refresh and new-account AP are three times the normal base; courtroom and procedural-motion routes are blocked while the phase is active, and current milestone progress is displayed for operators. The phase switch is manual, not triggered automatically by reaching the targets. Pioneer status is a persistent honorary badge, not voting weight or judicial privilege.
- **Relation-level off-topic review:** Off-topic motions target a `Relation`, not the source or parent topic itself. Five reports freeze the relation and apply a 3-reputation penalty to its creator. A guilty verdict severs only that relation; an innocent verdict restores it and reverses the corresponding creator/reporter consequences.
- **User-paid AI via OpenRouter OAuth (PKCE):** A browser-based PKCE flow connects OpenRouter; the key is kept in the current browser tab's `sessionStorage` and is not persisted by the application server. User-paid analysis requests pass it through to OpenRouter, while embeddings continue to use the site's configured provider. Available models are fetched dynamically, the claim/inference compiler normalizes positive premise-to-conclusion structure, and completed analyses record the model ID. Analyses are private by default; failed reports are not listed publicly or eligible for publication, and only the owner can view a failed report.

## Upcoming Roadmap

1. **Opinion Evolution Timeline visualization:** `TopicDailySnapshot` already upserts per-topic/per-day support/opposition totals on supported topic write paths; build the front-end central timeline coordinate system and visualization. This is not a scheduled full-population snapshot job.
2. **High-Threshold Final Appeal / Review:** Add a final review after a 1,000+ user milestone, including recusal for prior reviewers/likers and ledger reversals. This is not implemented.
3. **Community Rating for AI Dissections & Model Approval Leaderboard:** Build ratings and model comparisons using the persisted `model_used` field.
4. **Longer-term directions:** Add more user-paid OAuth providers (for example, Sign in with ChatGPT) and research a dual-track, real-person verification system. These are not implemented.

## Visual Showcase

Representative screenshots from the demo:

![Project home page with topic search and trending discussions](docs/media/home-en.png)

*Home page and trending discussions.*

![Topic detail page with supporting and opposing views](docs/media/topic-detail-en.png)

*Topic detail with supporting evidence and opposing views.*

![Jury court case forum and verdict controls](docs/media/jury-court-en.png)

*Jury court case forum.*

![Logical causal directed acyclic graph](docs/media/logic-graph-en.png)

*Interactive logical causal graph.*

![Logic diagnosis report with a summary of the argument chain](docs/media/logic-diagnosis-en.png)

*Logic diagnosis report and argument-chain summary.*

## Quick Start: Local Demo

Python 3.11 is the version used for the checks documented in this repository. The seeded English analysis runs without an AI API key. The graph layout and some interface assets load from public CDNs, so a browser connection is needed.

### 1. Create an environment, install dependencies, and migrate

**Windows PowerShell**

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe manage.py migrate
```

**macOS / Linux**

```bash
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python manage.py migrate
```

### 2. Seed the demo data

From the repository root, run:

```powershell
.\.venv\Scripts\python.exe insert_logic_demo.py
```

On macOS/Linux, run `.venv/bin/python insert_logic_demo.py`. The script prints both `chinese_analysis_id` and `english_analysis_id`; use **`english_analysis_id`** for the all-English sample. The English analysis includes a hand-authored `AND`/`OR` graph and linked sample topics—it does not call an AI provider. The script also inserts sample rows into the configured database.

### 3. Run the tests, start the server, and open the English demo

```powershell
.\.venv\Scripts\python.exe manage.py test topics
.\.venv\Scripts\python.exe manage.py runserver
```

Use `.venv/bin/python manage.py test topics` and `.venv/bin/python manage.py runserver` on macOS/Linux. The test command runs the app tests, including the jury-flow test. The seeded analysis and linked sample topics are English-language data. Select **English** in the site navigation, then open:

```text
http://127.0.0.1:8000/logic-lab/<english_analysis_id>/
```

Replace `<english_analysis_id>` with the value printed by the seed script. The English catalog has been updated, but some interface text may remain untranslated; see the verification notes in [IMPLEMENTATION_STATUS.md](./IMPLEMENTATION_STATUS.md). For site-paid AI diagnostics and embeddings, configure `OPENAI_API_KEY` in the environment before starting the server; never commit API keys or `.env` files. Long-form analysis can instead use the user-paid OpenRouter flow below.

For user-paid long-form analysis, open the Logic Lab and choose **Connect OpenRouter**. OAuth completes in the same browser tab; the key stays in that tab's session storage and is sent only with analysis requests. Site-paid embeddings still require the site's configured OpenAI key. In `PIONEER`, the phase notice displays current progress against configured topic/user targets; switch phases manually with `manage.py set_site_phase NORMAL` (or `PIONEER`). The target values are configurable on the singleton `SitePhaseConfig` record in Django admin; reaching them does not automatically switch the phase.

## Academic Collaboration & Open-Source Handoff

This is an early, limitation-aware prototype—not production moderation software or evidence that any intervention reduces polarization. Computational social science, psychology, and HCI labs are invited to adapt it into a controlled experimental sandbox. Possible questions include whether:

- AP costs change the rate or quality of repeated versus reused arguments;
- evidence labels affect source evaluation and deliberation;
- blind-jury and recusal procedures affect perceived fairness and trust; and
- structured argument maps affect perceived disagreement, false polarization, or discussion quality.

These mechanisms should be tested against suitable baselines with preregistered outcomes, participant consent, and appropriate ethics review. Community contributions are welcome on reproducibility, accessible graph interfaces, matching and consensus rules, privacy, testing, and deployment.

**Attribution:** Project Veritas design whitepaper by **JeffBZhao**, [CC BY 4.0](https://github.com/JeffBZhao/Project-Veritas-Design).  
**Code license:** [MIT License](./LICENSE).
