# Evaluation: dev set

133 fictional dispute cases from `evals/cases/dev.jsonl`, run through the full pipeline. Understanding mode: **offline**.

| Metric | Result |
|---|---|
| Decision accuracy | 97.0% |
| Complaint understanding accuracy | 100.0% |
| Fraud detection on disputes: precision / recall / F1 | 100.0% / 85.2% / 92.0% (27 fraud, 30 legitimate) |
| Wrong fraud confirmations (card would be blocked wrongly) | 0 |
| Wrong refunds | 0 |
| Policy retrieval recall@5 / precision@5 / MRR | 96.7% / 26.5% / 0.770 |
| Missing-information precision / recall | 94.5% / 95.8% |
| Report hallucination rate | 0.0% |
| Grounding checker catches planted hallucinations | 99.2% |
| PII leak rate (37 cases with PII) | 0.0% |
| Cases that stopped for human approval | 100.0% |
| Latency per investigation, average / p95 | 113 ms / 132 ms |

## Decision accuracy by scenario

| Scenario | Cases | Correct |
|---|---|---|
| amount_not_stated | 5 | 100.0% |
| amount_stated | 5 | 100.0% |
| duplicate_confirmed | 14 | 100.0% |
| duplicate_unconfirmed | 8 | 100.0% |
| fraud_account_takeover | 8 | 100.0% |
| fraud_card_testing | 3 | 100.0% |
| fraud_cnp_stealth | 9 | 55.6% |
| fraud_stolen_card_pos | 7 | 100.0% |
| inr_eligible | 6 | 100.0% |
| inr_no_contact | 5 | 100.0% |
| inr_too_early | 5 | 100.0% |
| legit_unrecognized_known | 23 | 100.0% |
| legit_unrecognized_new | 7 | 100.0% |
| outside_window | 6 | 100.0% |
| subscription_evidence | 6 | 100.0% |
| subscription_no_evidence | 6 | 100.0% |
| vague | 6 | 100.0% |
| wrong_account | 4 | 100.0% |

## Confusion matrix (rows = expected, columns = recommended)

| expected \ got | FRAUD_CONFIRMED | REFUND | MERCHANT_DISPUTE | REQUEST_INFO | DECLINE |
|---|---|---|---|---|---|
| FRAUD_CONFIRMED | 23 | 0 | 1 | 3 | 0 |
| REFUND | 0 | 14 | 0 | 0 | 0 |
| MERCHANT_DISPUTE | 0 | 0 | 40 | 0 | 0 |
| REQUEST_INFO | 0 | 0 | 0 | 46 | 0 |
| DECLINE | 0 | 0 | 0 | 0 | 6 |

## Cases with any error (4)

| Case | Scenario | Expected | Got | Fraud score | Notes |
|---|---|---|---|---|---|
| DEV-004 | fraud_cnp_stealth | FRAUD_CONFIRMED | REQUEST_INFO | 0.644 |  |
| DEV-011 | fraud_cnp_stealth | FRAUD_CONFIRMED | MERCHANT_DISPUTE | 0.019 |  |
| DEV-014 | fraud_cnp_stealth | FRAUD_CONFIRMED | REQUEST_INFO | 0.278 |  |
| DEV-026 | fraud_cnp_stealth | FRAUD_CONFIRMED | REQUEST_INFO | 0.749 |  |
