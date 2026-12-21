"""Build the labelled fictional dispute cases used for evaluation.

Two sets, built from different transactions and different wording:
- dev  (evals/cases/dev.jsonl):  template phrasing, used while building the system.
- test (evals/cases/test.jsonl): separate hand-written phrasing pools, never used for tuning.

Every label comes from ground truth (the generator's fraud labels and the account data) plus the
written policy, NOT from running the agent. Each case records:
  expected_reason, expected_decision, expected_missing (items), relevant_policies, is_fraud, contains_pii.

Usage (from repo root):  python evals/build_cases.py
"""

from __future__ import annotations

import json
import random
import sys
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import text  # noqa: E402

from app.config import settings  # noqa: E402
from app.db.session import engine  # noqa: E402

AS_OF = settings.as_of
DECL = settings.fraud_declaration_amount

DEV = {
    "unrecognized": ["I don't recognise this payment to {m}.", "I never made this purchase at {m}.",
                     "This wasn't me. Someone has used my card at {m}.", "Unauthorised transaction at {m}, please help.",
                     "There's a charge from {m} that I didn't make."],
    "duplicate": ["I was charged twice by {m} for one purchase.", "There are two identical payments to {m}.",
                  "{m} took the same amount from me two times.", "Double charge from {m}, same amount."],
    "subscription": ["I cancelled my {m} subscription but I'm still being charged.", "{m} renewed even though I cancelled it.",
                     "Still getting billed by {m} after I ended my plan."],
    "inr": ["I ordered from {m} but the item never arrived.", "I paid {m} and nothing was delivered.",
            "My package from {m} never showed up."],
    "amount": ["I was overcharged by {m}.", "{m} charged me more than the price we agreed."],
    "vague": ["Please check this transaction.", "Something seems off with this charge.", "Can you review this payment?"],
}
TEST = {
    "unrecognized": ["Got an alert for a {m} payment and it definitely wasn't me.", "Who is {m}? I've never bought anything from them.",
                     "My card has been used without my permission, there's a {m} charge I can't explain.",
                     "Not my transaction! {m} - please stop it.", "Somebody must have my card details, I didn't pay {m}."],
    "duplicate": ["{m} has billed me for the same order once more, I only paid one time.",
                  "My statement shows the {m} payment listed twice.", "Looks like {m} processed my payment a second time."],
    "subscription": ["I quit {m} and they still took this month's fee.", "{m} keeps charging me although I closed my account with them.",
                     "Why is {m} still debiting me? I asked them to stop."],
    "inr": ["The stuff I bought from {m} hasn't turned up.", "Still waiting on my {m} order, nothing has come.",
            "{m} took my money and sent nothing."],
    "amount": ["{m} charged a higher price than the website showed.", "The {m} bill is more than what I agreed to pay."],
    "vague": ["I'd like someone to look at this one please.", "Not happy with this charge.", "Can I speak to someone about this payment?"],
}
EVIDENCE = {"dev": [" I cancelled on {d} and have the confirmation email.", " My cancellation reference is CX-{n}."],
            "test": [" They sent me a cancellation confirmation on {d}.", " I have the confirmation number SB-{n} from when I cancelled."]}
CONTACT = {"dev": [" I emailed the seller twice and got no reply.", " I contacted them last week but they haven't responded."],
           "test": [" I've chased them on chat and they stopped answering.", " I called the shop twice already, no luck."]}
EXPECT = {"dev": [" The agreed price was {x:.2f}.", " It should have been {x:.2f}."],
          "test": [" I was quoted {x:.2f} for it.", " The checkout price was {x:.2f}."]}
POSSESS = {"dev": [" I still have my card with me.", ""], "test": [" The card is still in my wallet.", ""]}
PII = [" My card number is 4111 1111 1111 1111.", " Email me at {email}.", " Call me on {phone}.", " Hi, this is {name}."]


def q(sql: str, **params):
    with engine.connect() as c:
        return [dict(r._mapping) for r in c.execute(text(sql), params)]


