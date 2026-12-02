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
| **2. AP & Reputation Economy** | **Prototype** | Daily action points and reputation affect some actions, rewards, and jury eligibility. The whitepaper proposes making reuse much cheaper than creating new arguments; current costs and reputation rules are application-level heuristics, not a validated anti-spam economy. |
| **3. Tiered Proof-of-Personhood** | **Design Spec / Roadmap** | The whitepaper proposes parallel privacy-first zero-knowledge personhood (for example, World ID) and third-party KYC, retaining only a verification token and anti-duplicate hash. Neither track is implemented. “Demo Verified” is a local demo flag, not identity verification; anonymous participation and permissions do not yet follow the proposed trust model. |
| **4. Dynamic Nebula Graph & Ghost State** | **Prototype** | The topic page renders a bounded graph with support/opposition links, topic sizing, and cross-language links. Some frozen/disproven states and evidence levels appear elsewhere in the interface. The full nebula visualization, consistent translucent ghost rendering, and all relation styles are not complete. |
| **5. Cross-Language “Parallel Universes” & “Wormholes”** | **Prototype** | Topics are language-tagged and feeds are language-filtered. A management command compares stored embeddings and can create cross-language `WormholeLink` records. Matching depends on available embeddings and fixed thresholds; quality and scale have not been evaluated. |
| **6. AI Gatekeeper & Quota Controls** | **Prototype** | OpenAI-backed text diagnostics, embedding-based duplicate checks, and a per-user daily AI quota are present. Provider access requires configuration, fallback behavior is limited, and quotas are not yet a full verification-tier policy. AI outputs are advisory heuristics, not neutral or authoritative judgments. |
| **7. Decentralized Blind Jury & Recusal** | **Prototype** | Reputation-based juror eligibility, random assignment, anonymized juror labels, voting, verdicts, audit records, and recusal from public review for case participants are represented in code. The workflow is centrally operated; high-objection escalation and the whitepaper's full decentralized review design are not complete. |
| **8. Evidence Grading System** | **Prototype** | Topics can carry a self-reported evidence level; the interface labels levels and folds some weak-evidence cards by default. Source verification, independent grading, and the complete evidence hierarchy and weighting rules remain unimplemented. |
| **9. Long-Form Logic Dissection — a practical entry module** | **Prototype** | The logic lab is a bridge from complex long-form text to the topic network. With an OpenAI key, it requests premise/conclusion nodes and `AND`/`OR` groups; ELK.js renders the graph, and matched in-site topics can drive a simple visual status cascade. The English demo is pre-seeded, not AI-generated. Live parsing requires a provider key, matching is heuristic, and the cascade is not a validated consensus or truth model. |
| **10. Governance Boundary** | **Design Spec / Roadmap** | The whitepaper separates recognition or participation incentives for code contributors from judicial authority. This project has no implemented contributor-governance or incentive system establishing that boundary. |

The prototype therefore demonstrates selected interaction patterns, not the complete whitepaper. In particular, personhood verification, operational decentralization, complete jury escalation, and empirical evaluation remain open work.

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

Replace `<english_analysis_id>` with the value printed by the seed script. The English catalog has been updated, but some interface text may remain untranslated; see the verification notes in [IMPLEMENTATION_STATUS.md](./IMPLEMENTATION_STATUS.md). For live AI analysis, configure `OPENAI_API_KEY` in the environment before starting the server; never commit API keys or `.env` files.

## Academic Collaboration & Open-Source Handoff

This is an early, limitation-aware prototype—not production moderation software or evidence that any intervention reduces polarization. Computational social science, psychology, and HCI labs are invited to adapt it into a controlled experimental sandbox. Possible questions include whether:

- AP costs change the rate or quality of repeated versus reused arguments;
- evidence labels affect source evaluation and deliberation;
- blind-jury and recusal procedures affect perceived fairness and trust; and
- structured argument maps affect perceived disagreement, false polarization, or discussion quality.

These mechanisms should be tested against suitable baselines with preregistered outcomes, participant consent, and appropriate ethics review. Community contributions are welcome on reproducibility, accessible graph interfaces, matching and consensus rules, privacy, testing, and deployment.

**Attribution:** Project Veritas design whitepaper by **JeffBZhao**, [CC BY 4.0](https://github.com/JeffBZhao/Project-Veritas-Design).  
**Code license:** [MIT License](./LICENSE).
