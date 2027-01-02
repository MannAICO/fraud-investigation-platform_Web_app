# Financial Dispute & Fraud Investigation Platform

**An AI-assisted investigation platform for card disputes and fraud: a LangGraph agent gathers evidence, a machine-learning model scores fraud risk, RAG retrieves bank policy, and every case ends in a cited investigation report that a human analyst must approve.**

**Live demo:** https://fraud-investigation-platform.onrender.com (free plan: the first visit after a quiet spell can take up to a minute to wake up) · **API docs:** `/docs` · Demo logins on the sign-in page (synthetic data only)

![Case workspace](docs/screenshots/case.png)

> All customers, transactions, merchants and policies are **synthetic** and fictional. No real people, banks or card data are involved.

---

## The problem

When a customer says *"I don't recognise this payment"*, a bank investigator has to pull the transaction and the account history, check for fraud patterns, find the policy that applies, work out what information is still missing, write it all up, and get a decision approved. It has to be done quickly, consistently and without leaking personal data, and every step has to stand up to an audit.

This platform automates the investigation and keeps a human in charge of the decision.

## What it does

1. **Accepts a dispute** and masks personal data (card numbers, emails, phones, names) before anything is stored or sent to a model.
2. **Retrieves and verifies the transaction** from PostgreSQL, and checks that it really belongs to the customer.
3. **Scores fraud risk with ML**: a gradient-boosting model trained on 20 leak-free behavioural features, with a per-transaction explanation of the score.
4. **Finds fraud patterns** the real-time model can't see: card-testing bursts, impossible travel, new devices, linked transactions in the same episode.
5. **Retrieves bank policy with RAG**: hybrid full-text plus pgvector search inside PostgreSQL, merged with reciprocal rank fusion.
6. **Analyses the evidence** and lists the information still missing from the customer, such as card possession, a fraud declaration or proof of cancellation.
7. **Writes an investigation report** in which every claim cites its evidence (`E1`, `E2`...) or a policy section (`FR-3`...). A grounding checker rejects unsupported claims.
8. **Requires human approval**: every case pauses (LangGraph `interrupt`) until an analyst approves or overrides it. Approving a fraud case blocks the card.
9. **Keeps an audit trail**: append-only (a database trigger blocks edits) and hash-chained, so tampering is detectable. Evidence is SHA-256 hashed.
10. **Customer portal**: customers sign in, see their own payments, raise a dispute, follow its progress and answer questions. They never see model scores or internal evidence.
11. **Follow-up loop**: missing information is requested in structured forms (card possession, fraud declaration, receipts...). When the customer answers, the investigation **re-runs automatically** as a new run; the old run is kept as superseded for the audit trail (policy DP-7). Analysts can also record answers given by phone.
12. **File uploads**: PDF, PNG, JPEG or text up to 5 MB, checked by file signature (not just the extension), SHA-256 hashed, downloadable only by staff and the customer who owns the dispute. The AI never reads them; the analyst must (ATT-1). **Virus scanning** with ClamAV (streamed to `clamd`), plus a built-in check that rejects PDFs with active content (JavaScript, launch actions, embedded files). Blocked uploads are written to the audit log.
13. **Notifications**: in-app messages for customers and staff, email through SMTP and SMS through Twilio when configured. Without them, every message is kept in an admin outbox. Reserved test domains are never emailed, so synthetic customers can't reach a real inbox.
14. **User management**: admins add staff or customer logins (invited by a one-time activation email), change roles, disable accounts and send resets. Forgot-password links are single-use and expire in 30 minutes; accounts lock for 15 minutes after 5 wrong passwords. Works on phones too (slide-in menu).
15. **Two-factor sign-in**: authenticator-app codes (TOTP), set up by scanning a QR code. Required for every staff role outside demo mode; optional for customers. Secrets are encrypted, codes can't be reused, 8 one-time recovery codes are shown once and stored hashed, wrong codes count towards lockout, and admins can reset it for a lost phone.
16. **Fraud rule tester (backtesting)**: before a bank switches on a new fraud rule (for example "online, abroad, over 500"), it replays past payments to show how much fraud the rule would catch, how many good customers it would wrongly block, how many alerts a day it creates for analysts, and what changes if it's added to the current model, broken down by fraud type with examples. The replay window lies in the period the model never trained on, so the comparison is fair. Every test is saved and audited. It's a sandbox: testing never changes live decisions.
17. **AI assistant access over MCP (human in the loop)**: an MCP server at `/mcp` lets any MCP client work on cases: list the queue, open a case (evidence, fraud score, cited report), search the bank's policies and see model stats. It can **suggest** a decision with its reasoning, which appears on the case page for the analyst, but no tool can approve, reject, block a card or refund: only a person can, in the app. Each analyst creates personal access keys on the Account page (stored as SHA-256 hashes, revocable, at most 5); auditor keys are read-only. Customer names, emails, phone and card numbers are masked before anything leaves the platform, and every case opened and every suggestion is written to the audit log.

