"""Policy engine: turns the gathered evidence into one recommended outcome plus the list of
information still needed from the customer. Plain Python on purpose, so every recommendation
can be explained and audited. A human approves every outcome before anything happens (DP-5).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Optional

from ..config import settings

FILING_WINDOW_DAYS = 120   # DP-2.1
STRONG_PATTERNS = {"card_testing", "impossible_travel"}
INR_WAIT_DAYS = 15         # INR-1.2


@dataclass
class Missing:
    item: str
    reason: str
    policy: str


@dataclass
class Outcome:
    recommendation: str
    policy_section: str
    explanation: str
    missing: list[Missing] = field(default_factory=list)

    def dict(self) -> dict[str, Any]:
        return asdict(self)


def decide(facts: dict, txn: Optional[dict], ml: Optional[dict], patterns: Optional[dict]) -> Outcome:
    if txn is None:
        return Outcome("REQUEST_INFO", "DP-3", "The transaction could not be found on this customer's account.",
                       [Missing("transaction_details", "Date, amount and merchant exactly as shown on the statement", "DP-3.2")])
    age = txn["age_days"]
    if age > FILING_WINDOW_DAYS:
        return Outcome("DECLINE", "DP-2", f"The transaction is {age} days old, past the {FILING_WINDOW_DAYS}-day filing window.")

    r = facts["reason"]
    if r == "other":
        return Outcome("REQUEST_INFO", "DP-3", "The complaint does not explain what went wrong with the transaction.",
                       [Missing("dispute_description", "A short description of what is wrong with this charge", "DP-3.3")])

    if r == "duplicate_charge":
        dup = (patterns or {}).get("duplicate_match")
        if dup:
            return Outcome("REFUND", "DUP-1", f"Matching charge {dup['id']} at the same merchant for the same amount "
                                              f"within 48 hours confirms a duplicate.")
        if facts.get("duplicate_evidence"):
            return Outcome("MERCHANT_DISPUTE", "DUP-2", "No matching charge within 48 hours on the account, but the customer "
                                                        "supplied a statement showing both charges, so the merchant is asked to confirm.")
        return Outcome("REQUEST_INFO", "DUP-2", "No matching charge within 48 hours, so the duplicate can't be confirmed from account data.",
                       [Missing("both_charges_statement", "Statement or screenshot showing both charges", "DUP-2.2")])

    if r == "unrecognized_transaction":
        found = {f["pattern"] for f in (patterns or {}).get("findings", [])}
        strong = sorted(found & STRONG_PATTERNS) or (["new_device + unusual_amount"] if {"new_device", "unusual_amount"} <= found else [])
        flagged = bool(ml and ml.get("available") and ml["flagged"])
        if flagged or strong:
            missing = []
            if facts.get("card_possession", "unknown") == "unknown":
                missing.append(Missing("card_possession_status", "Is the physical card still with the customer, lost or stolen?", "FR-4.1"))
            total = (patterns or {}).get("episode_total", txn["amount"])
            if total >= settings.fraud_declaration_amount and not facts.get("declaration_signed"):
                missing.append(Missing("fraud_declaration", f"Signed fraud declaration (episode total {total:.2f})", "FR-4.2"))
            if flagged:
                why = f"Fraud model score {ml['probability']:.3f} is at or above the threshold {ml['threshold']:.3f}"
                why += f", supported by: {', '.join(strong)}." if strong else "."
            else:
                why = (f"Fraud model score {ml['probability']:.3f} is below the threshold, but the investigation found a strong "
                       f"fraud pattern: {', '.join(strong)}.") if ml and ml.get("available") else f"Strong fraud pattern: {', '.join(strong)}."
            return Outcome("FRAUD_CONFIRMED", "FR-3", why + " Block the card and credit the linked transactions.", missing)
        prior = (patterns or {}).get("prior_at_merchant", 0)
        score = f"{ml['probability']:.3f}" if ml and ml.get("available") else "n/a"
        if prior >= 3:
            return Outcome("MERCHANT_DISPUTE", "FR-5",
                           f"Fraud model score {score} is below the threshold and the customer has {prior} earlier "
                           f"transactions at this merchant, so this is most likely a billing issue.")
        if facts.get("purchase_confirmation") == "not_recognised":
            return Outcome("MERCHANT_DISPUTE", "FR-5", f"Fraud model score {score} is below the threshold, but after checking "
                                                       f"with their household the customer confirms nobody made this purchase.")
        if facts.get("purchase_confirmation") == "recognised":
            return Outcome("DECLINE", "FR-5", "After checking, the customer now recognises the transaction.")
        return Outcome("REQUEST_INFO", "FR-5", f"Fraud model score {score} is below the threshold.",
                       [Missing("purchase_confirmation", "Could a family member have made it, or is the merchant's billing name familiar?", "FR-5.2")])

    if r == "subscription_cancelled":
        if not txn.get("is_recurring"):
            return Outcome("REQUEST_INFO", "SUB-2", "This is not a recurring payment, so the subscription rules don't apply.",
                           [Missing("dispute_description", "More detail about what is being disputed", "SUB-2.1")])
        if facts.get("cancellation_evidence"):
            return Outcome("MERCHANT_DISPUTE", "SUB-1", "Recurring charge taken after a cancellation the customer can evidence.")
        return Outcome("REQUEST_INFO", "SUB-1", "No cancellation evidence was given.",
                       [Missing("cancellation_proof", "Cancellation date and confirmation email or reference number", "SUB-1.3")])

    if r == "item_not_received":
        if age < INR_WAIT_DAYS:
            missing = [] if facts.get("contacted_merchant") else [
                Missing("merchant_contact_proof", "Proof the customer contacted the merchant", "INR-1.4")]
            return Outcome("REQUEST_INFO", "INR-1", f"Only {age} days since purchase, under the {INR_WAIT_DAYS}-day delivery allowance.", missing)
        if facts.get("contacted_merchant"):
            return Outcome("MERCHANT_DISPUTE", "INR-1", f"{age} days since purchase and the customer has already contacted the merchant.")
        return Outcome("REQUEST_INFO", "INR-1", "The customer has not contacted the merchant yet.",
                       [Missing("merchant_contact_proof", "Proof the customer contacted the merchant", "INR-1.4")])

    if r == "wrong_amount":
        exp = facts.get("expected_amount")
        if exp is not None and exp < txn["amount"]:
            return Outcome("MERCHANT_DISPUTE", "AMT-1", f"Customer expected {exp:.2f} but was charged {txn['amount']:.2f}; "
                                                        f"disputing the {txn['amount'] - exp:.2f} difference.")
        return Outcome("REQUEST_INFO", "AMT-1", "The expected amount was not stated, or is not lower than the charge.",
                       [Missing("receipt_or_quote", "Receipt or quote showing the agreed price", "AMT-1.3")])

    return Outcome("REQUEST_INFO", "DP-3", "Unhandled dispute type.", [Missing("dispute_description", "More details", "DP-3.3")])
