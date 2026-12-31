"""Reads the public CMS files the accuracy test uses.

  carrier.csv, beneficiary_*.csv   CMS 2023 synthetic Medicare release
                                   (scripts/demo/gcp/fetch-cms-synthetic.sh)
  NCCI PTP practitioner .txt       which code pairs may not be paid together
  MUE practitioner .csv            most units of a code in a day
  Medicare PFS relative value file which procedures include follow-up days

The last three carry CPT codes. CMS asks whoever downloads them to accept the
American Medical Association's license, so they are never fetched, copied or
committed here: a person downloads them and passes the paths in.

Amounts are whole cents everywhere.
"""

from __future__ import annotations

import csv
import datetime as dt
import gzip
import io
import re
from dataclasses import dataclass, field, replace
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

CODE = re.compile(r"^[0-9A-Z][0-9]{3}[0-9A-Z]$")
DATE_FORMATS = ("%Y-%m-%d", "%d-%b-%Y", "%Y%m%d", "%m/%d/%Y")


@dataclass(frozen=True)
class Line:
    code: str
    units: int
    charge: int
    paid: int = 0


@dataclass(frozen=True)
class Claim:
    """One professional claim. `ref` names it while planting; the number CHO sees is given out at the end."""
    ref: str
    person: str
    billing: str
    rendering: str
    start: dt.date
    end: dt.date
    pos: str
    diagnoses: tuple[str, ...]
    lines: tuple[Line, ...]
    received: dt.date | None = None
    paid_on: dt.date | None = None
    denial: str = ""

    @property
    def paid(self) -> int:
        return sum(l.paid for l in self.lines)

    def with_lines(self, lines) -> "Claim":
        return replace(self, lines=tuple(lines))


@dataclass
class Tables:
    """What the three licensed CMS files say about the codes in the sample."""
    pairs: dict[str, list[tuple[str, dt.date, dt.date | None]]] = field(default_factory=dict)
    units: dict[str, int] = field(default_factory=dict)
    global_days: dict[str, int] = field(default_factory=dict)

    def bundled(self, a: str, b: str, day: dt.date) -> bool:
        """True when CMS does not pay the two codes together on that day, either way round."""
        return self._pair(a, b, day) or self._pair(b, a, day)

    def _pair(self, first: str, second: str, day: dt.date) -> bool:
        return any(code == second and start <= day and (end is None or day < end)
                   for code, start, end in self.pairs.get(first, ()))


def cents(value) -> int:
    try:
        amount = Decimal(str(value).strip() or "0")
    except InvalidOperation:
        return 0
    return int((amount * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP)) if amount.is_finite() else 0


def money(amount: int) -> str:
    return f"{'-' if amount < 0 else ''}{abs(amount) // 100}.{abs(amount) % 100:02d}"


def parse_date(value: str) -> dt.date | None:
    for fmt in DATE_FORMATS:
        try:
            return dt.datetime.strptime(value.strip(), fmt).date()
        except ValueError:
            continue
    return None


def _open(path: Path):
    if path.suffix == ".gz":
        return io.TextIOWrapper(gzip.open(path, "rb"), encoding="utf-8", errors="replace", newline="")
    return path.open(encoding="utf-8", errors="replace", newline="")


def _find(folder: Path, name: str) -> Path:
    for candidate in (folder / name, folder / f"{name}.gz"):
        if candidate.exists():
            return candidate
    raise SystemExit(f"{name} is not in {folder}. Run scripts/demo/gcp/fetch-cms-synthetic.sh first.")


def _rows(path: Path, required: list[str]):
    with _open(path) as f:
        header = [h.strip().strip('"').upper() for h in f.readline().rstrip("\r\n").split("|")]
        missing = [c for c in required if c not in header]
        if missing:
            raise SystemExit(f"{path.name} has no column {', '.join(missing)}. Its columns: {', '.join(header)}")
        index = {name: i for i, name in reversed(list(enumerate(header)))}
        for text in f:
            fields = text.rstrip("\r\n").split("|")
            if len(fields) > 1:
                yield lambda name, _f=fields: (_f[index[name]].strip() if name in index and index[name] < len(_f) else "")


CARRIER_COLUMNS = ["BENE_ID", "CLM_ID", "CLM_FROM_DT", "HCPCS_CD", "LINE_SRVC_CNT", "LINE_SBMTD_CHRG_AMT",
                   "LINE_PLACE_OF_SRVC_CD", "PRNCPAL_DGNS_CD", "CARR_CLM_BLG_NPI_NUM", "PRF_PHYSN_NPI"]


def claims_per_person(folder: Path, start: dt.date, end: dt.date) -> dict[str, int]:
    """How many professional claims each person has with a first service day in the window."""
    seen: dict[str, set[str]] = {}
    for get in _rows(_find(folder, "carrier.csv"), CARRIER_COLUMNS):
        day = parse_date(get("CLM_FROM_DT"))
        if day and start <= day <= end and CODE.match(get("HCPCS_CD").upper()):
            seen.setdefault(get("BENE_ID"), set()).add(get("CLM_ID"))
    return {person: len(ids) for person, ids in seen.items()}