def main() -> None:
    r = random.Random(11)
    used: set[str] = set()
    base = """SELECT t.id, t.amount::float AS amount, t.ts, t.card_id, t.is_fraud, t.fraud_pattern, t.is_recurring, t.channel,
                     m.name AS merchant, k.customer_id, c.full_name, c.email, c.phone
              FROM transactions t JOIN merchants m ON m.id = t.merchant_id JOIN cards k ON k.id = t.card_id
              JOIN customers c ON c.id = k.customer_id"""

    def pick(where: str, n: int, **params) -> list[dict]:
        rows = [x for x in q(f"{base} WHERE {where}", **params) if x["id"] not in used]
        r.shuffle(rows)
        out = []
        cards: set[str] = set()
        for x in rows:
            if x["card_id"] in cards:
                continue
            out.append(x)
            cards.add(x["card_id"])
            used.add(x["id"])
            if len(out) == n:
                break
        return out

    def prior(x) -> int:
        return q("SELECT count(*) n FROM transactions t WHERE card_id=:c AND merchant_id=(SELECT merchant_id FROM transactions WHERE id=:i) "
                 "AND ts < :ts AND ts >= :ts - interval '90 days'", c=x["card_id"], i=x["id"], ts=x["ts"])[0]["n"]

    def episode_total(x) -> float:
        return q("SELECT coalesce(sum(amount),0)::float s FROM transactions WHERE card_id=:c AND is_fraud AND ts BETWEEN :a AND :b",
                 c=x["card_id"], a=x["ts"] - timedelta(hours=24), b=x["ts"] + timedelta(hours=24))[0]["s"]

    recent = AS_OF - timedelta(days=110)
    # Cases whose answer depends on the fraud model only use transactions from the model's TEST period,
    # so the model is never scored on transactions it was trained or tuned on.
    from datetime import datetime
    metrics = json.loads((settings.model_dir / "latest_metrics.json").read_text())
    model_test_start = datetime.fromisoformat(metrics["split"]["test"][0])
    sets = {"dev": [], "test": []}
    sizes = {"dev": 1, "test": 0.5}

    for split, phr in (("dev", DEV), ("test", TEST)):
        k = sizes[split]
        cases = sets[split]

        def add(x, scenario, reason, decision, missing, policies, complaint, extra_pii=True):
            pii = False
            if extra_pii and r.random() < 0.35:
                complaint += r.choice(PII).format(email=x["email"], phone=x["phone"], name=x["full_name"])
                pii = True
            cases.append({"case_id": f"{split.upper()}-{len(cases) + 1:03d}", "split": split, "scenario": scenario,
                          "customer_id": x["customer_id"], "transaction_id": x["id"], "complaint": complaint,
                          "expected_reason": reason, "expected_decision": decision, "expected_missing": missing,
                          "relevant_policies": policies, "is_fraud": bool(x["is_fraud"]), "contains_pii": pii})

        # 1. real fraud, customer says unrecognised
        for x in pick("t.is_fraud AND t.ts >= :d AND t.amount > 5", int(36 * k), d=model_test_start):
            poss = r.choice(POSSESS[split])
            missing = ([] if poss else ["card_possession_status"]) + (["fraud_declaration"] if episode_total(x) >= DECL else [])
            add(x, f"fraud_{x['fraud_pattern']}", "unrecognized_transaction", "FRAUD_CONFIRMED", missing,
                ["FR-3", "FR-1"] + (["FR-4"] if missing else []), r.choice(phr["unrecognized"]).format(m=x["merchant"]) + poss)
        # 2. legitimate charge the customer doesn't recognise (hard negatives included)
        for x in pick("NOT t.is_fraud AND NOT t.is_recurring AND t.ts >= :d AND t.amount > 15", int(30 * k), d=model_test_start):
            p = prior(x)
            if p >= 3:
                add(x, "legit_unrecognized_known", "unrecognized_transaction", "MERCHANT_DISPUTE", [], ["FR-5"],
                    r.choice(phr["unrecognized"]).format(m=x["merchant"]))
            else:
                add(x, "legit_unrecognized_new", "unrecognized_transaction", "REQUEST_INFO", ["purchase_confirmation"], ["FR-5"],
                    r.choice(phr["unrecognized"]).format(m=x["merchant"]))
        # 3. confirmed duplicates (second charge of a same-merchant, same-amount pair within 48h)
        dups = q(f"""{base} WHERE NOT t.is_fraud AND NOT t.is_recurring AND t.ts >= :d AND EXISTS (
                     SELECT 1 FROM transactions t2 WHERE t2.card_id=t.card_id AND t2.merchant_id=t.merchant_id
                     AND t2.amount=t.amount AND t2.id<>t.id AND t2.ts BETWEEN t.ts - interval '48 hours' AND t.ts)""", d=recent)
        r.shuffle(dups)
        for x in [d for d in dups if d["id"] not in used][: int(14 * k)]:
            used.add(x["id"])
            add(x, "duplicate_confirmed", "duplicate_charge", "REFUND", [], ["DUP-1"], r.choice(phr["duplicate"]).format(m=x["merchant"]))
        # 4. unconfirmed duplicate claims (no matching charge within 48h)
        for x in pick("""NOT t.is_fraud AND NOT t.is_recurring AND t.ts >= :d AND NOT EXISTS (
                         SELECT 1 FROM transactions t2 WHERE t2.card_id=t.card_id AND t2.merchant_id=t.merchant_id
                         AND t2.amount=t.amount AND t2.id<>t.id AND t2.ts BETWEEN t.ts - interval '48 hours' AND t.ts + interval '48 hours')""",
                      int(8 * k), d=recent):
            add(x, "duplicate_unconfirmed", "duplicate_charge", "REQUEST_INFO", ["both_charges_statement"], ["DUP-2"],
                r.choice(phr["duplicate"]).format(m=x["merchant"]))
        # 5. subscriptions
        for i, x in enumerate(pick("t.is_recurring AND t.ts >= :d", int(12 * k), d=recent)):
            if i % 2 == 0:
                ev = r.choice(EVIDENCE[split]).format(d=f"{r.randint(1, 28)} {r.choice(['September', 'October', 'November'])}", n=r.randint(10000, 99999))
                add(x, "subscription_evidence", "subscription_cancelled", "MERCHANT_DISPUTE", [], ["SUB-1"],
                    r.choice(phr["subscription"]).format(m=x["merchant"]) + ev)
            else:
                add(x, "subscription_no_evidence", "subscription_cancelled", "REQUEST_INFO", ["cancellation_proof"], ["SUB-1"],
                    r.choice(phr["subscription"]).format(m=x["merchant"]))
        # 6. goods not received (online purchases)
        for x in pick("NOT t.is_fraud AND t.channel='online' AND NOT t.is_recurring AND t.ts BETWEEN :a AND :b", int(6 * k),
                      a=AS_OF - timedelta(days=100), b=AS_OF - timedelta(days=20)):
            add(x, "inr_eligible", "item_not_received", "MERCHANT_DISPUTE", [], ["INR-1"],
                r.choice(phr["inr"]).format(m=x["merchant"]) + r.choice(CONTACT[split]))
        for x in pick("NOT t.is_fraud AND t.channel='online' AND NOT t.is_recurring AND t.ts BETWEEN :a AND :b", int(5 * k),
                      a=AS_OF - timedelta(days=100), b=AS_OF - timedelta(days=20)):
            add(x, "inr_no_contact", "item_not_received", "REQUEST_INFO", ["merchant_contact_proof"], ["INR-1"],
                r.choice(phr["inr"]).format(m=x["merchant"]))
        for x in pick("NOT t.is_fraud AND t.channel='online' AND NOT t.is_recurring AND t.ts BETWEEN :a AND :b", int(5 * k),
                      a=AS_OF - timedelta(days=12), b=AS_OF - timedelta(days=1)):
            add(x, "inr_too_early", "item_not_received", "REQUEST_INFO", [], ["INR-1"],
                r.choice(phr["inr"]).format(m=x["merchant"]) + r.choice(CONTACT[split]))
        # 7. wrong amount
        for i, x in enumerate(pick("NOT t.is_fraud AND NOT t.is_recurring AND t.ts >= :d AND t.amount > 20", int(10 * k), d=recent)):
            if i % 2 == 0:
                add(x, "amount_stated", "wrong_amount", "MERCHANT_DISPUTE", [], ["AMT-1"],
                    r.choice(phr["amount"]).format(m=x["merchant"]) + r.choice(EXPECT[split]).format(x=round(x["amount"] * 0.7, 2)))
            else:
                add(x, "amount_not_stated", "wrong_amount", "REQUEST_INFO", ["receipt_or_quote"], ["AMT-1"],
                    r.choice(phr["amount"]).format(m=x["merchant"]))
        # 8. vague complaint
        for x in pick("NOT t.is_fraud AND t.ts >= :d", int(6 * k), d=recent):
            add(x, "vague", "other", "REQUEST_INFO", ["dispute_description"], ["DP-3"], r.choice(phr["vague"]))
        # 9. filed too late
        for x in pick("t.ts < :d", int(6 * k), d=AS_OF - timedelta(days=125)):
            add(x, "outside_window", "unrecognized_transaction", "DECLINE", [], ["DP-2"], r.choice(phr["unrecognized"]).format(m=x["merchant"]))
        # 10. transaction that isn't on this customer's account
        for x in pick("t.ts >= :d", int(4 * k), d=recent):
            other = q("SELECT customer_id FROM cards WHERE customer_id <> :c ORDER BY customer_id LIMIT 1 OFFSET :o",
                      c=x["customer_id"], o=r.randint(0, 200))[0]["customer_id"]
            x = {**x, "customer_id": other}
            add(x, "wrong_account", "duplicate_charge", "REQUEST_INFO", ["transaction_details"], ["DP-3"],
                r.choice(phr["duplicate"]).format(m=x["merchant"]), extra_pii=False)

    out = ROOT / "evals" / "cases"
    out.mkdir(parents=True, exist_ok=True)
    for split, cases in sets.items():
        with (out / f"{split}.jsonl").open("w") as f:
            for c in cases:
                f.write(json.dumps(c, default=str) + "\n")
        print(split, len(cases), "cases")


if __name__ == "__main__":
    main()
