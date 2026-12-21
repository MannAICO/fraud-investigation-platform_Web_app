# Card Dispute Process (Synthetic Policy)

> Synthetic policy written for this project. It is not the policy of any real bank.

## DP-1 Scope
This policy covers disputes raised by retail customers about debit or credit card transactions: unauthorised or unrecognised payments, duplicate charges, charges after cancellation, goods not received and wrong amounts.

## DP-2 Filing window
DP-2.1: A customer must raise a dispute within 120 days of the transaction date. Disputes raised after 120 days are declined and the customer is told to contact the merchant directly.
DP-2.2: The window is measured from the transaction date, not the statement date.

## DP-3 Required information
DP-3.1: Every dispute must identify one specific transaction on the customer's own account.
DP-3.2: If the transaction cannot be found on the customer's account, the investigator must request the date, amount and merchant name exactly as shown on the statement.
DP-3.3: If the complaint does not explain what went wrong, the investigator must request a description before any action is taken.

## DP-4 Outcomes
Every investigation recommends exactly one outcome:
- FRAUD_CONFIRMED: the card is blocked and the customer receives a provisional credit for the fraudulent transactions.
- REFUND: a provisional credit is issued for a bank or merchant error, such as a confirmed duplicate.
- MERCHANT_DISPUTE: a chargeback is raised with the merchant's bank.
- REQUEST_INFO: the customer is asked for specific missing information.
- DECLINE: the dispute is closed with a reason given to the customer.

## DP-5 Human approval
DP-5.1: No outcome is applied until a human analyst approves it. The AI investigation only recommends.
DP-5.2: The analyst may approve the recommendation, or reject it and record a different final outcome with a note.
DP-5.3: Every recommendation, approval and rejection is written to the audit log.

## DP-6 Service levels
DP-6.1: Fraud disputes are high priority and must be decided within 2 business days.
DP-6.2: All other disputes must be decided within 10 business days.

## DP-7 Follow-up information
DP-7.1: Information the customer supplies after the first investigation is recorded as new evidence, together with the name and SHA-256 hash of every attached file.
DP-7.2: The investigation is then run again as a new run. The earlier run is kept, marked as superseded, so the audit trail shows what changed.
DP-7.3: Every new run needs human approval again before any action is taken.

## ATT-1 Customer attachments
ATT-1.1: Customers may attach PDF, PNG, JPEG or plain-text files of up to 5 MB each.
ATT-1.2: The SHA-256 hash of every attachment is stored when it is uploaded, so later changes can be detected.
ATT-1.3: The AI assistant does not read attachments. An analyst must open and check them before approving an outcome that relies on them.
