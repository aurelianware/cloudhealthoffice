"""Tests for the AI examiner demo claim in cho_demo.py.

    python3 -m pytest scripts/demo/gcp/test_cho_demo.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cho_demo  # noqa: E402

TEMPLATE = {
    "id": "existing-claim",
    "claimNumber": "MCC-000123",
    "status": 5,
    "adjudicationResult": {"payerPayment": 100},
    "memberId": "MBR-1",
    "subscriberId": "MBR-1",
    "patientFirstName": "Synthetic",
    "patientLastName": "Member",
    "billingProviderNPI": "1234567893",
    "billingProviderName": "Synthetic Surgical Group",
    "serviceProviderNPI": "1234567893",
    "lineOfBusiness": 1,
    "claimType": 1,
}


def _claim():
    return cho_demo.build_ai_demo_claim(TEMPLATE, "2026-12-19", "21", "AIDEMO-1")


def test_borrows_only_member_and_provider_fields():
    claim = _claim()
    assert claim["memberId"] == "MBR-1"
    assert claim["billingProviderNPI"] == "1234567893"
    for server_owned in ("id", "status", "adjudicationResult"):
        assert server_owned not in claim
    assert claim["claimNumber"] == "AIDEMO-1"


def test_bills_the_ncci_pair_with_no_distinct_service_modifier():
    lines = _claim()["claimLines"]
    assert [l["procedureCode"] for l in lines] == ["44950", "44005"]
    assert all(l["modifiers"] == [] for l in lines)
    assert {l["serviceDateFrom"] for l in lines} == {"2026-12-19T00:00:00Z"}


def test_line_two_points_to_a_second_diagnosis():
    claim = _claim()
    assert [d["code"] for d in claim["diagnosisCodes"]] == ["K35.80", "K66.0"]
    assert [l["diagnosisPointers"] for l in claim["claimLines"]] == [[1], [2]]


def test_total_matches_the_lines():
    claim = _claim()
    assert claim["totalChargeAmount"] == sum(l["chargeAmount"] for l in claim["claimLines"])


def test_the_pair_is_in_the_seed_ncci_table_with_modifier_indicator_1():
    root = Path(__file__).resolve().parents[3]
    seed = (root / "src/engines/CloudHealthOffice.NcciEngine/Data/NcciSeedData.cs").read_text()
    assert '("44950", "44005", NcciModifierIndicator.Allowed' in seed
