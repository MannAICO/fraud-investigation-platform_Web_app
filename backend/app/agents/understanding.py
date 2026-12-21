"""Understanding the customer's complaint: what kind of dispute it is, and the facts in it.

Two interchangeable back ends:
- Offline: a trained TF-IDF + logistic regression classifier, boosted by keyword rules, plus regex
  fact extraction. Free and deterministic. (Reused from Dispute Copilot, where it scored 94% on a
  held-out test set.)
- OpenAI: a chat model through LangChain with a structured (Pydantic) output schema.
  Falls back to offline automatically if the call fails.

The model only reads language. It never decides the outcome: that is done by rules.py.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from functools import lru_cache
from typing import Literal, Optional

from pydantic import BaseModel, Field

from ..config import settings

REASONS = ["duplicate_charge", "unrecognized_transaction", "subscription_cancelled",
           "item_not_received", "wrong_amount", "other"]


@dataclass
class Facts:
    reason: str
    confidence: float
    cancellation_evidence: bool
    contacted_merchant: bool
    expected_amount: Optional[float]
    card_possession: str          # in_possession | lost_or_stolen | unknown
    rationale: str
    source: str

    def dict(self) -> dict:
        return asdict(self)


PATTERNS: dict[str, list[tuple[str, float]]] = {
    "subscription_cancelled": [
        (r"\bsubscri", 3), (r"\bmembership\b", 3), (r"\brenew", 2.5), (r"\bcancel", 2),
        (r"\bplan\b", 1.5), (r"\bunsubscri", 3), (r"\bmonthly\b", 1),
    ],
    "item_not_received": [
        (r"never (arrived|came|showed up|turned up)", 4), (r"not (been )?(delivered|received)", 4),
        (r"nothing (was |has been )?delivered", 4), (r"\bpackage\b|\bparcel\b", 2),
        (r"\bdeliver", 2), (r"\bshipp", 2), (r"waiting for", 1.5), (r"\barrive", 1.5),
    ],
    "duplicate_charge": [
        (r"\btwice\b", 4), (r"two (identical|same)|2 times|two times", 4), (r"\bdouble", 3.5),
        (r"\bduplicat", 4), (r"\bagain\b", 2), (r"second (identical )?(charge|payment)", 3),
        (r"(same|identical) (amount|payment|charge)", 2), (r"only paid once|paid once", 2),
    ],
    "unrecognized_transaction": [
        (r"(don'?t|do not|didn'?t|did not) recogni[sz]e", 4), (r"never made", 4),
        (r"wasn'?t me|was not me", 4), (r"\bstolen\b|\bhacked\b|\bcompromised\b", 3),
        (r"unauthori[sz]ed|not authori[sz]e|didn'?t authori[sz]e|did not authori[sz]e", 4),
        (r"(didn'?t|did not) make", 3.5), (r"no idea what", 3), (r"someone (has )?used", 4),
        (r"never (shopped|bought|been)", 3), (r"\bfraud", 3),
    ],
    "wrong_amount": [
        (r"overcharg", 4), (r"more than (the )?(price|agreed|it should|quoted)", 4),
        (r"higher than", 3), (r"agreed price|price we agreed", 3), (r"should have been", 3),
        (r"\bquoted\b", 2.5), (r"wrong amount|incorrect amount", 4), (r"extra (charge|amount)", 2),
    ],
}

EVIDENCE = re.compile(
    r"confirm(ation|ed|ing)|reference|\bref\b|cancel+(ed|ation)? (it |them )?on \d|cancel+ed (it )?on|"
    r"cancellation (number|id|email|code)|receipt|screenshot|proof of cancel",
    re.IGNORECASE,
)
CONTACT = re.compile(
    r"(emailed|e-mailed|contacted|called|phoned|messaged|rang|reached out to|spoke (to|with)|wrote to|complained to|chased)"
    r"|(my|several|multiple|\d+) (emails|messages|calls)|no (reply|response|answer|luck)|nothing back|"
    r"(haven'?t|have not|hasn'?t|has not|not|didn'?t|won'?t|will not|never) (responded|replied|answer(ed)?|got back|get back|heard back)|"
    r"ignor(e|es|ed|ing) me|keep ignoring",
    re.IGNORECASE,
)
EXPECTED = re.compile(
    r"(agreed price|should have been|should be|quoted|expected|price (was|is|on|of|listed)|supposed to be|meant to be|"
    r"agreed on|agreed to|advertised|listed (at|as)|estimate (was|of))"
    r"[^0-9]{0,30}?(\d+(?:[.,]\d{1,2})?)",
    re.IGNORECASE,
)


POSSESSION_YES = re.compile(r"(still )?(have|got|holding) (my|the) card|card is (still )?(with me|in my (wallet|purse|possession))|"
                            r"in my (wallet|purse|possession)|never lost (my|the) card|card (is )?(safe|with me)", re.IGNORECASE)
POSSESSION_NO = re.compile(r"(lost|misplaced|stolen|dropped) (my|the) (card|wallet|purse)|(card|wallet|purse) (was|got|has been) (lost|stolen)|"
                           r"can'?t find my (card|wallet)|pickpocket", re.IGNORECASE)


class OfflineUnderstanding:
    """Trained classifier, boosted by keyword rules when they match (weight chosen on dev data)."""

    name = "offline"
    KW_WEIGHT = 0.3

    def __init__(self) -> None:
        from .classifier import IntentClassifier

        self.clf = IntentClassifier(settings.data_dir / "training" / "intents.jsonl")

    def keyword_scores(self, text: str) -> tuple[dict[str, float], dict[str, list[str]]]:
        low = text.lower()
        scores = {r: 0.0 for r in PATTERNS}
        hits: dict[str, list[str]] = {r: [] for r in PATTERNS}
        for reason, pats in PATTERNS.items():
            for pat, w in pats:
                m = re.search(pat, low)
                if m:
                    scores[reason] += w
                    hits[reason].append(m.group(0))
        return scores, hits

    def understand(self, text: str) -> Facts:
        scores, hits = self.keyword_scores(text)
        total = sum(scores.values())
        ml = self.clf.predict_proba(text)
        if total == 0:
            blend = {r: ml.get(r, 0.0) for r in REASONS}
        else:
            kw = {r: sc / total for r, sc in scores.items()}
            blend = {r: self.KW_WEIGHT * kw.get(r, 0.0) + (1 - self.KW_WEIGHT) * ml.get(r, 0.0) for r in REASONS}
        reason = max(blend, key=blend.get)
        conf = round(blend[reason] / sum(blend.values()), 2)
        top = max(ml, key=ml.get)
        why = f"Classifier: {top} ({ml[top]:.2f})" + (f"; keywords: {', '.join(hits[reason][:3])}" if hits.get(reason) else "")
        return facts_from_text(text, reason, conf, why, self.name)


def facts_from_text(text: str, reason: str, conf: float, why: str, source: str) -> Facts:
    exp = EXPECTED.search(text)
    possession = "unknown"
    if POSSESSION_NO.search(text):
        possession = "lost_or_stolen"
    elif POSSESSION_YES.search(text):
        possession = "in_possession"
    return Facts(reason=reason, confidence=conf, cancellation_evidence=bool(EVIDENCE.search(text)),
                 contacted_merchant=bool(CONTACT.search(text)),
                 expected_amount=float(exp.group(len(exp.groups())).replace(",", ".")) if exp else None,
                 card_possession=possession, rationale=why, source=source)


class ComplaintFacts(BaseModel):
    """Structured output schema for the LLM."""
    reason: Literal["duplicate_charge", "unrecognized_transaction", "subscription_cancelled",
                    "item_not_received", "wrong_amount", "other"]
    confidence: float = Field(ge=0, le=1)
    cancellation_evidence: bool = Field(description="True only if the customer gives a cancellation date, confirmation or reference")
    contacted_merchant: bool = Field(description="True only if the customer says they already contacted the merchant")
    expected_amount: Optional[float] = Field(description="Amount the customer says they should have paid, else null")
    card_possession: Literal["in_possession", "lost_or_stolen", "unknown"]
    rationale: str = Field(description="One short sentence")


PROMPT = """You read card dispute complaints for a bank. Personal data has already been masked.
Classify the complaint and extract only facts the customer actually states. Use "other" when the
complaint does not say what went wrong, and "unknown" when card possession is not mentioned.

Complaint: {complaint}"""


class OpenAIUnderstanding:
    name = "openai"

    def __init__(self) -> None:
        from langchain_core.prompts import ChatPromptTemplate
        from langchain_openai import ChatOpenAI

        llm = ChatOpenAI(model=settings.openai_model, temperature=0, api_key=settings.openai_api_key, base_url=settings.openai_base_url, timeout=20)
        self.chain = ChatPromptTemplate.from_template(PROMPT) | llm.with_structured_output(ComplaintFacts)
        self.fallback = OfflineUnderstanding()

    def understand(self, text: str) -> Facts:
        try:
            out: ComplaintFacts = self.chain.invoke({"complaint": text})
            return Facts(**out.model_dump(), source=self.name)
        except Exception as exc:
            f = self.fallback.understand(text)
            f.rationale = f"OpenAI failed ({type(exc).__name__}); offline used. " + f.rationale
            return f


@lru_cache(maxsize=4)
def _understanding(api_key: str, base_url: str | None):
    return OpenAIUnderstanding() if api_key else OfflineUnderstanding()


def get_understanding():
    """Cached per configuration, so changing the key or endpoint takes effect without a restart."""
    return _understanding(settings.openai_api_key, settings.openai_base_url)
