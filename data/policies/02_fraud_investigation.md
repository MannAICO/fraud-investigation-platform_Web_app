# Unauthorised Transactions and Fraud Investigation (Synthetic Policy)

## FR-1 Machine learning risk assessment
FR-1.1: Every unrecognised or unauthorised transaction is scored by the approved fraud model.
FR-1.2: A score at or above the model's approved threshold means the transaction is likely fraudulent.
FR-1.3: The investigation report must show the score, the threshold, the model version and the main factors behind the score.

## FR-2 Fraud pattern indicators
FR-2.1: Investigators must check for known fraud patterns on the card around the disputed transaction:
- Card testing: several small online payments within a short time, often followed by a larger one.
- Account takeover: online payments from a device never seen before, often from another country or at night.
- Impossible travel: in-person payments in different countries too close together in time.
- Unusual spending: amounts far above the customer's normal spending at merchants they have never used.
FR-2.2: Pattern indicators support the model score. They are listed as evidence in the report.

## FR-3 Fraud confirmed
FR-3.1: The recommended outcome is FRAUD_CONFIRMED when the model score is at or above the threshold, or when the investigation finds a strong fraud pattern that the real-time model cannot see: card testing, impossible travel, or a new device combined with unusual spending.
FR-3.2: The card must be blocked to prevent further losses, and a provisional credit issued for every transaction linked to the same fraud episode.
FR-3.3: Blocking the card and issuing credit only happen after analyst approval (see DP-5.1).

## FR-4 Information required from the customer
FR-4.1: For every suspected fraud case, the customer must confirm whether the physical card is still in their possession, lost or stolen.
FR-4.2: For suspected fraud totalling 500.00 or more, the customer must sign a fraud declaration before the provisional credit becomes final.

## FR-5 Low-risk unrecognised transactions
FR-5.1: If the model score is below the threshold and the customer has three or more earlier transactions at the same merchant, the charge is most likely a billing issue with a known merchant. The outcome is MERCHANT_DISPUTE.
FR-5.2: For any other score below the threshold, the investigator must request more information. Customers often do not recognise a merchant's billing name, or a family member may have made the purchase.
FR-5.3: If, after checking with their household, the customer confirms that nobody made the purchase and they do not know the merchant, the outcome is MERCHANT_DISPUTE so the merchant must prove the customer authorised it.
FR-5.4: If, after checking, the customer recognises the transaction (a family member or the merchant's billing name), the outcome is DECLINE.

## FR-6 Linked transactions
FR-6.1: Transactions on the same card that share the disputed transaction's device, burst of activity or foreign location within 24 hours must be reviewed as part of the same episode.
