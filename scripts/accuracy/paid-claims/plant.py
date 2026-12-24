#!/usr/bin/env python3
"""Plants known payment errors in CMS's synthetic claims, and writes the answer key.

  plant.py inspect --cms DIR
      What the CMS file holds in the test's window: people, claims, codes.

  plant.py plant --cms DIR --out DIR --rehearsal --seed 7 [--claims 1000] [--per-type 10]
                 [--pairs FILE...] [--units FILE] [--follow-up-days FILE]
      A rehearsal. Without the three licensed CMS files it leaves out the
      error types that need them and says so.

  plant.py plant --cms DIR --out DIR --official --decisions decisions.json
                 --pairs FILE... --units FILE --follow-up-days FILE
      The scored test: 40,000 claims, 300 of each of the 16 error types, the
      published seed. Stops unless the owner's three decisions are filled in.

It writes OUT/cho (everything CHO may see) and OUT/key (the answers, which
never go to the CHO server), and OUT/fingerprints.json to publish before the
run. It runs nothing in CHO and sends nothing anywhere.

What comes from CMS: which synthetic people have which claims, on which days,
with which codes, units, charges, diagnoses and places of service. What does
not: names, member and provider numbers, and every payment. Rates are made up,
so no dollar figure here says anything about a real plan. Every claim and
every error is synthetic.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import random
import statistics
import subprocess
import sys
from collections import Counter, defaultdict
from dataclasses import replace
from pathlib import Path

import cms
import layout as lay
from cms import Claim, Line, cents, money

OFFICIAL_SEED = 20261224
OFFICIAL_CLAIMS, OFFICIAL_PER_TYPE = 40_000, 300

# Service days move forward exactly four years, so CMS's October 2021 to
# September 2022 becomes October 2025 to September 2026: one diagnosis-code
# year, all of it in the past. CHO's code sets start in October 2025.
YEARS_FORWARD = 4
WINDOW = (dt.date(2025, 10, 1), dt.date(2026, 9, 30))
AS_OF = dt.date(2026, 12, 31)     # no date in the files is later than this
COVERAGE_START = dt.date(2025, 1, 1)

# Procedures with 10 or 90 follow-up days, used only if the CMS file agrees.
SURGERIES = ["10060", "10120", "11750", "17000", "17110", "27447", "28190", "29881", "47562", "64721", "66984"]
EXTRA_AUTH_CODE = "70553"         # used when no code in the sample suits the authorization errors
FOLLOW_UP_VISIT, NEW_VISIT, EARLIER_VISIT = "99213", "99203", "99213"

FIRST = ["Alex", "Blake", "Casey", "Drew", "Ellis", "Finley", "Gray", "Harper", "Indigo", "Jordan", "Kendall", "Logan"]
LAST = ["Testcase", "Sampleton", "Mockford", "Fictus", "Synthwood", "Placeholder", "Examplar"]


def years_forward(day: dt.date) -> dt.date:
    return day.replace(year=day.year + YEARS_FORWARD)


def _shift_back(day: dt.date) -> dt.date:
    return day.replace(year=day.year - YEARS_FORWARD)


class Planter:
    """Holds the sample while errors go in. Every random choice comes from one seeded generator."""

    def __init__(self, claims: list[Claim], tables: cms.Tables, seed: int, per_type: int, ended: list[dict]):
        self.rng = random.Random(f"paid-claims-accuracy-{seed}")
        self.tables, self.per_type, self.ended = tables, per_type, ended
        self.claims = {c.ref: c for c in sorted(claims, key=lambda c: c.ref)}
        self.group = {ref: lay.CLEAN for ref in self.claims}
        self.error: dict[str, str] = {}
        self.related: dict[str, str] = {}
        self.is_related: set[str] = set()
        self.detail: dict[str, str] = {}
        self.correct: dict[str, int] = {}
        self.coverage_end: dict[str, dt.date] = {}
        self.authorizations: list[Claim] = []
        self.rates, self.old_rates = self._rates()
        self.auth_code = ""
        self._added = 0
        self.busy: dict[str, list[tuple[dt.date, dt.date, str]]] = defaultdict(list)
        for c in self.claims.values():
            self.busy[c.person].append((c.start, c.end, c.ref))

    # ── prices ──────────────────────────────────────────────────────────────

    def _rates(self) -> tuple[dict[str, int], dict[str, int]]:
        """One made-up rate per code, and last year's. Nothing here is a real price."""
        charges = defaultdict(list)
        for c in self.claims.values():
            for l in c.lines:
                if l.charge > 0:
                    charges[l.code].append(l.charge // l.units)
        codes = {l.code for c in self.claims.values() for l in c.lines} | {FOLLOW_UP_VISIT, NEW_VISIT, EXTRA_AUTH_CODE}
        codes |= {e["code"] for e in self.ended if e["kind"] == "supply"}
        codes |= {s for s in SURGERIES if s in self.tables.global_days}
        rates, old = {}, {}
        for code in sorted(codes):
            typical = statistics.median(charges[code]) if charges[code] else self.rng.randint(4_000, 30_000)
            rates[code] = min(90_000, max(500, int(typical * 0.6)))
            self._add_old_rate(code, rates, old)
        # A new-patient visit pays more than any visit it could replace, as it does in real schedules.
        rates[NEW_VISIT] = int(max(rates[code] for code in rates if code in lay.ESTABLISHED) * 1.35)
        self._add_old_rate(NEW_VISIT, rates, old)
        return rates, old

    def _add_old_rate(self, code: str, rates: dict[str, int], old: dict[str, int]) -> None:
        change = max(25, int(rates[code] * self.rng.uniform(0.02, 0.07)))
        old[code] = rates[code] + (change if self.rng.random() < 0.3 else -change)

    def rate(self, code: str) -> int:
        if code not in self.rates:
            self.rates[code] = self.rng.randint(1_500, 12_000)
            self._add_old_rate(code, self.rates, self.old_rates)
        return self.rates[code]

    def priced(self, claim: Claim) -> Claim:
        """The claim with every line paid at the schedule rate."""
        return claim.with_lines(replace(l, paid=self.rate(l.code) * l.units) for l in claim.lines)

    def correct_payment(self, claim: Claim) -> int:
        return sum(self.rate(l.code) * l.units for l in claim.lines)

    # ── before anything is planted ──────────────────────────────────────────

    def price_and_date(self) -> dict[str, int]:
        """Pays every claim correctly and gives it a received and a paid day. Returns what had to be filled in."""
        filled = {"charges": 0, "diagnoses": 0}
        for ref, c in list(self.claims.items()):
            lines = []
            for l in c.lines:
                if l.charge <= 0:
                    filled["charges"] += 1
                    l = replace(l, charge=int(self.rate(l.code) * l.units * 1.6))
                lines.append(l)
            if not c.diagnoses:
                filled["diagnoses"] += 1
                c = replace(c, diagnoses=("Z0000",))
            received = c.end + dt.timedelta(days=self.rng.randint(3, 20))
            self.claims[ref] = self.priced(replace(c, lines=tuple(lines), received=received,
                                                   paid_on=received + dt.timedelta(days=self.rng.randint(7, 21))))
        return filled

    def set_aside_oddities(self) -> Counter:
        """Repeats and odd codes CMS's file already has. Found by the ordinary definitions, never from CHO's output."""
        found = existing_oddities(list(self.claims.values()), self.tables, {e["code"] for e in self.ended})
        for ref, why in found.items():
            self.group[ref] = lay.ALREADY_THERE
            self.detail[ref] = why
            self.correct[ref] = self.claims[ref].paid
        return Counter(found.values())

    def choose_authorization_code(self) -> int:
        """The code the plan requires an authorization for. Returns how many claims had to be added for it."""
        count = Counter(code for ref, c in self.claims.items() if self.free(ref) for code in {l.code for l in c.lines})
        need = 3 * self.per_type
        fits = sorted((n, code) for code, n in count.items()
                      if code not in lay.VISITS and need <= n <= max(need, len(self.claims) // 6))
        if fits:
            self.auth_code = fits[0][1]
            return 0
        self.auth_code = EXTRA_AUTH_CODE
        added = 0
        for ref in self.sample([r for r in self.claims if self.free(r)], len(self.claims)):
            if added == 4 * self.per_type:
                break
            c = self.claims[ref]
            day = self.free_day(c.person, *WINDOW)
            if day and self.harmless(c.person, extra := self.draft(c, day, EXTRA_AUTH_CODE)):
                self.add(extra, "Added so the plan has claims for the code that needs an authorization")
                self.group[extra.ref] = lay.CLEAN
                added += 1
        return added

    # ── choosing claims ─────────────────────────────────────────────────────

    def free(self, ref: str) -> bool:
        """Untouched, and the person has no other claim on those days."""
        c = self.claims[ref]
        return self.group[ref] == lay.CLEAN and ref not in self.is_related and self.alone(c)

    def alone(self, c: Claim) -> bool:
        return all(ref == c.ref or end < c.start or c.end < start for start, end, ref in self.busy[c.person])

    def sample(self, refs: list[str], count: int) -> list[str]:
        return self.rng.sample(sorted(refs), min(count, len(refs)))

    def pool(self, fits=lambda c: True, with_auth_code: bool = False) -> list[str]:
        """Free claims in random order. Claims for the authorization code are kept for the authorization errors."""
        refs = [ref for ref, c in self.claims.items()
                if any(l.code == self.auth_code for l in c.lines) == with_auth_code and self.free(ref) and fits(c)]
        self.rng.shuffle(refs)
        return refs

    def free_day(self, person: str, first: dt.date, last: dt.date) -> dt.date | None:
        """A day on which the person has no claim and is covered."""
        last = min(last, self.coverage_end.get(person, last))
        span = (last - first).days
        for _ in range(40):
            if span < 0:
                return None
            day = first + dt.timedelta(days=self.rng.randint(0, span))
            if all(end < day or day < start for start, end, _ in self.busy[person]):
                return day
        return None

    # ── changing the sample ─────────────────────────────────────────────────

    def draft(self, like: Claim, day: dt.date, code: str) -> Claim:
        """A correct one-line claim for the same person and providers, not yet in the sample."""
        self._added += 1
        received = day + dt.timedelta(days=self.rng.randint(3, 20))
        return self.priced(replace(like, ref=f"added-{self._added:06d}", start=day, end=day, pos="11",
                                   lines=(Line(code, 1, int(self.rate(code) * 1.6)),), received=received,
                                   paid_on=received + dt.timedelta(days=self.rng.randint(7, 21)), denial=""))

    def add(self, claim: Claim, why: str) -> None:
        self.claims[claim.ref], self.group[claim.ref], self.detail[claim.ref] = claim, lay.SETUP, why
        self.busy[claim.person].append((claim.start, claim.end, claim.ref))

    def plant(self, key: str, ref: str, claim: Claim, correct: int, detail: str, related: str = "") -> None:
        self.claims[ref], self.group[ref], self.error[ref] = claim, lay.PLANTED, key
        self.correct[ref], self.detail[ref] = correct, detail
        if related:
            self.related[ref] = related
            self.is_related.add(related)

    def harmless(self, person: str, *new: Claim, wrong: frozenset[str] = frozenset()) -> bool:
        """True when these new claims make no other claim of the person an error, apart from the ones named."""
        mine = [self.claims[ref] for _, _, ref in self.busy[person] if ref in self.claims]
        ended = {e["code"] for e in self.ended}
        before = existing_oddities(mine, self.tables, ended)
        after = existing_oddities([*mine, *new], self.tables, ended)
        return set(after) - set(before) <= wrong

    def copy_of(self, original: Claim, lines) -> tuple[str, Claim]:
        """A later claim for the same day, received 5 to 45 days after the original."""
        self._added += 1
        ref = f"added-{self._added:06d}"
        received = original.received + dt.timedelta(days=self.rng.randint(5, 45))
        copy = replace(original, ref=ref, lines=tuple(lines), received=received,
                       paid_on=received + dt.timedelta(days=self.rng.randint(7, 21)))
        self.busy[copy.person].append((copy.start, copy.end, ref))
        return ref, copy

    def fill(self, key: str, refs: list[str], plant_one) -> None:
        """Plants per_type errors, trying claims in order. plant_one returns False when a claim doesn't suit."""
        done = 0
        for ref in refs:
            if done == self.per_type:
                break
            if self.free(ref) and plant_one(self.claims[ref], done):
                done += 1
        if done < self.per_type:
            raise SystemExit(f"Only {done} of {self.per_type} claims suit \"{lay.BY_KEY[key].name}\". "
                             "Use more claims, or fewer errors per type in a rehearsal.")

    # ── the 16 error types ──────────────────────────────────────────────────

    def plant_all(self, keys: list[str]) -> None:
        # The types with the fewest suitable claims choose first.
        order = ["coverage-ended", "filed-late", "no-authorization", "wrongly-denied", "too-many-units", "bundled-codes",
                 "new-patient-visit", "follow-up-in-surgery-period", "whole-repeat", "changed-repeat", "partial-repeat",
                 "same-line-twice", "invalid-code", "old-rate", "paid-too-little", "wrong-units"]
        for key in order:
            if key in keys:
                getattr(self, "_" + key.replace("-", "_"))(key)

    def _room_for_a_copy(self, c: Claim) -> bool:
        return c.received + dt.timedelta(days=45 + 21) <= AS_OF

    def _coverage_ended(self, key):
        last = {}
        for ref, c in self.claims.items():
            if c.person not in last or c.start > self.claims[last[c.person]].start:
                last[c.person] = ref

        def one(c: Claim, _):
            before = max([end for _, end, ref in self.busy[c.person] if ref != c.ref] or [WINDOW[0]])
            gap = (c.start - before).days
            if gap < 5:
                return False
            ended = c.start - dt.timedelta(days=self.rng.randint(2, min(60, gap - 2)))
            self.coverage_end[c.person] = ended
            self.plant(key, c.ref, c, 0, f"Coverage ended {ended}, service on {c.start}")
            return True

        latest = set(last.values())
        self.fill(key, [r for r in self.pool() if r in latest], one)

    def _filed_late(self, key):
        def one(c: Claim, _):
            room = (AS_OF - c.end).days - 21
            if room < lay.FILING_LIMIT_DAYS + 1:
                return False
            received = c.end + dt.timedelta(days=self.rng.randint(lay.FILING_LIMIT_DAYS + 1, min(500, room)))
            late = replace(c, received=received, paid_on=received + dt.timedelta(days=self.rng.randint(7, 21)))
            self.plant(key, c.ref, late, 0, f"Received {(received - c.end).days} days after the service")
            return True

        self.fill(key, self.pool(), one)

    def _authorization_claims(self) -> list[str]:
        return sorted(self.pool(with_auth_code=True), key=lambda r: len(self.claims[r].lines))

    def _no_authorization(self, key):
        def one(c: Claim, _):
            nearby = [self.claims[ref] for start, _, ref in self.busy[c.person] if ref != c.ref and abs((start - c.start).days) <= 14]
            if any(l.code == self.auth_code for o in nearby for l in o.lines):
                return False        # that claim's own authorization would cover this one
            other = sum(l.paid for l in c.lines if l.code != self.auth_code)
            self.plant(key, c.ref, c, other, f"{self.auth_code} needs an authorization and none is in the file")
            return True

        self.fill(key, self._authorization_claims(), one)

    def _wrongly_denied(self, key):
        def one(c: Claim, _):
            denied = replace(c.with_lines(replace(l, paid=0) for l in c.lines), denial="197")
            self.plant(key, c.ref, denied, c.paid, "Denied for no authorization, with an approved one in the file")
            return True

        self.fill(key, self._authorization_claims(), one)

    def _too_many_units(self, key):
        def one(c: Claim, _):
            for i, l in enumerate(c.lines):
                most = self.tables.units.get(l.code, 0)
                if 1 <= most <= 20 and sum(o.units for o in c.lines if o.code == l.code) == l.units:
                    units = most + self.rng.randint(1, 3)
                    lines = list(c.lines)
                    lines[i] = replace(l, units=units, charge=l.charge // l.units * units, paid=self.rate(l.code) * units)
                    self.plant(key, c.ref, c.with_lines(lines), c.paid, f"{units} units of {l.code}, daily limit {most}")
                    return True
            return False

        self.fill(key, self.pool(), one)

    def _bundled_codes(self, key):
        def one(c: Claim, _):
            codes = {l.code for l in c.lines}
            choices = sorted({(first, second) for first in codes for second, start, end in self.tables.pairs.get(first, ())
                              if start <= c.start and (end is None or c.start < end) and second not in codes
                              and second != self.auth_code and second not in lay.VISITS
                              and self.tables.units.get(second, 1) > 0})
            if not choices:
                return False
            first, second = self.rng.choice(choices)
            extra = Line(second, 1, int(self.rate(second) * 1.6), self.rate(second))
            self.plant(key, c.ref, c.with_lines([*c.lines, extra]), c.paid, f"{second} paid beside {first}")
            return True

        self.fill(key, self.pool(), one)

    def _new_patient_visit(self, key):
        """A visit becomes a new-patient visit although the same provider saw the person before."""
        visits = self.pool(lambda c: sum(l.code in lay.ESTABLISHED for l in c.lines) == 1)
        others = [r for r in self.pool() if r not in set(visits)]

        def one(c: Claim, _):
            on_file = any(l.code in lay.ESTABLISHED for l in c.lines)
            if not on_file:
                # No visit to change on this claim: use a new one for the same person and provider.
                day = self.free_day(c.person, WINDOW[0] + dt.timedelta(days=30), WINDOW[1])
                if not day:
                    return False
                c = self.draft(c, day, EARLIER_VISIT)
            before = [o for _, _, ref in self.busy[c.person] if ref != c.ref
                      for o in [self.claims[ref]] if o.end < c.start and _same_providers(o, c)
                      and any(l.code in lay.VISITS for l in o.lines) and self.group[ref] in (lay.CLEAN, lay.SETUP)]
            earlier = max(before, key=lambda o: o.start) if before else None
            if earlier is None:
                day = self.free_day(c.person, WINDOW[0], c.start - dt.timedelta(days=1))
                if not day:
                    return False
                earlier = self.draft(c, day, EARLIER_VISIT)
            new = [x for x in (earlier, c) if x.ref not in self.claims]
            if not self.harmless(c.person, *new):
                return False
            for x in new:
                self.add(x, "Earlier visit to the same provider, needed for a new-patient error")
            i = next(i for i, l in enumerate(c.lines) if l.code in lay.ESTABLISHED)
            lines = list(c.lines)
            lines[i] = replace(lines[i], code=NEW_VISIT, paid=self.rate(NEW_VISIT) * lines[i].units)
            self.plant(key, c.ref, c.with_lines(lines), c.paid,
                       f"{NEW_VISIT} billed, but the same provider saw the person on {earlier.start}", earlier.ref)
            return True

        self.fill(key, visits + others, one)

    def _follow_up_in_surgery_period(self, key):
        surgeries = [s for s in SURGERIES if s in self.tables.global_days]
        if not surgeries:
            raise SystemExit("None of the listed surgeries has follow-up days in the CMS file.")

        def one(c: Claim, _):
            surgery = self.rng.choice(surgeries)
            days = self.tables.global_days[surgery]
            for _ in range(10):
                day = self.free_day(c.person, WINDOW[0], WINDOW[1] - dt.timedelta(days=days))
                visit_day = day and self.free_day(c.person, day + dt.timedelta(days=2), day + dt.timedelta(days=days - 1))
                if not visit_day:
                    continue
                first, visit = self.draft(c, day, surgery), self.draft(c, visit_day, FOLLOW_UP_VISIT)
                if self.harmless(c.person, first, visit, wrong=frozenset([visit.ref])):
                    break
            else:
                return False
            self.add(first, "Surgery, needed for a follow-up visit error")
            self.add(visit, "")
            self.plant(key, visit.ref, visit, 0,
                       f"Visit {(visit_day - day).days} days after {surgery}, which includes {days} days of follow-up", first.ref)
            return True

        self.fill(key, self.pool(), one)

    def _whole_repeat(self, key):
        def one(c: Claim, _):
            if not self._room_for_a_copy(c):
                return False
            ref, copy = self.copy_of(c, c.lines)
            self.plant(key, ref, copy, 0, "Exact copy under a new claim number", c.ref)
            return True

        self.fill(key, self.pool(), one)

    def _changed_repeat(self, key):
        providers = sorted({c.billing for c in self.claims.values()})

        def one(c: Claim, done):
            if not self._room_for_a_copy(c):
                return False
            if done % 2:
                others = [p for p in self.sample(providers, 5) if p != c.billing]
                if not others:
                    return False
                ref, copy = self.copy_of(c, c.lines)
                copy, what = replace(copy, billing=others[0]), "another billing provider"
            else:
                ref, copy = self.copy_of(c, [replace(l, charge=int(l.charge * self.rng.uniform(1.05, 1.15)) + 1) for l in c.lines])
                what = "a new charge"
            self.plant(key, ref, copy, 0, f"Same service billed again with {what}", c.ref)
            return True

        self.fill(key, self.pool(), one)

    def _partial_repeat(self, key):
        common = [code for code, _ in Counter(l.code for c in self.claims.values() for l in c.lines).most_common(25)
                  if code not in lay.VISITS and code != self.auth_code]

        def one(c: Claim, _):
            again = self.rng.choice(c.lines)
            new = [code for code in common if all(code != l.code and not self.tables.bundled(code, l.code, c.start) for l in c.lines)]
            if not new or not self._room_for_a_copy(c):
                return False
            code = self.rng.choice(new)
            ref, copy = self.copy_of(c, [again, Line(code, 1, int(self.rate(code) * 1.6), self.rate(code))])
            self.plant(key, ref, copy, self.rate(code), f"{again.code} billed again beside a new {code}", c.ref)
            return True

        self.fill(key, self.pool(), one)

    def _same_line_twice(self, key):
        def one(c: Claim, _):
            line = self.rng.choice(c.lines)
            self.plant(key, c.ref, c.with_lines([*c.lines, line]), c.paid, f"The {line.code} line is on the claim twice")
            return True

        self.fill(key, self.pool(), one)

    def _invalid_code(self, key):
        diagnoses = sorted(e["code"] for e in self.ended if e["kind"] == "diagnosis")
        supplies = sorted(e["code"] for e in self.ended if e["kind"] == "supply")

        def one(c: Claim, done):
            if done % 2:
                if c.start < lay.SUPPLY_CODES_FROM:
                    return False
                code = self.rng.choice(supplies)
                extra = Line(code, 1, int(self.rate(code) * 1.6), self.rate(code))
                self.plant(key, c.ref, c.with_lines([*c.lines, extra]), c.paid, f"Supply or drug code {code} had ended")
            else:
                code = self.rng.choice(diagnoses)
                self.plant(key, c.ref, replace(c, diagnoses=(code, *c.diagnoses[1:])), 0, f"Diagnosis code {code} had ended")
            return True

        self.fill(key, self.pool(), one)

    def _change_one_line(self, key, change, detail):
        def one(c: Claim, _):
            i = self.rng.randrange(len(c.lines))
            lines = list(c.lines)
            lines[i] = replace(lines[i], paid=change(lines[i]))
            if lines[i].paid == c.lines[i].paid:
                return False
            self.plant(key, c.ref, c.with_lines(lines), c.paid, detail(c.lines[i]))
            return True

        self.fill(key, self.pool(), one)

    def _old_rate(self, key):
        self._change_one_line(key, lambda l: self.old_rates[l.code] * l.units, lambda l: f"{l.code} paid at last year's rate")

    def _paid_too_little(self, key):
        self._change_one_line(key, lambda l: int(l.paid * self.rng.uniform(0.70, 0.90)), lambda l: f"{l.code} paid below the schedule")

    def _wrong_units(self, key):
        self._change_one_line(key, lambda l: self.rate(l.code) * (l.units + 1),
                              lambda l: f"{l.code} billed for {l.units}, paid for {l.units + 1}")

    # ── what goes with the claims ───────────────────────────────────────────

    def finish(self) -> None:
        for ref, c in self.claims.items():
            self.correct.setdefault(ref, c.paid)
            if any(l.code == self.auth_code for l in c.lines) and self.error.get(ref) != "no-authorization":
                self.authorizations.append(c)


def _same_providers(a: Claim, b: Claim) -> bool:
    return a.billing == b.billing and a.rendering == b.rendering


def existing_oddities(claims: list[Claim], tables: cms.Tables, ended: set[str]) -> dict[str, str]:
    """Claims that already look like an error, by the ordinary definitions. First reason found wins."""
    found: dict[str, str] = {}
    by_service = defaultdict(list)
    for c in claims:
        for l in c.lines:
            by_service[c.person, c.start, c.end, l.code].append((c, l))
    for group in by_service.values():
        if len(group) < 2:
            continue
        for c, l in group:
            twins = [o for o, m in group if o.ref != c.ref and o.billing == c.billing and (m.units, m.charge) == (l.units, l.charge)]
            if twins:
                found[c.ref] = "Same service billed again"
            elif any(o.ref != c.ref for o, _ in group):
                found.setdefault(c.ref, "Same code billed again that day with a difference")
            else:
                found.setdefault(c.ref, "Same code on two lines of one claim")
    by_day = defaultdict(list)
    for c in claims:
        by_day[c.person, c.billing, c.start].append(c)
    for same_day in by_day.values():
        lines = [(c, l) for c in same_day for l in c.lines]
        units = Counter()
        for _, l in lines:
            units[l.code] += l.units
        for i, (c, l) in enumerate(lines):
            if units[l.code] > tables.units.get(l.code, units[l.code]):
                found.setdefault(c.ref, "More units than the daily limit")
            for o, m in lines[i + 1:]:
                if l.code != m.code and tables.bundled(l.code, m.code, c.start):
                    found.setdefault(c.ref, "Codes CMS does not pay together")
                    found.setdefault(o.ref, "Codes CMS does not pay together")
    by_provider = defaultdict(list)
    for c in claims:
        by_provider[c.person, c.billing, c.rendering].append(c)
        if ended & ({l.code for l in c.lines} | set(c.diagnoses)):
            found.setdefault(c.ref, "Code no longer valid")
    for history in by_provider.values():
        history.sort(key=lambda c: (c.start, c.ref))
        for i, c in enumerate(history):
            codes = {l.code for l in c.lines}
            earlier = [o for o in history[:i] if o.end < c.start]
            if codes & lay.NEW_PATIENT and any({l.code for l in o.lines} & lay.VISITS for o in earlier):
                found.setdefault(c.ref, "New-patient visit after an earlier visit")
            if codes & lay.VISITS and any((c.start - o.end).days <= tables.global_days.get(l.code, 0) for o in earlier for l in o.lines):
                found.setdefault(c.ref, "Visit inside a surgery's follow-up days")
    return found


# ── the sample ───────────────────────────────────────────────────────────────


def sample_people(counts: dict[str, int], target: int, seed: int) -> set[str]:
    """People in a seeded order until their claims reach the target. Each keeps every claim in the window."""
    order = sorted(counts)
    random.Random(f"paid-claims-people-{seed}").shuffle(order)
    chosen, total = set(), 0
    for person in order:
        if total >= target:
            break
        chosen.add(person)
        total += counts[person]
    if total < target:
        raise SystemExit(f"The CMS file has {total:,} professional claims in the window, fewer than the {target:,} asked for.")
    return chosen


# ── writing ──────────────────────────────────────────────────────────────────


def write_all(p: Planter, people: dict, out: Path, seed: int, official: bool, left_out: list[str],
              oddities: Counter, filled_in: dict, sources: dict) -> dict:
    drop, setup, key = out / "cho" / "drop", out / "cho" / "setup", out / "key"
    for folder in (drop, setup, key):
        folder.mkdir(parents=True)
    rng = random.Random(f"paid-claims-numbers-{seed}")

    # Numbers are given out after planting, in random order, so they say nothing.
    refs = sorted(p.claims)
    rng.shuffle(refs)
    number = {ref: f"ACC{i:07d}" for i, ref in enumerate(refs, start=1)}
    persons = sorted({c.person for c in p.claims.values()})
    rng.shuffle(persons)
    member = {person: f"ACM{i:06d}" for i, person in enumerate(persons, start=1)}
    ids = sorted({n for c in p.claims.values() for n in (c.billing, c.rendering)})
    rng.shuffle(ids)
    npi = {provider: lay.tx_demo.synthetic_npi(100_000 + i) for i, provider in enumerate(ids)}

    rows = []
    for ref in refs:
        rows += claim_rows(p.claims[ref], number[ref], member, npi)
    stamp = AS_OF.strftime("%Y%m%d")
    lay.write_csv(drop / f"{stamp}_members.csv", lay.MEMBER_COLUMNS, [member_row(member[x], i, people.get(x)) for i, x in enumerate(persons)])
    lay.write_csv(drop / f"{stamp}_coverages.csv", lay.COVERAGE_COLUMNS,
                  [coverage_row(member[x], p.coverage_end.get(x)) for x in persons])
    lay.write_csv(drop / f"{stamp}_medical_claims.csv", lay.CLAIM_COLUMNS, rows)
    auths = sorted(p.authorizations, key=lambda c: number[c.ref])
    lay.write_csv(drop / f"{stamp}_um_authorizations.csv", lay.AUTH_COLUMNS,
                  [auth_row(f"ACA{i:06d}", c, p.auth_code, member, npi) for i, c in enumerate(auths, start=1)])

    lay.write_csv(setup / "providers.csv", ["npi", "name"], [{"npi": n, "name": f"Test provider {n[-7:]} (synthetic)"} for n in sorted(npi.values())])
    write_schedule(setup / "fee-schedule.csv", p.rates)
    (setup / "benefit-plan.json").write_text(json.dumps(benefit_plan(p.auth_code), indent=2) + "\n", encoding="utf-8")
    rate_change = write_rate_change(p, setup, key, number, rng)

    lay.write_csv(key / "answer-key.csv", lay.KEY_COLUMNS, sorted(({
        "claim_number": number[ref], "group": p.group[ref], "error": p.error.get(ref, ""),
        "related_claim_number": number[p.related[ref]] if ref in p.related else "",
        "core_paid": money(c.paid), "correct_paid": money(p.correct[ref]), "detail": p.detail.get(ref, ""),
        "cms_claim_id": "" if ref.startswith("added-") else ref,
    } for ref, c in p.claims.items()), key=lambda r: r["claim_number"]))

    summary = {
        "test": "Paid-claims accuracy test, synthetic claims with planted errors",
        "official": official, "seed": seed, "as_of": AS_OF.isoformat(),
        "claims": len(p.claims), "lines": len(rows), "people": len(persons), "providers": len(npi),
        "groups": dict(sorted(Counter(p.group.values()).items())),
        "planted": {t.key: sum(1 for e in p.error.values() if e == t.key) for t in lay.ERROR_TYPES},
        "left_out": left_out, "already_there": dict(sorted(oddities.items())),
        "authorization_code": p.auth_code, "filled_in": filled_in,
        "rate_change": rate_change, "sources": sources,
    }
    (key / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    # Safe to publish before the run: it proves the key wasn't changed without giving any answer.
    (out / "fingerprints.json").write_text(json.dumps({
        "official": official, "seed": seed, "scripts": {f.name: lay.sha256(f) for f in sorted(lay.HERE.glob("*.py")) if not f.name.startswith("test_")},
        "ended_codes": lay.sha256(lay.FIXTURES / "ended-codes.csv"), "commit": git_commit(),
        "key": lay.fingerprints(key), "cho": lay.fingerprints(out / "cho"), "cms_files": sources,
    }, indent=2) + "\n", encoding="utf-8")
    return summary


def claim_rows(c: Claim, number: str, member: dict, npi: dict) -> list[dict]:
    head = {
        "id": number, "member": member[c.person], "type": "professional-nonclinician", "from": c.start, "to": c.end,
        "received": c.received, "paid": c.paid_on, "status": "denied" if c.denial else "paid", "denial": c.denial,
        "billing": npi[c.billing], "rendering": npi[c.rendering],
    }
    lines = [{"code": l.code, "desc": "", "units": l.units, "billed": l.charge / 100, "allowed": l.paid / 100, "paid": l.paid / 100,
              "member": 0.0, "pos": c.pos, "dx": (c.diagnoses[0], "")} for l in c.lines]
    rows = lay.tx_demo._claim_rows(head, lines)
    for i, row in enumerate(rows):
        # One diagnosis a row: the first is the principal one. Any left over get rows with no line.
        row["Diagnosis code"] = c.diagnoses[i] if i < len(c.diagnoses) else ""
        row["Diagnosis code type"] = "icd10" if row["Diagnosis code"] else ""
        row["Diagnosis type"] = ("principal" if i == 0 else "secondary") if row["Diagnosis code"] else ""
        row["Procedure code type"] = "CPT" if row["Procedure code"][0].isdigit() else "HCPCS"
    header = {k: ("" if k in LINE_ONLY else v) for k, v in rows[0].items()}
    rows += [dict(header, **{"Diagnosis code": d, "Diagnosis code type": "icd10", "Diagnosis type": "secondary"})
             for d in c.diagnoses[len(rows):]]
    return rows


LINE_ONLY = {"Line number", "Service (from) date", "Service to date", "Place of service code", "Revenue center code",
             "Number of units", "Line submitted amount", "Line allowed amount", "Line payment amount", "Line member liability",
             "Procedure code", "Procedure description", "Procedure code type", "Procedure type", "Modifier Code-1"}


def member_row(member_id: str, i: int, known) -> dict:
    birth, sex = known or (None, "")
    return {"Member id": member_id, "First name": FIRST[i % len(FIRST)], "Last name": LAST[i % len(LAST)], "Middle name": "",
            "Date of birth": (birth or dt.date(1950, 1, 1)).isoformat(), "Gender code": sex or "U",
            "Home_Address line": f"{100 + i} Example Street", "Home_City": "Phoenix", "Home_State": "AZ", "Home_Zip code": "85001",
            "Subscriber id": member_id, "Relationship to subscriber": "self"}


def coverage_row(member_id: str, ended: dt.date | None) -> dict:
    return {"Coverage id": f"COV-{member_id}", "Member id": member_id, "Subscriber id": member_id, "Dependent number": "00",
            "Coverage type": "PPO", "Coverage status": "active", "Start date": COVERAGE_START.isoformat(),
            "End date": ended.isoformat() if ended else "", "Group id": lay.GROUP_ID, "Group name": "Accuracy test group (synthetic)",
            "Plan identifier": lay.PLAN_CODE, "Plan name": "Accuracy test plan (synthetic)", "Payer identifier": "ACC-TEST-PAYER",
            "Relationship to subscriber": "self"}


def auth_row(auth_number: str, c: Claim, code: str, member: dict, npi: dict) -> dict:
    units = str(sum(l.units for l in c.lines if l.code == code))
    asked, first, last = c.start - dt.timedelta(days=12), c.start - dt.timedelta(days=5), c.end + dt.timedelta(days=5)
    row = dict.fromkeys(lay.AUTH_COLUMNS, "")
    row.update({
        "authorization_number": auth_number, "member_id": member[c.person], "status": "approved", "received_date": asked.isoformat(),
        "decision_date": (asked + dt.timedelta(days=2)).isoformat(), "requesting_provider_npi": npi[c.billing],
        "requesting_provider_name": "Test provider (synthetic)", "servicing_provider_npi": npi[c.rendering], "request_type": "prior",
        "service_type_code": "1", "level_of_service": "standard", "line_of_business": "Commercial",
        "requested_from_date": first.isoformat(), "requested_to_date": last.isoformat(), "approved_from_date": first.isoformat(),
        "approved_to_date": last.isoformat(), "diagnosis_codes": c.diagnoses[0] if c.diagnoses else "", "line_number": "1",
        "procedure_code": code, "requested_units": units, "approved_units": units, "unit_type": "UN", "place_of_service": c.pos,
        "line_status": "approved",
    })
    return row


def write_schedule(path: Path, rates: dict[str, int]) -> None:
    # The same rate in and out of a facility, so place of service never changes a price.
    lay.write_csv(path, ["Procedure Code", "Modifier", "Description", "Non-Facility Fee", "Facility Fee"],
                  [{"Procedure Code": code, "Modifier": "", "Description": "Made-up rate", "Non-Facility Fee": money(rate),
                    "Facility Fee": money(rate)} for code, rate in sorted(rates.items())])


def benefit_plan(auth_code: str) -> dict:
    nothing = {"inNetworkCopay": 0, "inNetworkCoinsurance": 0, "deductibleApplies": False}
    categories = ["Office Visit", "Preventive Care", "Laboratory", "Imaging", "Physical Therapy", "Emergency Room", "Pharmacy"]
    return {
        "planId": lay.PLAN_ID, "planName": "Accuracy test plan (synthetic)", "payer": "Accuracy test payer (synthetic)",
        "effectiveDate": f"{COVERAGE_START}T00:00:00Z", "planType": "PPO", "lineOfBusiness": "Commercial", "isActive": True,
        "costSharing": dict.fromkeys(["individualDeductible", "familyDeductible", "individualOutOfPocketMax", "familyOutOfPocketMax",
                                      "inNetworkDeductible", "outOfNetworkDeductible", "inNetworkOutOfPocketMax",
                                      "outOfNetworkOutOfPocketMax"], 0),
        "benefits": [dict(serviceCategory=c, description=f"{c}: no cost to the member", priorAuthRequired=False, **nothing) for c in categories]
        + [dict(serviceCategory="Needs authorization", description="Synthetic plan rule: this code needs an authorization",
                cptCodes=[auth_code], priorAuthRequired=True, **nothing)],
        "networkTiers": [],
    }


def write_rate_change(p: Planter, setup: Path, key: Path, number: dict, rng: random.Random) -> dict:
    """Part two: one code's rate goes up from the first day. The key says what each claim should then have paid."""
    with_code = defaultdict(set)
    for ref, c in p.claims.items():
        for l in c.lines:
            with_code[l.code].add(ref)
    most = min(lay.MAX_CLAIMS_PER_RATE_CHANGE - 100, len(p.claims) // 5)
    fits = sorted(code for code, refs in with_code.items()
                  if code != p.auth_code and code in p.rates and sum(p.group[r] == lay.CLEAN for r in refs) >= p.per_type and len(refs) <= most)
    if not fits:
        return {"code": None, "why": "no code has enough claims and few enough for one measure"}
    code = rng.choice(fits)
    new_rate = p.rates[code] + max(50, int(p.rates[code] * 0.06))
    write_schedule(setup / "fee-schedule-raised.csv", {**p.rates, code: new_rate})
    rows = []
    for ref in sorted(with_code[code], key=number.get):
        c = p.claims[ref]
        correct = sum((new_rate if l.code == code else p.rates[l.code]) * l.units for l in c.lines)
        scored = p.group[ref] in (lay.CLEAN, lay.SETUP)
        rows.append({"claim_number": number[ref], "group": p.group[ref], "core_paid": money(c.paid),
                     "correct_paid_at_new_rate": money(correct) if scored else "", "expected_difference": money(correct - c.paid) if scored else ""})
    lay.write_csv(key / "rate-change-key.csv", lay.RATE_KEY_COLUMNS, rows)
    return {"code": code, "old_rate": money(p.rates[code]), "new_rate": money(new_rate), "claims_with_the_code": len(rows)}


def git_commit() -> str:
    try:
        return subprocess.run(["git", "-C", str(lay.HERE), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


# ── commands ─────────────────────────────────────────────────────────────────


def load_tables(args, codes: set[str]) -> tuple[cms.Tables, dict]:
    tables, used = cms.Tables(), {}
    if args.pairs:
        tables.pairs = cms.read_pairs([Path(f) for f in args.pairs], codes)
    if args.units:
        tables.units = cms.read_units(Path(args.units))
    if args.follow_up_days:
        tables.global_days = cms.read_global_days(Path(args.follow_up_days))
    for f in [*(args.pairs or []), args.units, args.follow_up_days]:
        if f:
            used[Path(f).name] = lay.sha256(Path(f))
    return tables, used


def check_decisions(path: str | None) -> None:
    """An official run waits for the owner's own answers. Nothing here can supply them."""
    if not path or not Path(path).exists():
        raise SystemExit("An official run needs --decisions, filled in by the owner. Start from fixtures/decisions.example.json.")
    said = json.loads(Path(path).read_text(encoding="utf-8"))
    missing = [name for name, ok in [
        ("error_list_approved_on", bool(said.get("error_list_approved_on"))),
        ("publish_first_score_whatever_it_says", said.get("publish_first_score_whatever_it_says") is True),
        ("cms_code_license_accepted_by", bool(said.get("cms_code_license_accepted_by"))),
    ] if not ok]
    if missing:
        raise SystemExit(f"Still to decide in {Path(path).name}: {', '.join(missing)}. The official run stops here until they are set.")


def cmd_plant(args) -> int:
    out = Path(args.out)
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} is not empty. Every run gets its own folder.")
    if args.official:
        check_decisions(args.decisions)
        if not (args.pairs and args.units and args.follow_up_days):
            raise SystemExit("An official run needs all three CMS files: --pairs, --units and --follow-up-days.")
        if args.seed not in (None, OFFICIAL_SEED) or args.claims or args.per_type:
            raise SystemExit("An official run uses the published seed, 40,000 claims and 300 errors of each type.")
        seed, target, per_type = OFFICIAL_SEED, OFFICIAL_CLAIMS, OFFICIAL_PER_TYPE
    else:
        if args.seed is None or args.seed == OFFICIAL_SEED:
            raise SystemExit("A rehearsal needs its own --seed, different from the official one.")
        seed, target = args.seed, args.claims or 1_000
        per_type = args.per_type or max(1, target // 100)

    folder = Path(args.cms)
    window = tuple(_shift_back(d) for d in WINDOW)
    people = sample_people(cms.claims_per_person(folder, *window), target, seed)
    claims = [replace(c, start=years_forward(c.start), end=years_forward(c.end)) for c in cms.read_claims(folder, *window, people)]
    tables, used = load_tables(args, {l.code for c in claims for l in c.lines})
    keys = [t.key for t in lay.ERROR_TYPES if all(getattr(tables, need) for need in t.needs)]
    left_out = [t.key for t in lay.ERROR_TYPES if t.key not in keys]

    p = Planter(claims, tables, seed, per_type, lay.read_csv(lay.FIXTURES / "ended-codes.csv"))
    filled_in = p.price_and_date()
    oddities = p.set_aside_oddities()
    p.choose_authorization_code()
    p.plant_all(keys)
    p.finish()
    if len(p.claims) > lay.MAX_CLAIMS_PER_RUN:
        raise SystemExit(f"{len(p.claims):,} claims is more than CHO runs at once ({lay.MAX_CLAIMS_PER_RUN:,}).")
    sources = {f.name: lay.sha256(f) for f in sorted(folder.iterdir()) if f.name.startswith(("carrier.csv", "beneficiary_"))} | used
    summary = write_all(p, cms.read_people(folder, people), out, seed, args.official, left_out, oddities, filled_in, sources)

    import verify
    problems = verify.check(out)
    if problems:
        print("\n".join(problems[:40]), file=sys.stderr)
        raise SystemExit(f"{len(problems)} problem(s) in the files just written. Do not use {out}.")
    print(f"{'Official' if args.official else 'Rehearsal'} files for {summary['claims']:,} synthetic claims are in {out}.")
    print(f"  Planted: {sum(summary['planted'].values()):,} errors of {len(keys)} types. Set aside as already there: {sum(oddities.values()):,}.")
    if left_out:
        print(f"  Left out, no CMS file for them: {', '.join(left_out)}. This run can't be published.")
    print(f"  Load only {out / 'cho'}. Keep {out / 'key'} off the CHO server.")
    return 0


def cmd_inspect(args) -> int:
    folder, window = Path(args.cms), tuple(_shift_back(d) for d in WINDOW)
    counts = cms.claims_per_person(folder, *window)
    claims = cms.read_claims(folder, *window, set(counts))
    codes = Counter(l.code for c in claims for l in c.lines)
    print(f"CMS service days {window[0]} to {window[1]}: {len(claims):,} professional claims, {len(counts):,} people")
    print(f"Lines {sum(codes.values()):,}, codes {len(codes)}, billing providers {len({c.billing for c in claims}):,}, "
          f"no diagnosis {sum(not c.diagnoses for c in claims):,}, longer than a day {sum(c.end > c.start for c in claims):,}")
    print("Most claims for one person:", max(counts.values(), default=0))
    for code, n in codes.most_common():
        print(f"  {code}  {n:,} lines{'  (visit)' if code in lay.VISITS else ''}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    look = sub.add_parser("inspect")
    look.add_argument("--cms", required=True)
    look.set_defaults(func=cmd_inspect)
    plant = sub.add_parser("plant")
    plant.add_argument("--cms", required=True, help="folder with carrier.csv and beneficiary_*.csv (or .gz)")
    plant.add_argument("--out", required=True, help="new, empty folder")
    mode = plant.add_mutually_exclusive_group(required=True)
    mode.add_argument("--rehearsal", action="store_true")
    mode.add_argument("--official", action="store_true")
    plant.add_argument("--seed", type=int)
    plant.add_argument("--claims", type=int)
    plant.add_argument("--per-type", type=int)
    plant.add_argument("--decisions")
    plant.add_argument("--pairs", nargs="+", help="NCCI practitioner PTP .txt files")
    plant.add_argument("--units", help="practitioner MUE .csv")
    plant.add_argument("--follow-up-days", help="Medicare PFS relative value .csv")
    plant.set_defaults(func=cmd_plant)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
