"""Follow-up information (policy DP-7).

Each missing item the rules engine can request has a small, structured form, so the customer's answer can
be used by the next investigation run without guessing. `apply()` turns the answers into fact overrides.
"""

from __future__ import annotations

import re
from typing import Any

FORMS: dict[str, dict[str, Any]] = {
    "card_possession_status": {
        "label": "Do you still have your card?", "kind": "choice",
        "options": [["in_possession", "Yes, the card is with me"], ["lost_or_stolen", "No, it was lost or stolen"]]},
    "fraud_declaration": {
        "label": "Fraud declaration", "kind": "declaration",
        "text": "I declare that I did not make or authorise the disputed transactions, and that the information I have "
                "given is true. Type your full name to sign."},
    "purchase_confirmation": {
        "label": "Please check with your household and the merchant name", "kind": "choice",
        "options": [["not_recognised", "Nobody in my household made it and I don't know this merchant"],
                    ["recognised", "I now recognise it (a family member, or the merchant's billing name)"]]},
    "both_charges_statement": {
        "label": "Statement or screenshot showing both charges", "kind": "file", "file_required": True},
    "cancellation_proof": {
        "label": "Cancellation date and confirmation", "kind": "text", "file_optional": True,
        "placeholder": "e.g. Cancelled on 2 November, reference CX-2231"},
    "merchant_contact_proof": {
        "label": "When and how did you contact the merchant?", "kind": "text", "file_optional": True,
        "placeholder": "e.g. Emailed support@shop on 1 December, no reply"},
    "receipt_or_quote": {
        "label": "What price did you agree to pay?", "kind": "amount", "file_optional": True},
    "dispute_description": {
        "label": "Please describe what is wrong with this charge", "kind": "text"},
    "transaction_details": {
        "label": "Which transaction do you mean?", "kind": "transaction"},
}


class InvalidAnswer(ValueError):
    pass


def validate(item: str, value: Any, note: str | None, has_files: bool) -> dict:
    """Check one answer and return the normalised response stored on the missing-info row."""
    form = FORMS.get(item)
    if not form:
        raise InvalidAnswer(f"Unknown item {item}")
    kind = form["kind"]
    note = (note or "").strip()[:1000] or None
    if kind == "choice":
        allowed = [o[0] for o in form["options"]]
        if value not in allowed:
            raise InvalidAnswer(f"Choose one of: {', '.join(allowed)}")
    elif kind == "declaration":
        if not isinstance(value, str) or len(value.strip()) < 3:
            raise InvalidAnswer("Type your full name to sign the declaration")
        value = value.strip()[:120]
    elif kind == "amount":
        try:
            value = round(float(str(value).replace(",", "")), 2)
        except (TypeError, ValueError):
            raise InvalidAnswer("Enter the agreed price as a number")
        if value <= 0:
            raise InvalidAnswer("The agreed price must be more than zero")
    elif kind == "file":
        if not has_files:
            raise InvalidAnswer("Please attach the file")
        value = "file_attached"
    elif kind == "text":
        if not (isinstance(value, str) and len(value.strip()) >= 5) and not has_files:
            raise InvalidAnswer("Please add a few words of detail")
        value = (value or "").strip()[:2000] if isinstance(value, str) else ""
    elif kind == "transaction":
        if not isinstance(value, str) or not re.fullmatch(r"TXN-?\w{4,16}", value.strip(), re.I):
            raise InvalidAnswer("Pick the transaction from the list")
        value = value.strip().upper()
    return {"value": value, "note": note}


def apply(facts: dict, supplied: dict[str, dict]) -> dict:
    """Return facts updated with the customer's answers. `supplied`: item -> {value, note, attachments}."""
    f = dict(facts)
    for item, r in supplied.items():
        v, has_files = r.get("value"), bool(r.get("attachments"))
        if item == "card_possession_status" and v in ("in_possession", "lost_or_stolen"):
            f["card_possession"] = v
        elif item == "fraud_declaration":
            f["declaration_signed"] = True
        elif item == "purchase_confirmation":
            f["purchase_confirmation"] = v
        elif item == "both_charges_statement" and has_files:
            f["duplicate_evidence"] = True
        elif item == "cancellation_proof":
            f["cancellation_evidence"] = True
        elif item == "merchant_contact_proof":
            f["contacted_merchant"] = True
        elif item == "receipt_or_quote" and isinstance(v, (int, float)):
            f["expected_amount"] = float(v)
    return f


def summary(supplied: dict[str, dict]) -> list[dict]:
    """Evidence-friendly view of the answers (values, file names and hashes; never the file contents)."""
    out = []
    for item, r in supplied.items():
        form = FORMS.get(item, {})
        value = r.get("value")
        if form.get("kind") == "choice":
            value = dict(form["options"]).get(value, value)
        if form.get("kind") == "declaration":
            value = "signed"
        if form.get("kind") == "file":
            value = "document supplied"
        out.append({"item": item, "question": form.get("label", item), "answer": value, "note": r.get("note"),
                    "attachments": r.get("attachments", []), "answered_by": r.get("answered_by")})
    return out
