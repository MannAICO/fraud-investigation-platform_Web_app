# Fraud model results

Chosen model: **gradient_boosting** (`fraud-gr-202612241131`), chosen on validation PR-AUC. Threshold 0.9016 (best F1 on validation).

Time-based split: train on the first 60% of the period, validate on the next 20%, test on the last 20%.

| Split | From | To | Transactions | Fraud |
|---|---|---|---|---|
| train | 2026-06-18 | 2026-10-05 | 33,487 | 231 |
| validation | 2026-10-05 | 2026-11-10 | 11,162 | 106 |
| test | 2026-11-10 | 2026-12-15 | 11,163 | 109 |

## Test set (never seen during training or tuning)

| Model | Precision | Recall | F1 | ROC-AUC | PR-AUC |
|---|---|---|---|---|---|
| rules_baseline | 45.1% | 67.9% | 54.2% | 0.968 | 0.463 |
| logistic_regression | 78.4% | 79.8% | 79.1% | 0.997 | 0.860 |
| gradient_boosting (chosen) | 98.9% | 81.7% | 89.5% | 0.998 | 0.945 |

Confusion matrix (chosen model, test): TP 89, FP 1, FN 20, TN 11,053

## Recall by fraud pattern (test)

| Pattern | Fraud transactions | Caught |
|---|---|---|
| account_takeover | 15 | 80.0% |
| card_testing | 63 | 87.3% |
| cnp_stealth | 9 | 44.4% |
| stolen_card_pos | 22 | 81.8% |

## Most important features (permutation importance on validation)

| Feature | Importance (drop in PR-AUC) |
|---|---|
| Transaction outside the home country | 0.4275 |
| Merchant risk level | 0.1639 |
| Online (card not present) | 0.1434 |
| First purchase at this merchant | 0.1140 |
| Time of day | 0.0505 |
| Device location differs from home country | 0.0427 |
| Device never used before on this card | 0.0345 |
| Amount compared with the customer's usual spending | 0.0315 |
| Transaction amount | 0.0146 |
| Small test-like payments in the previous hour | 0.0142 |
