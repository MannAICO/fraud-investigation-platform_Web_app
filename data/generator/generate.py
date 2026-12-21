"""Synthetic bank data: customers, cards, merchants and ~50,000 card transactions.

Everything is fictional. The same seed always produces exactly the same data.

What makes it realistic enough to be a fair test for the fraud model:
- Four fraud patterns seen in real card fraud: card testing, account takeover, stolen card
  used in shops, and quiet card-not-present fraud that looks almost normal.
- "Hard negatives": legitimate behaviour that looks suspicious, such as holidays abroad,
  a new phone, late-night purchases and one-off big purchases at new shops.
- Duplicate and near-duplicate charges, and monthly subscriptions, for the dispute scenarios.

Fraud is about 1% of transactions, much higher than real life, so there is enough to learn from.
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

SEED = 7
AS_OF = datetime(2026, 12, 15, 12, 0, 0)       # "today" in the demo
DAYS = 180
START = AS_OF - timedelta(days=DAYS)

HOME_COUNTRIES = ["IN", "GB", "US"]
TRAVEL_COUNTRIES = ["FR", "DE", "AE", "SG", "TH", "ES", "IT", "NL", "JP"]
ALL_COUNTRIES = HOME_COUNTRIES + TRAVEL_COUNTRIES

# category: (mcc, median amount, spread, card-present share, risk)
CATEGORIES = {
    "grocery": ("5411", 45, 0.55, 0.97, "low"),
    "restaurant": ("5812", 32, 0.55, 0.95, "low"),
    "cafe": ("5814", 6, 0.40, 0.98, "low"),
    "fuel": ("5541", 50, 0.35, 0.99, "low"),
    "transport": ("4111", 9, 0.50, 0.60, "low"),
    "retail": ("5311", 60, 0.75, 0.85, "low"),
    "pharmacy": ("5912", 22, 0.55, 0.95, "low"),
    "electronics": ("5732", 170, 0.85, 0.45, "medium"),
    "online_retail": ("5999", 45, 0.85, 0.00, "medium"),
    "entertainment": ("7832", 25, 0.50, 0.40, "low"),
    "travel": ("4511", 320, 0.65, 0.00, "medium"),
    "hotel": ("7011", 170, 0.55, 0.60, "medium"),
}
HIGH_RISK = {
    "crypto": "6051",
    "gift_cards": "5947",
    "jewelry": "5944",
    "gambling": "7995",
}
SUBSCRIPTIONS = [("StreamFlix", 15.99), ("CloudBox Storage", 9.99), ("FitLife Gym", 39.00),
                 ("NewsDaily Plus", 7.50), ("TuneWave Music", 10.99), ("LearnHub Pro", 24.00)]

PREFIX = ["Metro", "Urban", "Royal", "Green", "Blue", "City", "Prime", "Sunrise", "Corner", "Golden",
          "Silver", "Star", "North", "Harbour", "Lotus", "Maple", "Cedar", "Summit", "Bright", "Nova"]
WORD = {
    "grocery": "Grocers", "restaurant": "Kitchen", "cafe": "Cafe", "fuel": "Fuel", "transport": "Transit",
    "retail": "Stores", "pharmacy": "Pharmacy", "electronics": "Electronics", "online_retail": "Online",
    "entertainment": "Cinemas", "travel": "Airways", "hotel": "Hotels",
    "crypto": "Crypto Exchange", "gift_cards": "Gift Cards", "jewelry": "Jewellers", "gambling": "Bet",
}
FIRST = ["Aarav", "Priya", "Rohan", "Ananya", "Vikram", "Sara", "Kabir", "Meera", "Arjun", "Isha", "Dev", "Nisha",
         "James", "Olivia", "Daniel", "Emma", "Noah", "Ava", "Liam", "Sophia", "Ethan", "Zara", "Oscar", "Lily",
         "Mason", "Chloe", "Lucas", "Grace", "Henry", "Ruby"]
LAST = ["Shah", "Patel", "Mehta", "Iyer", "Rao", "Khan", "Singh", "Desai", "Joshi", "Nair",
        "Carter", "Bennett", "Hughes", "Walker", "Brooks", "Reed", "Foster", "Hayes", "Cole", "Ali"]


@dataclass
class Data:
    customers: pd.DataFrame
    cards: pd.DataFrame
    merchants: pd.DataFrame
    transactions: pd.DataFrame


def pan_token(pan: str, key: str) -> str:
    return hmac.new(key.encode(), pan.encode(), hashlib.sha256).hexdigest()


class Generator:
    def __init__(self, seed: int = SEED, n_customers: int = 300, pan_key: str = "dev-only-pan-key") -> None:
        self.r = np.random.default_rng(seed)
        self.n_customers = n_customers
        self.pan_key = pan_key
        self.merchants: list[dict] = []
        self.txns: list[dict] = []
        self._m = 0
        self._t = 0

    # --- helpers -----------------------------------------------------------------------
    def mid(self) -> str:
        self._m += 1
        return f"MER-{self._m:04d}"

    def tid(self) -> str:
        self._t += 1
        return f"TXN-{self._t:06d}"

    def add_merchant(self, name, category, mcc, country, risk) -> dict:
        m = {"id": self.mid(), "name": name, "mcc": mcc, "category": category, "country": country, "risk_level": risk}
        self.merchants.append(m)
        return m

    def add_txn(self, card, merchant, amount, ts, channel, country, device=None, ip=None,
                recurring=False, fraud=False, pattern=None) -> dict:
        t = {"id": self.tid(), "card_id": card["id"], "merchant_id": merchant["id"],
             "amount": round(float(max(amount, 0.5)), 2), "currency": "USD", "ts": ts.replace(microsecond=0),
             "channel": channel, "country": country, "device_id": device, "ip_country": ip,
             "is_recurring": recurring, "is_fraud": fraud, "fraud_pattern": pattern}
        self.txns.append(t)
        return t

    def amount(self, category, spend=1.0) -> float:
        _, med, spread, _, _ = CATEGORIES[category]
        return float(self.r.lognormal(np.log(med * spend), spread))

    def at(self, day: datetime, hour_mu=14.0, hour_sd=3.5) -> datetime:
        hour = float(np.clip(self.r.normal(hour_mu, hour_sd), 6, 23.9))
        if self.r.random() < 0.02:                       # legit night owls (hard negatives)
            hour = float(self.r.uniform(0, 5))
        return day + timedelta(hours=hour)

    # --- build ----------------------------------------------------------------------------
    def build_merchants(self) -> None:
        r = self.r
        self.by_country: dict[str, dict[str, list[dict]]] = {}
        for c in ALL_COUNTRIES:
            self.by_country[c] = {}
            per_cat = 6 if c in HOME_COUNTRIES else 2
            for cat, (mcc, _, _, _, risk) in CATEGORIES.items():
                names = r.choice(PREFIX, size=per_cat, replace=False)
                self.by_country[c][cat] = [self.add_merchant(f"{n} {WORD[cat]} {c}", cat, mcc, c, risk) for n in names]
        self.high_risk: list[dict] = []
        for cat, mcc in HIGH_RISK.items():
            for c in r.choice(ALL_COUNTRIES, size=4, replace=False):
                n = r.choice(PREFIX)
                self.high_risk.append(self.add_merchant(f"{n} {WORD[cat]} {c}", cat, mcc, str(c), "high"))
        self.subs = [self.add_merchant(n, "subscription", "4899", "US", "low") for n, _ in SUBSCRIPTIONS]
        self.sub_price = {m["id"]: p for m, (_, p) in zip(self.subs, SUBSCRIPTIONS)}

    def build_customers(self) -> tuple[list[dict], list[dict], list[dict]]:
        r = self.r
        customers, cards, profiles = [], [], []
        for i in range(self.n_customers):
            first, last = FIRST[i % len(FIRST)], LAST[(i * 7) % len(LAST)]
            home = HOME_COUNTRIES[int(r.choice(3, p=[0.4, 0.3, 0.3]))]
            phone = {"IN": f"+91 9{r.integers(100000000, 999999999)}",
                     "GB": f"+44 7700 9{r.integers(10000, 99999)}",
                     "US": f"+1 555 {r.integers(1000000, 9999999)}"}[home]
            cid = f"CUST-{i + 1:04d}"
            customers.append({"id": cid, "full_name": f"{first} {last}",
                              "email": f"{first.lower()}.{last.lower()}{i + 1}@example.com", "phone": phone,
                              "home_country": home, "risk_tier": "standard",
                              "created_at": START - timedelta(days=int(r.integers(200, 3000)))})
            pan = "4" + "".join(str(d) for d in r.integers(0, 10, size=15))
            card = {"id": f"CARD-{i + 1:04d}", "customer_id": cid, "pan_last4": pan[-4:],
                    "pan_token": pan_token(pan, self.pan_key), "status": "active",
                    "issued_at": START - timedelta(days=int(r.integers(30, 900)))}
            cards.append(card)
            dom = self.by_country[home]
            favourite_cats = ["grocery", "restaurant", "cafe", "fuel", "transport", "retail", "pharmacy",
                              "online_retail", "entertainment", "electronics"]
            favs = [dom[cat][int(r.integers(0, len(dom[cat])))] for cat in favourite_cats for _ in range(2)]
            trip = None
            if r.random() < 0.25:
                d0 = int(r.integers(5, DAYS - 12))
                trip = (START + timedelta(days=d0), START + timedelta(days=d0 + int(r.integers(3, 10))),
                        str(r.choice(TRAVEL_COUNTRIES)))
            profiles.append({
                "customer": customers[-1], "card": card, "home": home,
                "spend": float(r.lognormal(0, 0.35)), "rate": float(np.clip(r.gamma(4, 0.25), 0.3, 2.2)),
                "favs": favs, "fav_w": r.dirichlet(np.ones(len(favs)) * 0.6),
                "devices": [f"DEV-{cid[-4:]}-A"] + ([f"DEV-{cid[-4:]}-B"] if r.random() < 0.3 else []),
                "trip": trip, "subs": [self.subs[int(j)] for j in r.choice(len(self.subs), size=int(r.integers(0, 3)), replace=False)],
            })
        return customers, cards, profiles

    def legit_history(self, p: dict) -> None:
        r, card, home = self.r, p["card"], p["home"]
        for d in range(DAYS):
            day = START + timedelta(days=d)
            trip = p["trip"]
            abroad = trip and trip[0] <= day < trip[1]
            for _ in range(r.poisson(p["rate"])):
                if abroad:   # legitimate spending on holiday abroad (hard negative)
                    cat = str(r.choice(["restaurant", "cafe", "retail", "transport", "hotel"]))
                    m = self.by_country[trip[2]][cat][int(r.integers(0, len(self.by_country[trip[2]][cat])))]
                    self.add_txn(card, m, self.amount(cat, p["spend"]), self.at(day), "pos", trip[2], ip=trip[2])
                    continue
                if r.random() < 0.025:   # one-off big purchase at a new shop (hard negative)
                    cat = str(r.choice(["electronics", "travel", "hotel"]))
                    m = self.by_country[home][cat][int(r.integers(0, len(self.by_country[home][cat])))]
                    self.add_txn(card, m, self.amount(cat, p["spend"]) * 2.5, self.at(day), "online", home,
                                 device=p["devices"][0], ip=home)
                    continue
                m = p["favs"][int(r.choice(len(p["favs"]), p=p["fav_w"]))]
                cat = m["category"]
                present = r.random() < CATEGORIES[cat][3]
                if present:
                    self.add_txn(card, m, self.amount(cat, p["spend"]), self.at(day), "pos", home)
                else:
                    dev = p["devices"][int(r.integers(0, len(p["devices"])))]
                    if r.random() < 0.01:  # bought a new phone (hard negative); keep using it after
                        dev = f"DEV-{p['customer']['id'][-4:]}-N{int(r.integers(1, 9))}"
                        p["devices"].append(dev)
                    self.add_txn(card, m, self.amount(cat, p["spend"]), self.at(day), "online", home, device=dev, ip=home)
            if r.random() < 0.004:  # occasional ATM withdrawal
                m = self.by_country[home]["retail"][0]
                self.add_txn(card, m, float(r.choice([40, 60, 100, 200])), self.at(day), "atm", home)
        # monthly subscriptions
        for s in p["subs"]:
            dom = int(r.integers(1, 28))
            month = START.replace(day=1)
            while month < AS_OF:
                ts = month.replace(day=dom, hour=5, minute=int(r.integers(0, 59)))
                if START <= ts < AS_OF:
                    self.add_txn(card, s, self.sub_price[s["id"]], ts, "online", "US", recurring=True)
                month = (month + timedelta(days=32)).replace(day=1)

    def duplicates(self, p: dict) -> None:
        """Genuine duplicate charges (merchant error) and repeat purchases that are not duplicates."""
        r, card, home = self.r, p["card"], p["home"]
        mine = [t for t in self.txns if t["card_id"] == card["id"] and not t["is_recurring"]
                and t["channel"] != "atm" and t["ts"] > AS_OF - timedelta(days=100)]
        if not mine:
            return
        base = mine[int(r.integers(0, len(mine)))]
        m = next(x for x in self.merchants if x["id"] == base["merchant_id"])
        if r.random() < 0.5:
            gap = timedelta(minutes=int(r.integers(1, 30 * 60)))
        else:
            gap = timedelta(days=int(r.integers(4, 10)))
        if base["ts"] + gap < AS_OF:
            self.add_txn(card, m, base["amount"], base["ts"] + gap, base["channel"], base["country"],
                         device=base["device_id"], ip=base["ip_country"])

    def fraud_episode(self, p: dict) -> None:
        r, card, home = self.r, p["card"], p["home"]
        start = START + timedelta(days=float(r.uniform(10, DAYS - 1)))
        if start >= AS_OF:
            return
        pattern = str(r.choice(["card_testing", "account_takeover", "stolen_card_pos", "cnp_stealth"],
                               p=[0.25, 0.25, 0.25, 0.25]))
        foreign = str(r.choice([c for c in ALL_COUNTRIES if c != home]))
        fraud_dev = f"DEV-X{int(r.integers(10000, 99999))}"
        online = [m for cat in ("online_retail", "electronics") for c in ALL_COUNTRIES for m in self.by_country[c][cat]]

        if pattern == "card_testing":
            ts = start.replace(hour=int(r.integers(0, 24)))
            for _ in range(int(r.integers(3, 8))):
                ts += timedelta(minutes=float(r.uniform(1, 8)))
                m = online[int(r.integers(0, len(online)))]
                self.add_txn(card, m, float(r.uniform(0.5, 4.0)), ts, "online", m["country"],
                             device=fraud_dev, ip=foreign, fraud=True, pattern=pattern)
            if r.random() < 0.5:
                m = self.high_risk[int(r.integers(0, len(self.high_risk)))]
                self.add_txn(card, m, float(r.uniform(200, 1500)), ts + timedelta(minutes=float(r.uniform(10, 120))),
                             "online", m["country"], device=fraud_dev, ip=foreign, fraud=True, pattern=pattern)
        elif pattern == "account_takeover":
            ip = foreign if r.random() < 0.7 else home
            hour = int(r.integers(0, 5)) if r.random() < 0.6 else int(r.integers(9, 22))
            ts = start.replace(hour=hour)
            pool = self.high_risk + [m for m in online if m["category"] == "electronics"]
            for _ in range(int(r.integers(1, 4))):
                m = pool[int(r.integers(0, len(pool)))]
                self.add_txn(card, m, float(r.uniform(300, 2500)), ts, "online", m["country"],
                             device=fraud_dev, ip=ip, fraud=True, pattern=pattern)
                ts += timedelta(minutes=float(r.uniform(5, 300)))
        elif pattern == "stolen_card_pos":
            country = foreign if r.random() < 0.7 else home
            ts = start.replace(hour=int(r.integers(9, 20)))
            cats = ["retail", "electronics"]
            for _ in range(int(r.integers(2, 6))):
                if r.random() < 0.3:
                    m = self.high_risk[int(r.integers(0, len(self.high_risk)))]
                    country_m = m["country"]
                else:
                    cat = str(r.choice(cats))
                    m = self.by_country[country][cat][int(r.integers(0, len(self.by_country[country][cat])))]
                    country_m = country
                self.add_txn(card, m, float(r.uniform(80, 900)), ts, "pos", country_m, fraud=True, pattern=pattern)
                ts += timedelta(minutes=float(r.uniform(15, 180)))
        else:  # cnp_stealth: one quiet online purchase that looks almost normal
            cat = str(r.choice(["online_retail", "electronics"]))
            m = self.by_country[home][cat][int(r.integers(0, len(self.by_country[home][cat])))]
            dev = fraud_dev if r.random() < 0.7 else p["devices"][0]
            ts = start.replace(hour=int(r.integers(9, 21)))
            self.add_txn(card, m, self.amount(cat, p["spend"]) * float(r.uniform(1, 4)), ts, "online", home,
                         device=dev, ip=home, fraud=True, pattern=pattern)

    def run(self) -> Data:
        r = self.r
        self.build_merchants()
        customers, cards, profiles = self.build_customers()
        for p in profiles:
            self.legit_history(p)
        for p in profiles:
            if r.random() < 0.35:
                self.duplicates(p)
        for p in profiles:
            if r.random() < 0.40:
                self.fraud_episode(p)
                if r.random() < 0.15:
                    self.fraud_episode(p)
        tx = pd.DataFrame(self.txns).sort_values("ts").reset_index(drop=True)
        # re-number in time order so ids read naturally
        tx["id"] = [f"TXN-{i + 1:06d}" for i in range(len(tx))]
        return Data(pd.DataFrame(customers), pd.DataFrame(cards), pd.DataFrame(self.merchants), tx)


def generate(seed: int = SEED, n_customers: int = 300, pan_key: str = "dev-only-pan-key") -> Data:
    return Generator(seed, n_customers, pan_key).run()


if __name__ == "__main__":
    d = generate()
    t = d.transactions
    print(f"customers={len(d.customers)} merchants={len(d.merchants)} transactions={len(t)} "
          f"fraud={int(t.is_fraud.sum())} ({100 * t.is_fraud.mean():.2f}%)")
    print(t[t.is_fraud].fraud_pattern.value_counts().to_string())