## Architecture

```mermaid
flowchart TB
    UI[React + TypeScript<br/>cases, approvals, audit, metrics] -->|JWT, roles| API[FastAPI<br/>auth, PII masking, audit]
    API --> G
    subgraph G[LangGraph investigation agent, checkpointed in PostgreSQL]
        direction LR
        U[understand] --> F[fetch transaction] --> S[ML risk score] --> P[pattern analysis] --> R[policy RAG]
        R --> D[decide + missing info] --> W[write report] --> C[grounding check] --> H{{human approval}} --> Z[finalize]
    end
    S -.-> M[(scikit-learn model<br/>registry)]
    R -.-> V[(pgvector + full-text)]
    U -.-> L[OpenAI via LangChain<br/>optional]
    W -.-> L
    G --> DB[(PostgreSQL<br/>transactions, evidence, reports,<br/>approvals, audit log)]
```

| Layer | Tech |
|---|---|
| Frontend | React 19, TypeScript, Vite, React Router |
| API | FastAPI, Pydantic, JWT auth with three roles (analyst, auditor, admin) |
| Agent | LangGraph state graph with a PostgreSQL checkpointer and a human-in-the-loop `interrupt()` |
| ML | scikit-learn (gradient boosting vs logistic regression vs rules baseline), pandas, joblib model registry |
| RAG | PostgreSQL full-text search + pgvector, RRF fusion, exposed as a LangChain retriever |
| LLM (optional) | OpenAI through LangChain with Pydantic structured output; falls back to offline mode on any failure |
| Data | PostgreSQL 16, SQLAlchemy 2, Alembic migrations |
| Ops | Docker (multi-stage), docker-compose, GitHub Actions CI, Render blueprint |

## Key design decisions

- **ML and language models advise; rules decide.** The fraud model and the language layer produce evidence. A plain-Python policy engine turns evidence into one recommended outcome, so every recommendation can be explained, tested and audited. A human approves every outcome before anything happens.
- **No leakage in the fraud model.** Features use only a card's past transactions, the data is split by time, the model and threshold are chosen on validation data, and results are reported on a later test period the model never saw.
- **Reports must be grounded.** Each claim cites evidence or policy, and the checker verifies that every number, date and transaction ID in a claim appears in the cited evidence. In LLM mode, an unsupported draft is retried once, then replaced by a template report built straight from the evidence.
- **Privacy by construction.** The complaint is masked *before* the agent starts, so raw text never reaches the graph state, the checkpoints, the database or a model. A test scans every table, including LangGraph's checkpoint tables, for the raw card number.
- **Runs without an API key.** Offline mode uses a trained intent classifier and local LSA embeddings, so the demo costs nothing to run. Setting `OPENAI_API_KEY` switches on GPT understanding, OpenAI embeddings and LLM-written reports.

## Results

### Fraud model (transaction level)

55,812 synthetic transactions (446 fraud, 0.8%) in four realistic fraud patterns, plus legitimate behaviour that looks suspicious: holidays abroad, new phones, late-night purchases and big one-off buys. **Test set: the last 20% of the period, 11,163 transactions and 109 fraud, never seen in training or tuning.**