def read_claims(folder: Path, start: dt.date, end: dt.date, people: set[str]) -> list[Claim]:
    """Every professional claim of these people in the window, lines in file order. CMS's payments are not read."""
    heads: dict[str, Claim] = {}
    lines: dict[str, list[Line]] = {}
    for get in _rows(_find(folder, "carrier.csv"), CARRIER_COLUMNS):
        person, code = get("BENE_ID"), get("HCPCS_CD").upper()
        first = parse_date(get("CLM_FROM_DT"))
        if person not in people or not first or not start <= first <= end or not CODE.match(code):
            continue
        ref = get("CLM_ID")
        if ref not in heads:
            last = parse_date(get("CLM_THRU_DT")) or first
            codes = [get("PRNCPAL_DGNS_CD")] + [get(f"ICD_DGNS_CD{i}") for i in range(1, 13)]
            billing = get("CARR_CLM_BLG_NPI_NUM") or get("PRF_PHYSN_NPI") or f"claim {ref}"
            heads[ref] = Claim(ref, person, billing, get("PRF_PHYSN_NPI") or billing, first, max(first, last),
                               (get("LINE_PLACE_OF_SRVC_CD") or "11").zfill(2),
                               tuple(dict.fromkeys(c.upper().replace(".", "") for c in codes if c))[:12], ())
            lines[ref] = []
        units = max(1, cents(get("LINE_SRVC_CNT")) // 100)
        lines[ref].append(Line(code, units, max(0, cents(get("LINE_SBMTD_CHRG_AMT")))))
    return [claim.with_lines(lines[ref]) for ref, claim in heads.items()]


def read_people(folder: Path, people: set[str]) -> dict[str, tuple[dt.date | None, str]]:
    """Birth date and sex (F, M or empty) from the beneficiary files. Later years win."""
    out: dict[str, tuple[dt.date | None, str]] = {}
    for path in sorted(p for p in folder.glob("beneficiary_*.csv*") if p.name.endswith((".csv", ".csv.gz"))):
        for get in _rows(path, ["BENE_ID", "BENE_BIRTH_DT"]):
            if get("BENE_ID") in people:
                sex = {"1": "M", "2": "F"}.get(get("SEX_IDENT_CD") or get("BENE_SEX_IDENT_CD"), "")
                out[get("BENE_ID")] = (parse_date(get("BENE_BIRTH_DT")), sex)
    return out


# ── the licensed tables ──────────────────────────────────────────────────────


def _table_rows(path: Path):
    with _open(path) as f:
        for text in f:
            if "\t" in text:
                yield [c.strip().strip('"') for c in text.rstrip("\r\n").split("\t")]
            elif text.strip():
                yield [c.strip() for c in next(csv.reader([text]))]


def read_pairs(paths: list[Path], first_codes: set[str]) -> dict[str, list[tuple[str, dt.date, dt.date | None]]]:
    """PTP rows whose first code is in the sample. Indicator 9 rows are not edits."""
    pairs: dict[str, list] = {}
    rows = 0
    for path in paths:
        for f in _table_rows(path):
            if len(f) < 6 or not CODE.match(f[0].upper()) or not CODE.match(f[1].upper()):
                continue
            start = parse_date(f[3])
            if not start or f[5] not in ("0", "1", "9"):
                continue
            rows += 1
            if f[5] != "9" and f[0].upper() in first_codes:
                pairs.setdefault(f[0].upper(), []).append((f[1].upper(), start, parse_date(f[4]) if f[4] not in ("", "*") else None))
    if not rows:
        raise SystemExit("No code pairs were read. Pass the practitioner PTP .txt files as CMS ships them.")
    return pairs


def read_units(path: Path) -> dict[str, int]:
    units = {f[0].upper(): int(f[1]) for f in _table_rows(path)
             if len(f) >= 3 and CODE.match(f[0].upper()) and f[1].isdigit()}
    if not units:
        raise SystemExit(f"No daily unit limits were read from {path.name}. Pass the practitioner MUE .csv as CMS ships it.")
    return units


def read_global_days(path: Path) -> dict[str, int]:
    """Codes whose payment includes 10 or 90 days of follow-up (the file's GLOB DAYS column)."""
    header: list[list[str]] = []
    column, days = None, {}
    for f in _table_rows(path):
        if column is None:
            header.append(f)
            # The column title is split over the rows above "HCPCS": GLOB / DAYS.
            if f and f[0].upper().strip() == "HCPCS":
                width = max(len(h) for h in header)
                titles = [" ".join(h[i] for h in header if i < len(h) and h[i]).upper() for i in range(width)]
                # Column 15 has held it for years; the values are checked below either way.
                column = next((i for i, t in enumerate(titles) if t.endswith("GLOB DAYS")), 14)
            continue
        if len(f) > column and CODE.match(f[0].upper()) and f[column] in ("010", "090", "10", "90"):
            days[f[0].upper()] = int(f[column])
    if not days:
        raise SystemExit(f"No follow-up periods were read from {path.name}. Pass the relative value file (PPRRVU) as a .csv.")
    return days
