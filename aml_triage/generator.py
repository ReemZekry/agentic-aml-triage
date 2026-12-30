"""Synthetic bank with planted typologies and labelled alerts.

Deterministic: same seed, same bank. Everything here is fictional - customers,
accounts, counterparties, the watchlist. It exists so the evaluation harness can
measure the agent against known ground truth without touching real data.
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta

from .policy import DEFAULT_HIGH_RISK_JURISDICTIONS, Policy
from .rules import generate_alerts

START = datetime(2026, 6, 1)
END = datetime(2026, 12, 15)
WINDOW_START = (END - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%S")
WINDOW_END = END.strftime("%Y-%m-%dT%H:%M:%S")

FIRST = ["Nour", "Ahmed", "Mariam", "Youssef", "Salma", "Karim", "Hana", "Omar", "Dina", "Tarek",
         "Laila", "Hassan", "Yara", "Ali", "Farida", "Mostafa", "Rana", "Sherif", "Aya", "Khaled",
         "Nadia", "Rami", "Heba", "Ziad", "Amira", "Bassem", "Ghada", "Ihab", "Jana", "Louay"]
LAST = ["El-Sayed", "Hassan", "Ibrahim", "Fahmy", "Abdel-Rahman", "Kamal", "Salem", "Nassar",
        "Shaheen", "El-Masry", "Rashid", "Zaki", "Darwish", "Halim", "Mansour", "Serag", "Tawfik"]
BIZ = ["Nile Textiles", "Delta Foods", "Cairo Auto Parts", "Pyramid Logistics", "Red Sea Trading",
       "Sahara Imports", "Alexandria Steel", "Oasis Pharmacy", "Nubia Ceramics", "Zamalek Cafe",
       "Maadi Grocers", "Heliopolis Bakery", "Giza Furniture", "Luxor Handicrafts", "Suez Marine",
       "Aswan Dates", "Tahrir Books", "Nasr Chemicals", "Mokattam Printing", "Fayoum Dairy"]
FOREIGN = ["Gulf Bridge Holdings", "Levant Star Trading", "Anatolia Textile GmbH", "Andalus General Trading",
           "Marina Bay Commodities", "Silk Route Logistics", "Orion Metals Ltd"]

SECTORS_CASH_HEAVY = ("retail shop owner", "restaurant owner", "wholesale grocer", "fuel station owner")


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S")


def _rand_day(rng, a: datetime, b: datetime) -> datetime:
    return a + timedelta(days=rng.randint(0, max(0, (b - a).days)), hours=rng.randint(8, 21))


class Bank:
    def __init__(self, conn, seed: int = 7):
        self.conn = conn
        self.rng = random.Random(seed)
        self.txn_seq = 0
        self.customer_seq = 0
        self.account_seq = 0
        self.scenarios: dict[str, str] = {}   # account_id -> typology or "benign_explained"

    # ---------------------------------------------------------------- helpers
    def _person(self) -> str:
        return f"{self.rng.choice(FIRST)} {self.rng.choice(LAST)}"

    def _customer(self, ctype, country, occupation, volume, txn_count, risk="low",
                  pep=0, source="salary") -> tuple[str, str]:
        self.customer_seq += 1
        cid = f"C{self.customer_seq:04d}"
        name = self._person() if ctype == "individual" else self.rng.choice(BIZ)
        onboard = START - timedelta(days=self.rng.randint(120, 2500))
        self.conn.execute(
            "INSERT INTO customers VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (cid, name, ctype, country, occupation, onboard.strftime("%Y-%m-%d"), risk,
             round(volume, 2), txn_count, pep, source),
        )
        self.account_seq += 1
        aid = f"AC{self.account_seq:05d}"
        opened = onboard + timedelta(days=self.rng.randint(0, 20))
        self.conn.execute(
            "INSERT INTO accounts VALUES (?,?,?,?,?)",
            (aid, cid, "business" if ctype == "business" else "current",
             opened.strftime("%Y-%m-%d"), "active"),
        )
        return cid, aid

    def _txn(self, aid, ts, direction, amount, channel, cp_name=None, cp_acct=None,
             cp_country="EG", memo=""):
        self.txn_seq += 1
        self.conn.execute(
            "INSERT INTO transactions VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (f"TXN{self.txn_seq:07d}", aid, _iso(ts), direction, round(float(amount), 2), "USD",
             channel, cp_name, cp_acct, cp_country, memo),
        )

    def _prior(self, cid, when, disposition, summary):
        self.conn.execute(
            "INSERT INTO prior_cases VALUES (?,?,?,?,?)",
            (f"CASE-{cid}-{self.rng.randint(100, 999)}", cid, when.strftime("%Y-%m-%d"),
             disposition, summary),
        )

    # ------------------------------------------------------------- archetypes
    def salaried(self, quiet_after: datetime | None = None) -> str:
        volume = self.rng.uniform(2800, 6500)
        cid, aid = self._customer("individual", "EG", "salaried employee", volume,
                                  self.rng.randint(10, 16), source="salary")
        employer = self.rng.choice(BIZ)
        for m in range(6):
            month = START + timedelta(days=30 * m)
            payday = month.replace(day=min(25, 28)) + timedelta(hours=9)
            if quiet_after and payday > quiet_after:
                continue
            self._txn(aid, payday, "in", volume, "ach", employer, "AC90001", "EG", "salary")
            self._txn(aid, payday + timedelta(days=1), "out", volume * 0.28, "ach",
                      "Cairo Property Rentals", "AC90002", "EG", "monthly rent")
            self._txn(aid, payday + timedelta(days=2), "out", volume * 0.18, "card",
                      "Carrefour Maadi", "AC90003", "EG", "groceries")
            self._txn(aid, payday + timedelta(days=6), "out", volume * 0.12, "cash_withdrawal",
                      None, None, "EG", "ATM")
            if self.rng.random() < 0.5:
                self._txn(aid, _rand_day(self.rng, payday, payday + timedelta(days=20)),
                          "out", self.rng.uniform(80, 400), "mobile_wallet",
                          "Vodafone Cash", "AC90004", "EG", "top-up")
        return aid

    def cash_business(self, near_threshold: bool = False) -> str:
        volume = self.rng.uniform(45_000, 95_000)
        cid, aid = self._customer("business", "EG", self.rng.choice(SECTORS_CASH_HEAVY),
                                  volume, self.rng.randint(40, 70), risk="medium",
                                  source="business takings")
        name = self.conn.execute("SELECT name FROM customers WHERE customer_id=?", (cid,)).fetchone()[0]
        for d in range(0, 195, 2):
            day = START + timedelta(days=d)
            takings = volume / 30 * self.rng.uniform(1.4, 2.4)
            if near_threshold and self.rng.random() < 0.12:
                takings = self.rng.uniform(8_600, 9_750)
            self._txn(aid, day.replace(hour=self.rng.randint(17, 20)), "in", takings,
                      "cash_deposit", f"{name} - branch", None, "EG", "daily takings")
            if d % 6 == 0:
                self._txn(aid, day.replace(hour=11), "out", volume / 30 * self.rng.uniform(5, 9),
                          "ach", self.rng.choice(["Delta Foods", "Sahara Imports", "Pyramid Logistics"]),
                          "AC90010", "EG", f"supplier invoice {self.rng.randint(1000, 9999)}")
        return aid

    def freelancer(self) -> str:
        volume = self.rng.uniform(3000, 9000)
        cid, aid = self._customer("individual", "EG", "software freelancer", volume,
                                  self.rng.randint(8, 14), source="client payments")
        for m in range(6):
            for _ in range(self.rng.randint(1, 3)):
                ts = _rand_day(self.rng, START + timedelta(days=30 * m),
                               START + timedelta(days=30 * m + 28))
                self._txn(aid, ts, "in", self.rng.uniform(600, 3200), "wire",
                          self.rng.choice(FOREIGN), "AC90020",
                          self.rng.choice(["AE", "DE", "GB", "US"]), "invoice")
            self._txn(aid, START + timedelta(days=30 * m + 5), "out", volume * 0.4, "ach",
                      "Cairo Property Rentals", "AC90002", "EG", "monthly rent")
        return aid

    def importer(self, risky_corridor: bool = False, po_memos: bool = False) -> str:
        volume = self.rng.uniform(120_000, 320_000)
        cid, aid = self._customer("business", "EG", "import/export", volume,
                                  self.rng.randint(15, 30), risk="medium", source="trade")
        country = self.rng.choice(DEFAULT_HIGH_RISK_JURISDICTIONS) if risky_corridor else "AE"
        for m in range(6):
            for _ in range(self.rng.randint(2, 4)):
                ts = _rand_day(self.rng, START + timedelta(days=30 * m),
                               START + timedelta(days=30 * m + 27))
                amount = self.rng.uniform(15_000, 60_000)
                memo = (f"PO-{self.rng.randint(10000, 99999)}" if po_memos
                        else f"invoice {self.rng.randint(10000, 99999)} bill of lading")
                self._txn(aid, ts, "out", amount, "wire", self.rng.choice(FOREIGN),
                          "AC90030", country, memo)
                self._txn(aid, ts + timedelta(days=2), "in", amount * self.rng.uniform(1.05, 1.2),
                          "wire", self.rng.choice(BIZ), "AC90031", "EG", "customer settlement")
        return aid

    def remittance_agent(self) -> str:
        volume = self.rng.uniform(80_000, 160_000)
        cid, aid = self._customer("business", "EG", "remittance agent", volume,
                                  self.rng.randint(60, 120), risk="medium", source="agent float")
        for d in range(0, 195, 3):
            day = START + timedelta(days=d)
            for _ in range(self.rng.randint(2, 4)):
                self._txn(aid, day.replace(hour=self.rng.randint(9, 18)), "in",
                          self.rng.uniform(800, 4000), "mobile_wallet",
                          f"remitter {self.rng.randint(100, 999)}", "AC90040", "EG", "remittance")
            self._txn(aid, day.replace(hour=19), "out", self.rng.uniform(4000, 9000), "wire",
                      "Gulf Bridge Holdings", "AC90041", "AE", "settlement")
        return aid

    def salaried_bonus(self) -> str:
        """Salaried customer with a year-end bonus: high velocity, fully documented."""
        aid = self.salaried()
        cid = self.conn.execute("SELECT customer_id FROM accounts WHERE account_id=?", (aid,)).fetchone()[0]
        self.conn.execute("UPDATE customers SET occupation=? WHERE customer_id=?", ("salaried employee", cid))
        self._txn(aid, END - timedelta(days=self.rng.randint(5, 25)), "in",
                  self.rng.uniform(18_000, 34_000), "ach", "employer bonus", "AC90001", "EG",
                  "annual performance bonus, payroll ref")
        return aid

    def student(self) -> str:
        cid, aid = self._customer("individual", "EG", "student", self.rng.uniform(600, 1500),
                                  self.rng.randint(6, 10), source="family support")
        for m in range(6):
            self._txn(aid, START + timedelta(days=30 * m + 3), "in", self.rng.uniform(500, 1200),
                      "ach", "family transfer", "AC90050", "EG", "allowance")
            self._txn(aid, START + timedelta(days=30 * m + 6), "out", self.rng.uniform(200, 600),
                      "card", "Campus bookstore", "AC90051", "EG", "books")
        return aid

    # -------------------------------------------------------------- typologies
    def plant_structuring(self) -> str:
        aid = self.salaried()
        for i in range(self.rng.randint(4, 6)):
            ts = END - timedelta(days=self.rng.randint(2, 26), hours=self.rng.randint(0, 8))
            self._txn(aid, ts, "in", self.rng.uniform(8_400, 9_700), "cash_deposit",
                      f"branch {self.rng.choice(['Maadi', 'Nasr City', 'Dokki', 'Heliopolis'])}",
                      None, "EG", "cash deposit")
            self._txn(aid, ts + timedelta(hours=self.rng.randint(2, 30)), "out",
                      self.rng.uniform(7_000, 9_000), "wire", self.rng.choice(FOREIGN),
                      "AC90060", self.rng.choice(DEFAULT_HIGH_RISK_JURISDICTIONS), "transfer")
        self.scenarios[aid] = "structuring"
        return aid

    def plant_mule(self) -> str:
        cid, aid = self._customer("individual", "EG", "student", self.rng.uniform(800, 2000), 8,
                                  source="family support")
        self.conn.execute("UPDATE accounts SET opened_date=? WHERE account_id=?",
                          ((END - timedelta(days=self.rng.randint(35, 75))).strftime("%Y-%m-%d"), aid))
        total = 0.0
        for _ in range(self.rng.randint(9, 14)):
            amt = self.rng.uniform(1500, 9000)
            total += amt
            self._txn(aid, END - timedelta(days=self.rng.randint(3, 27), hours=self.rng.randint(0, 20)),
                      "in", amt, "mobile_wallet", f"individual {self.rng.randint(1000, 9999)}",
                      f"AC{self.rng.randint(70000, 79999)}", "EG", "transfer")
        for _ in range(self.rng.randint(2, 3)):
            self._txn(aid, END - timedelta(days=self.rng.randint(1, 20), hours=self.rng.randint(0, 20)),
                      "out", total / 3, "wire",
                      self.rng.choice(["Al-Rashid Trading FZE", "Silk Route Logistics", "Caspian Minerals FZE"]),
                      "AC90070", self.rng.choice(DEFAULT_HIGH_RISK_JURISDICTIONS), "consulting fee")
        self.scenarios[aid] = "mule_pass_through"
        return aid

    def plant_mule_consolidation(self) -> str:
        """Fan-in from many individuals, consolidated out to one company, clean paperwork.

        This is the case the reference policy misses: nothing in the transaction
        features is corroborating, because the mule keeps plausible invoice memos
        and uses a normal corridor. Only the network shape gives it away.
        """
        cid, aid = self._customer("business", "EG", "consulting", self.rng.uniform(22_000, 30_000),
                                  self.rng.randint(15, 25), source="consulting fees")
        total = 0.0
        inflow_ts = []
        for _ in range(self.rng.randint(10, 14)):
            amt = self.rng.uniform(1_500, 6_000)
            total += amt
            ts = END - timedelta(days=self.rng.randint(3, 28), hours=self.rng.randint(0, 20))
            inflow_ts.append(ts)
            self._txn(aid, ts, "in", amt, "mobile_wallet", f"individual {self.rng.randint(1000, 9999)}",
                      f"AC{self.rng.randint(70000, 79999)}", "EG", "transfer")
        for base in sorted(inflow_ts)[:3]:
            self._txn(aid, base + timedelta(hours=self.rng.randint(4, 36)),
                      "out", total * 0.31, "wire", "Levant Star Trading", "AC90070", "AE",
                      f"invoice {self.rng.randint(10000, 99999)}")
        self.scenarios[aid] = "mule_pass_through"
        return aid

    def plant_high_risk_geo(self) -> str:
        cid, aid = self._customer("business", "EG", "local retail shop", self.rng.uniform(30_000, 60_000),
                                  self.rng.randint(20, 40), source="shop takings")
        for _ in range(self.rng.randint(4, 6)):
            self._txn(aid, END - timedelta(days=self.rng.randint(2, 28)), "out",
                      self.rng.choice([18_000, 22_000, 27_500, 35_000]), "wire",
                      self.rng.choice(FOREIGN), "AC90080",
                      self.rng.choice(DEFAULT_HIGH_RISK_JURISDICTIONS), "payment")
        self.scenarios[aid] = "high_risk_jurisdiction"
        return aid

    def plant_dormant_burst(self) -> str:
        aid = self.salaried(quiet_after=END - timedelta(days=125))
        for _ in range(self.rng.randint(6, 9)):
            self._txn(aid, END - timedelta(days=self.rng.randint(1, 12), hours=self.rng.randint(0, 22)),
                      "in", self.rng.uniform(4_000, 11_000), "wire",
                      self.rng.choice(FOREIGN), "AC90090", "AE", "transfer")
        self.scenarios[aid] = "dormant_burst"
        return aid

    def plant_round_tripping(self) -> str:
        cid, aid = self._customer("business", "EG", "consulting", self.rng.uniform(40_000, 90_000),
                                  self.rng.randint(10, 20), source="fees")
        for _ in range(self.rng.randint(5, 7)):
            self._txn(aid, END - timedelta(days=self.rng.randint(1, 29)), "out",
                      self.rng.choice([15_000, 25_000, 40_000, 50_000]), "wire",
                      self.rng.choice(FOREIGN), "AC90100", "AE", "")
        self.scenarios[aid] = "round_tripping"
        return aid

    # --------------------------------------------------------------- watchlist
    def _watchlist(self):
        people = ["Viktor Baranov", "Farid Al-Najjar", "Mehmet Yilmaz", "Dmitri Sokolov",
                  "Hassan Qureshi", "Zhang Wei", "Ivan Petrov", "Rami Hamdan"]
        entries = []
        for p in people:
            entries.append((p, "sanctions", self.rng.choice(DEFAULT_HIGH_RISK_JURISDICTIONS), "", None))
        for _ in range(12):
            entries.append((self._person(), "pep", "EG", "", self.rng.randint(1955, 1985)))
        for b in FOREIGN:
            entries.append((b, "adverse_media", "AE", "", None))
        # Names that sit close to a sanctioned entry but are different parties: the
        # screening tool has to keep them apart.
        entries.append(("Al-Rashid Trading FZE", "sanctions", "AE", "AL RASHID TRADING F Z E", None))
        entries.append(("Caspian Minerals FZE", "sanctions", "IR", "", None))
        for i, (name, kind, country, aliases, dob) in enumerate(entries, start=1):
            self.conn.execute("INSERT INTO watchlist VALUES (?,?,?,?,?,?)",
                              (f"WL{i:03d}", name, kind, country, aliases, dob))

    # ------------------------------------------------------------------- build
    def build(self, policy: Policy) -> dict:
        # The population is built in a shuffled order so account and alert ids do not
        # group the suspicious cases together. A bank's book is not ordered by guilt.
        plan: list[tuple[str, dict]] = []
        plan += [("salaried", {})] * 34
        plan += [("cash_business", {})] * 16
        plan += [("cash_business", {"near_threshold": True})] * 24
        plan += [("salaried_bonus", {})] * 20
        plan += [("freelancer", {})] * 12
        plan += [("importer", {})] * 8
        plan += [("importer", {"risky_corridor": True})] * 9
        plan += [("importer", {"risky_corridor": True, "po_memos": True})] * 3
        plan += [("remittance_agent", {})] * 19
        plan += [("student", {})] * 8
        plan += [("plant_structuring", {})] * 6
        plan += [("plant_mule", {})] * 6
        plan += [("plant_mule_consolidation", {})] * 3
        plan += [("plant_high_risk_geo", {})] * 4
        plan += [("plant_dormant_burst", {})] * 4
        plan += [("plant_round_tripping", {})] * 4
        self.rng.shuffle(plan)
        for name, kwargs in plan:
            getattr(self, name)(**kwargs)

        self._watchlist()

        # Prior history: a few customers have been looked at before.
        suspicious = [a for a in self.scenarios]
        for aid in self.rng.sample(suspicious, k=6):
            cid = self.conn.execute("SELECT customer_id FROM accounts WHERE account_id=?", (aid,)).fetchone()[0]
            self._prior(cid, END - timedelta(days=self.rng.randint(90, 300)), "closed_no_action",
                        "Prior alert on the same activity; closed without action at the time.")
        for aid in self.rng.sample(suspicious, k=3):
            cid = self.conn.execute("SELECT customer_id FROM accounts WHERE account_id=?", (aid,)).fetchone()[0]
            self._prior(cid, END - timedelta(days=self.rng.randint(200, 400)), "sar_filed",
                        "SAR filed on earlier activity on this relationship.")
        self.conn.commit()

        n_alerts = generate_alerts(self.conn, policy, WINDOW_START, WINDOW_END)
        self._label_alerts()
        return {
            "customers": self.conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0],
            "accounts": self.conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0],
            "transactions": self.conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0],
            "alerts": n_alerts,
            "suspicious_accounts": len(self.scenarios),
        }

    def _label_alerts(self):
        """Attach ground truth to each alert from the planted scenario of its account."""
        rows = self.conn.execute(
            """SELECT a.alert_id, a.account_id, a.rule_id FROM alerts a"""
        ).fetchall()
        for r in rows:
            typology = self.scenarios.get(r["account_id"])
            if typology:
                self.conn.execute(
                    "INSERT OR REPLACE INTO labels VALUES (?,?,?,?)",
                    (r["alert_id"], 1, typology, f"Account planted as {typology}; alert rule {r['rule_id']}."),
                )
            else:
                self.conn.execute(
                    "INSERT OR REPLACE INTO labels VALUES (?,?,?,?)",
                    (r["alert_id"], 0, "benign_explained",
                     f"Activity consistent with the customer profile; rule {r['rule_id']} fired on volume, not on behaviour."),
                )
        self.conn.commit()


def build_database(conn, policy: Policy | None = None, seed: int = 7) -> dict:
    policy = policy or Policy()
    bank = Bank(conn, seed=seed)
    return bank.build(policy)