| Model | Precision | Recall | F1 | PR-AUC |
|---|---|---|---|---|
| Rules score (baseline) | 45.1% | 67.9% | 54.2% | 0.463 |
| Logistic regression | 78.4% | 79.8% | 79.1% | 0.860 |
| **Gradient boosting (chosen)** | **98.9%** | **81.7%** | **89.5%** | **0.945** |

Recall by pattern: card testing 87%, stolen card in shops 82%, account takeover 80%, **quiet card-not-present fraud 44%**. That last pattern is designed to look normal, and it's the model's honest weak spot. Full report: [`evals/results/ml_metrics.md`](evals/results/ml_metrics.md).

### End-to-end evaluation (197 fictional dispute cases)

Each case runs through the real pipeline: API service, database, agent, model, RAG and report. Labels come from ground truth (the generator's fraud labels plus the written policy), never from the agent's own output.

| Metric | Dev set (133) | **Held-out test set (64)** |
|---|---|---|
| Decision accuracy | 97.0% | **98.4%** |
| Complaint understanding accuracy | 100.0% | 96.8% |
| Fraud detection on disputes: precision / recall / F1 | 100 / 85.2 / 92.0% | 100 / 100 / 100% |
| Cards wrongly blocked / wrong refunds | 0 / 0 | **0 / 0** |
| Policy retrieval recall@5 / MRR | 96.7% / 0.770 | 96.6% / 0.725 |
| Missing-information precision / recall | 94.5% / 95.8% | 93.3% / 90.3% |
| Report hallucination rate | 0.0% | 0.0% |
| Grounding checker catches planted hallucinations | 99.2% | 100.0% |
| PII leak rate | 0.0% (37 cases) | 0.0% (24 cases) |
| Cases that stopped for human approval | 100% | 100% |
| Latency per investigation (p95) | 111 ms | 108 ms |

**Reading these numbers honestly:**
- **The test set is small.** It has 12 fraud cases and none of the hard quiet card-not-present type, so its 100% fraud recall isn't a general claim. The more reliable fraud figures are the transaction-level ones above, plus the dev set, where 4 of 9 quiet card-not-present cases were missed. Across both sets, dispute-level fraud recall is 35 of 39 (89.7%), with **zero false fraud confirmations**.
- **How the design was tuned.** The dev set showed missed fraud cases that had strong investigator evidence: card-testing bursts, impossible travel, or a new device with unusual spending. That pattern rule was added after checking on training-period data that it fires on 0 of 400 legitimate transactions and 82% of fraud. The held-out test set was then run once on the final design.
- **Hallucination rate.** It's 0% in offline mode because reports are built from evidence. The grounding checker itself is validated by planting fake numbers, fake citations and uncited claims, and it catches 99–100% of them. In LLM mode the same checker measures the model's real hallucination rate (run the evals with `OPENAI_API_KEY` set).
- **MRR dropped slightly** (dev 0.797 → 0.770, test 0.763 → 0.725) when two new policy sections (DP-7 follow-up, ATT-1 attachments) were added, because they compete in the ranking. Recall@5 and every decision metric stayed the same. I didn't tune retrieval against the test set to win it back.
- **Retrieval precision@5 is about 27%** because most cases have one or two relevant policy sections among the five retrieved. Recall is the metric that matters for grounding.

Full breakdowns, confusion matrices and every failed case: [`evals/results/`](evals/results/).

## Screenshots

| Approval queue | Model & evaluation | Audit log |
|---|---|---|
| ![Queue](docs/screenshots/queue.png) | ![Metrics](docs/screenshots/metrics.png) | ![Audit](docs/screenshots/audit.png) |

| Customer portal (phone) | Customer answers a request (phone) | Users (admin) | Email & SMS outbox |
|---|---|---|---|
| ![Portal](docs/screenshots/portal-home-mobile.png) | ![Answer](docs/screenshots/portal-answer-mobile.png) | ![Users](docs/screenshots/users.png) | ![Outbox](docs/screenshots/outbox.png) |

| Two-factor setup (phone) | Virus blocked on upload (phone) | Rule tester |
|---|---|---|
| ![2FA](docs/screenshots/mfa-setup-mobile.png) | ![Virus](docs/screenshots/virus-blocked-mobile.png) | ![Rule tester](docs/screenshots/rule-tester.png) |

| AI assistant suggestion via MCP (the analyst still decides) |
|---|
| ![MCP suggestion](docs/screenshots/mcp-suggestion.png) |

## Run it

**With Docker (easiest):**

```bash
git clone https://github.com/MannAICO/fraud-investigation-platform_Web_app.git
cd fraud-investigation-platform_Web_app
docker compose up --build
```

Open http://localhost:8000 and click **Analyst** on the sign-in page (or **Customer** for the portal; the demo customer has a case waiting for their answer). The first start sets up the database, trains the model and seeds demo cases, which takes about 20 seconds.

**Without Docker** (needs PostgreSQL 16 with the `pgvector` extension, Python 3.12 and Node 22):

```bash
cp .env.example .env                 # set DATABASE_URL
cd backend
pip install -r requirements-dev.txt
python -m scripts.bootstrap          # migrations, data, model, policies, demo cases
uvicorn app.main:app --reload        # API on :8000
cd ../frontend && npm install && npm run dev   # UI on :5173
```

**Tests and evaluation:**

```bash
cd backend && pytest -q                                     # 55 unit + integration tests (uses a fraud_test database)
DATABASE_URL=... python -m scripts.bootstrap               # set up a separate eval database
DATABASE_URL=... python ../evals/run_evals.py --split test # held-out evaluation
python -m app.ml.train                                      # retrain the fraud model
```

## Connect an AI assistant (MCP)

1. Sign in as an analyst and open **Account → AI assistant (MCP)**. Create a key and copy it (it's shown once).
2. Add the server to your MCP client. Many clients use a config file like this (field names can differ a little):
   ```json
   {
     "mcpServers": {
       "fraud-platform": {
         "type": "http",
         "url": "http://localhost:8000/mcp",
         "headers": { "Authorization": "Bearer fipk_..." }
       }
     }
   }
   ```
   Any client that supports Streamable HTTP works: send the key as `Authorization: Bearer fipk_...`.
3. Ask things like *"Which cases are waiting for approval?"*, *"Investigate DSP-DD004E3F and tell me if you agree with the recommendation"*.
   The assistant can save a suggestion; you approve or reject on the case page.

| Tool | What it does |
|---|---|
| `list_cases` | Cases by status (waiting for approval, waiting for the customer, closed, all) |
| `get_case` | One case: complaint, fraud score and signals, recommendation and policy, evidence, report, earlier suggestions (personal data masked) |
| `search_policies` | Hybrid search over the bank's policies |
| `get_platform_stats` | Case counts and the active fraud model's test metrics |
| `suggest_decision` | Save a suggested outcome with reasoning for an analyst to review. Changes nothing by itself |

## Deploy

**Render:** push to GitHub, then choose **New → Blueprint** in Render and pick the repo. `render.yaml` creates the web service and a PostgreSQL database (Render Postgres supports `pgvector`; the first migration enables it) and generates secrets. After the first deploy, set `PUBLIC_URL` to the app's address so links in emails work. Free plans sleep when idle and have limits, so check Render's current terms.

- **Portfolio demo:** keep `DEMO_MODE=true`. Demo logins appear on the sign-in page.
- **Real use:** set `DEMO_MODE=false`, `ADMIN_EMAIL` and `ADMIN_PASSWORD` (the first admin), then add users from **Users**. Demo logins are not created or shown.
- **Two-factor:** with `DEMO_MODE=false`, staff are asked to set up an authenticator app at their first sign-in.
- **Virus scanning:** run ClamAV next to the app (Docker Compose already does) and set `CLAMAV_HOST` and `UPLOAD_SCAN=required`. Render's free plan can't run ClamAV, so there uploads get the built-in checks and are clearly marked "not virus-scanned".
- **Email:** set `SMTP_HOST`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` (any SMTP provider). For the demo, `EMAIL_REDIRECT_TO` sends every message to your own inbox. **SMS:** `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM`.

## API

| Method | Path | Role | Purpose |
|---|---|---|---|
| `POST` | `/api/auth/login` | any | Get a JWT |
| `POST` | `/api/disputes` | analyst, admin | Open a dispute and run the investigation |
| `GET` | `/api/disputes?status=pending_approval` | any | List cases |
| `GET` | `/api/investigations/{id}` | any | Full case: evidence, ML score, patterns, report, trace |
| `GET` | `/api/investigations/{id}/report.md` | any | Download the report |
| `POST` | `/api/investigations/{id}/decision` | analyst, admin | Approve, or reject with a final outcome |
| `GET` | `/api/audit`, `/api/audit/verify` | auditor, admin | Audit log and hash-chain verification |
| `GET` | `/api/metrics` | any | Active model metrics and latest eval runs |
| `GET` | `/api/customers`, `/api/customers/{id}/transactions`, `/api/policies`, `/api/examples` | any | Browse data |
| `POST` | `/api/disputes/{id}/answers` | analyst, admin | Record follow-up answers and files for the customer (multipart) |
| `POST` | `/api/disputes/{id}/rerun` | analyst, admin | Re-run the investigation with the answers received so far |
| `GET` | `/api/attachments/{id}` | staff, owning customer | Download a file (always as an attachment, audited) |
| `GET` | `/api/notifications`, `POST /api/notifications/read` | signed in | In-app notifications |
| `GET` `POST` `PATCH` | `/api/users`, `/api/users/{id}`, `/api/users/{id}/reset` | admin | User management |
| `GET` | `/api/outbox`, `POST /api/outbox/retry` | admin | Email and SMS outbox |
| `POST` | `/api/auth/forgot`, `/api/auth/reset`, `/api/auth/activate`, `/api/auth/change-password` | public / signed in | Passwords and activation |
| `GET` `POST` | `/api/portal/me`, `/api/portal/transactions`, `/api/portal/disputes`, `/api/portal/disputes/{id}`, `/api/portal/disputes/{id}/answers` | customer | Customer portal, scoped to the signed-in customer |
| `GET` | `/api/config` | public | Demo mode and upload limit for the sign-in page |
| `GET` | `/api/rules/fields`, `/api/rules/tests`, `/api/rules/tests/{id}` | staff | Rule tester fields, presets and saved tests |
| `POST` | `/api/rules/test` | analyst, admin | Backtest a proposed fraud rule (saved and audited) |
| `GET`, `POST` | `/api/mcp/keys` | staff | List or create personal MCP access keys (a new key is shown once) |
| `DELETE` | `/api/mcp/keys/{id}` | staff | Revoke a key |
| `POST` | `/mcp` | MCP key | MCP server (Streamable HTTP): read and suggest tools, never decide |

## Database schema

```mermaid
erDiagram
    CUSTOMERS ||--o{ CARDS : holds
    CARDS ||--o{ TRANSACTIONS : makes
    MERCHANTS ||--o{ TRANSACTIONS : receives
    CUSTOMERS ||--o{ DISPUTES : raises
    DISPUTES ||--|| INVESTIGATIONS : has
    INVESTIGATIONS ||--o{ EVIDENCE : collects
    INVESTIGATIONS ||--o{ MISSING_INFO : requests
    INVESTIGATIONS ||--o{ REPORTS : produces
    INVESTIGATIONS ||--o| APPROVALS : "decided by"
    USERS ||--o{ APPROVALS : makes
    CARDS {
        string id PK
        string pan_last4
        string pan_token "keyed hash, no full PAN"
        string status
    }
    TRANSACTIONS {
        string id PK
        decimal amount
        timestamp ts
        string channel
        string country
        string device_id
        bool is_fraud "label, never a feature"
    }
    EVIDENCE {
        string id PK
        string type
        jsonb content
        string content_hash "SHA-256"
    }
    REPORTS {
        string id PK
        jsonb claims "claim -> evidence ids"
        float grounding_score
    }
    AUDIT_LOG {
        bigint id PK
        string action
        string prev_hash
        string hash "append-only trigger"
    }
    POLICY_CHUNKS {
        string section_id
        vector embedding
        tsvector tsv
    }
```

Also: `users` (staff and customer logins, lockout), `password_tokens` (SHA-256 of one-time links), `attachments`, `notifications` (in-app + outbox), `ml_models` (registry), `eval_runs`, and LangGraph's checkpoint tables. A dispute can have several `investigations` (runs); `missing_info` rows store the customer's answers.

## Project structure

```
backend/
  app/
    agents/      graph.py (LangGraph), understanding.py, classifier.py, patterns.py, rules.py, followup.py (answer forms)
    ml/          features.py (leak-free), train.py (time split, model selection), predict.py (scoring + explanations)
    rules/       tester.py (fraud rule backtesting against past payments)
    mcp_server.py  MCP server for AI assistants: read and suggest tools, key auth, PII masking (never decides)
    rag/         ingest.py, embeddings.py (local LSA / OpenAI), retriever.py (hybrid search, LangChain retriever)
    reports/     generator.py (template / LLM), grounding.py (hallucination checker)
    security/    auth.py (JWT, roles, PBKDF2), pii.py (masking + leak detection)
    services/    investigations.py (runs, follow-up, re-runs), evidence.py (hashing), audit.py (hash chain),
                 accounts.py (lockout, reset tokens, users), mfa.py (TOTP two-factor), mcp_keys.py, attachments.py,
                 scanner.py (ClamAV + PDF active-content check), notifications.py (SMTP, Twilio, outbox)
    api/         REST routes: core, casework, accounts, portal, rules, mcp_keys
    db/          SQLAlchemy models
  migrations/    Alembic: 0001 (pgvector, audit trigger), 0002 (portal, uploads, notifications, users), 0003 (2FA, virus scan),
                 0004 (rule tests), 0005 (MCP keys, AI suggestions)
  scripts/       bootstrap.py, load_data.py
  tests/         55 tests against PostgreSQL: real SMTP and ClamAV (when running), fake OpenAI, Twilio and clamd servers
frontend/        React + TypeScript UI: staff workspace and customer portal, responsive
data/            synthetic data generator, bank policies, classifier training set
evals/           case builder, 197 labelled cases (dev + held-out test), runner, results
```

## Limitations and next steps

- **Synthetic data.** Real fraud is rarer, more varied and adversarial. Next: test on a public fraud dataset for the model component.
- **Quiet card-not-present fraud is the weak spot** (44% transaction-level recall). Next: device fingerprinting and merchant-level velocity features.
- **LLM mode isn't measured yet.** The OpenAI code path is tested end to end against a local fake OpenAI server (structured outputs, grounding retry, fallback when the API fails), but not against the real API. Next: run both eval sets with an API key and compare hallucination rate and understanding accuracy.
- **SMS is tested against a fake Twilio server** that checks the exact request (address, login, fields) and Twilio's error replies, not the live service, which needs a paid account. Email is tested with a real SMTP server.
- **Virus definitions:** the tests run the real ClamAV engine with the EICAR test file. Production ClamAV downloads the full definitions itself.
- **No single sign-on.** A real bank would connect customer sign-in to its online-banking login (OpenID Connect). That needs the bank's identity provider, so this demo uses email, password and two-factor instead.
- **Small held-out test set.** Next: grow it to several hundred cases and report confidence intervals.
- **Single-region, single-tenant demo.** A production version needs SSO, field-level encryption, rate limiting and data retention policies.

## Author

**Mann Makwana** · [LinkedIn](https://www.linkedin.com/in/mannmakwana/) · [GitHub](https://github.com/MannAICO)

MIT licence.
