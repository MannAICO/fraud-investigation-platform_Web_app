# Duplicate Charges (Synthetic Policy)

## DUP-1 Confirmed duplicate charge
DUP-1.1: A duplicate is confirmed when the same card has two or more transactions at the same merchant, for the same amount, within 48 hours of each other.
DUP-1.2: When a duplicate is confirmed, the customer receives a provisional REFUND for the extra charge and the merchant is notified.

## DUP-2 Unconfirmed duplicate claim
DUP-2.1: If no matching transaction is found within 48 hours, the duplicate cannot be confirmed from account data.
DUP-2.2: The investigator must request a statement or screenshot showing both charges.
DUP-2.3: Repeat purchases at the same merchant on different days are not duplicates.
DUP-2.4: If the customer supplies a statement or screenshot showing both charges, the outcome is MERCHANT_DISPUTE and the merchant is asked to confirm whether the second charge is a duplicate.
