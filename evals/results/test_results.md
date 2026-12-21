# Evaluation: test set

64 fictional dispute cases from `evals/cases/test.jsonl`, run through the full pipeline. Understanding mode: **offline**.

| Metric | Result |
|---|---|
| Decision accuracy | 98.4% |
| Complaint understanding accuracy | 96.8% |
| Fraud detection on disputes: precision / recall / F1 | 100.0% / 100.0% / 100.0% (12 fraud, 15 legitimate) |
| Wrong fraud confirmations (card would be blocked wrongly) | 0 |
| Wrong refunds | 0 |
| Policy retrieval recall@5 / precision@5 / MRR | 96.6% / 26.6% / 0.725 |
| Missing-information precision / recall | 93.3% / 90.3% |
| Report hallucination rate | 0.0% |
| Grounding checker catches planted hallucinations | 100.0% |
| PII leak rate (24 cases with PII) | 0.0% |
| Cases that stopped for human approval | 100.0% |
| Latency per investigation, average / p95 | 120 ms / 140 ms |

## Decision accuracy by scenario

| Scenario | Cases | Correct |
|---|---|---|
| amount_not_stated | 2 | 100.0% |
| amount_stated | 3 | 100.0% |
| duplicate_confirmed | 7 | 100.0% |
| duplicate_unconfirmed | 4 | 100.0% |
| fraud_account_takeover | 5 | 100.0% |
| fraud_stolen_card_pos | 7 | 100.0% |
| inr_eligible | 3 | 66.7% |
| inr_no_contact | 2 | 100.0% |
| inr_too_early | 2 | 100.0% |
| legit_unrecognized_known | 15 | 100.0% |
| outside_window | 3 | 100.0% |
| subscription_evidence | 3 | 100.0% |
| subscription_no_evidence | 3 | 100.0% |
| vague | 3 | 100.0% |
| wrong_account | 2 | 100.0% |

## Confusion matrix (rows = expected, columns = recommended)

| expected \ got | FRAUD_CONFIRMED | REFUND | MERCHANT_DISPUTE | REQUEST_INFO | DECLINE |
|---|---|---|---|---|---|
| FRAUD_CONFIRMED | 12 | 0 | 0 | 0 | 0 |
| REFUND | 0 | 7 | 0 | 0 | 0 |
| MERCHANT_DISPUTE | 0 | 0 | 23 | 1 | 0 |
| REQUEST_INFO | 0 | 0 | 0 | 18 | 0 |
| DECLINE | 0 | 0 | 0 | 0 | 3 |

## Cases with any error (2)

| Case | Scenario | Expected | Got | Fraud score | Notes |
|---|---|---|---|---|---|
| TEST-046 | inr_eligible | MERCHANT_DISPUTE | REQUEST_INFO | 0.019 | read as duplicate_charge |
| TEST-051 | inr_too_early | REQUEST_INFO | REQUEST_INFO | 0.019 | read as duplicate_charge |
