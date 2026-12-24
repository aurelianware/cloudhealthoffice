"""Small made-up files in the CMS layouts, for the tests and for trying the scripts without a download.

  make_test_files.py DIR [--claims 3000]

Nothing in them comes from CMS or any person. The code pairs, unit limits and
follow-up days are placeholders in the right layout, not the licensed tables.
"""

from __future__ import annotations

import argparse
import datetime as dt
import random
from pathlib import Path

CODES = {"99213": 130, "99214": 190, "36415": 12, "80053": 45, "85025": 30, "93000": 60, "97110": 70, "90686": 40, "71046": 85, "G0444": 35}
CARRIER = ["BENE_ID", "CLM_ID", "NCH_NEAR_LINE_REC_IDENT_CD", "CLM_FROM_DT", "CLM_THRU_DT", "PRNCPAL_DGNS_CD", "ICD_DGNS_CD1", "ICD_DGNS_CD2",
           "CARR_CLM_BLG_NPI_NUM", "PRF_PHYSN_NPI", "LINE_NUM", "LINE_SRVC_CNT", "LINE_PLACE_OF_SRVC_CD", "HCPCS_CD",
           "HCPCS_1ST_MDFR_CD", "LINE_SBMTD_CHRG_AMT", "LINE_NCH_PMT_AMT"]
DIAGNOSES = ["E119", "I10", "Z0000", "M25561", "J069", "E785"]


def write(folder: Path, claims: int = 3_000, seed: int = 1) -> None:
    rng = random.Random(seed)
    folder.mkdir(parents=True, exist_ok=True)
    people = [f"-1{i:013d}" for i in range(max(20, claims // 14))]
    doctors = {p: rng.sample([f"99{i:08d}" for i in range(80)], 3) for p in people}
    rows, first = [], dt.date(2021, 9, 1)
    for i in range(claims):
        person = rng.choice(people)
        day = first + dt.timedelta(days=rng.randint(0, 424))
        doctor = rng.choice(doctors[person])
        codes = rng.sample(sorted(CODES), rng.choice([1, 1, 1, 2, 2, 3]))
        dx = rng.sample(DIAGNOSES, 2)
        for n, code in enumerate(codes, start=1):
            units = rng.randint(1, 3) if code == "97110" else 1
            rows.append([person, f"-2{i:013d}", "O", day.strftime("%d-%b-%Y"), day.strftime("%d-%b-%Y"), dx[0], dx[0], dx[1], doctor, doctor,
                         str(n), str(units), "11", code, "", f"{CODES[code] * units * rng.uniform(0.9, 1.1):.2f}", "12.34"])
    (folder / "carrier.csv").write_text("\n".join("|".join(r) for r in [CARRIER, *rows]) + "\n", encoding="utf-8")
    (folder / "beneficiary_2022.csv").write_text("\n".join(["BENE_ID|BENE_BIRTH_DT|SEX_IDENT_CD"] + [
        f"{p}|{dt.date(1930 + i % 30, 1 + i % 12, 1 + i % 28).strftime('%d-%b-%Y')}|{1 + i % 2}" for i, p in enumerate(people)]) + "\n", encoding="utf-8")
    note = "MADE-UP TEST FILE, not CMS data"
    pairs = [("99213", "94760"), ("99214", "94760"), ("93000", "93005"), ("80053", "80048"), ("85025", "85027"), ("71046", "71045"), ("97110", "97010")]
    (folder / "pairs.txt").write_text("\n".join([note, "Column 1\tColumn 2\t*\tEffective Date\tDeletion Date\tModifier\tRationale"]
        + [f"{a}\t{b}\t\t20200101\t*\t1\tTest" for a, b in pairs] + ["99213\t93000\t\t20100101\t20150101\t1\tEnded", "36415\t80053\t\t20200101\t*\t9\tNot an edit"]) + "\n", encoding="utf-8")
    (folder / "units.csv").write_text("\n".join([f'"{note}, with a comma"', "HCPCS/CPT Code,Practitioner Services MUE Values,MUE Adjudication Indicator,MUE Rationale"]
        + [f"{c},{8 if c == '97110' else 1},3 Date of Service Edit: Clinical,Test" for c in [*CODES, "94760", "93005", "80048"]]) + "\n", encoding="utf-8")
    title = [[""] * 13 + ["", "GLOB"], ["HCPCS", "MOD", "DESCRIPTION", "CODE", "PAYMENT", "RVU", "RVU", "IND", "RVU", "IND", "RVU", "TOTAL", "TOTAL", "IND", "DAYS"]]
    data = [[code, "", "Test", "A"] + ["0"] * 10 + [days] for code, days in
            [("99213", "XXX"), ("10060", "010"), ("17110", "010"), ("29881", "090"), ("66984", "090"), ("20610", "000")]]
    (folder / "follow-up-days.csv").write_text("\n".join([note] + [",".join(r) for r in title + data]) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder")
    parser.add_argument("--claims", type=int, default=3_000)
    a = parser.parse_args()
    write(Path(a.folder), a.claims)
