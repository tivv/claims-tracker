import pytest
from sqlalchemy.orm import Session
from app.models import Match, ProviderAlias
from app.matching import normalize, _first_name, _provider_matches, run_matching
from datetime import date


class TestNormalize:
    def test_lowercases(self):
        assert normalize("SUNRISE BEHAVIOR") == "sunrise behavior"

    def test_strips_leading_trailing_whitespace(self):
        assert normalize("  hello  ") == "hello"

    def test_collapses_internal_whitespace(self):
        assert normalize("sunrise  behavior   therapy") == "sunrise behavior therapy"

    def test_strips_punctuation(self):
        assert normalize("St. Mary's") == "st marys"

    def test_strips_special_chars(self):
        assert normalize("Carter, Alex") == "carter alex"

    def test_keeps_numbers(self):
        assert normalize("Provider 123") == "provider 123"

    def test_empty_string(self):
        assert normalize("") == ""


class TestFirstName:
    def test_first_last(self):
        assert _first_name("Alex Carter") == "alex"

    def test_last_comma_first(self):
        assert _first_name("Carter, Alex") == "alex"

    def test_last_comma_first_middle(self):
        assert _first_name("Carter, Alex M.") == "alex"

    def test_single_name(self):
        assert _first_name("Alex") == "alex"


class TestProviderMatches:
    def test_exact_match(self):
        assert _provider_matches("Sunrise Behavior Therapy", "Sunrise Behavior Therapy", [])

    def test_exact_match_case_insensitive(self):
        assert _provider_matches("SUNRISE BEHAVIOR", "sunrise behavior", [])

    def test_prefix_match_claim_truncated(self):
        # Anthem truncates at ~25 chars
        assert _provider_matches("Sunrise Behavior Therapy LLC", "Sunrise Behavior Therapy L", [])

    def test_prefix_match_submission_shorter(self):
        assert _provider_matches("Lakeside Regional", "Lakeside Regional Medical Center", [])

    def test_alias_match(self):
        aliases = [("bluebird speech", "bluebird speech and language")]
        assert _provider_matches("Bluebird Speech", "Bluebird Speech and Language", aliases)

    def test_no_match(self):
        assert not _provider_matches("Dr. Smith", "Sunrise Behavior Therapy", [])

    def test_prefix_match_with_unrelated_aliases_present(self):
        # Aliases exist but don't involve these providers — prefix match should still work
        aliases = [("bluebird speech", "bluebird speech and language")]
        assert _provider_matches("Lakeside Regional", "Lakeside Regional Medical Center", aliases)


class TestRunMatching:
    def test_auto_match_exact_provider(self, db: Session, make_submission, make_claim):
        sub = make_submission()
        claim = make_claim()
        result = run_matching(db)
        assert len(result.auto_matched) == 1
        assert result.auto_matched[0] == (sub.id, claim.claim_number)
        assert db.get(Match, claim.claim_number) is not None

    def test_auto_match_prefix_provider(self, db: Session, make_submission, make_claim):
        sub = make_submission(provider_name="Sunrise Behavior Therapy LLC")
        claim = make_claim(provider_name="Sunrise Behavior Therapy L")
        result = run_matching(db)
        assert len(result.auto_matched) == 1

    def test_auto_match_via_alias(self, db: Session, make_submission, make_claim):
        alias = ProviderAlias(
            canonical_name="bluebird speech",
            anthem_name="bluebird speech and language",
        )
        db.add(alias)
        db.commit()
        sub = make_submission(provider_name="Bluebird Speech")
        claim = make_claim(provider_name="Bluebird Speech and Language")
        result = run_matching(db)
        assert len(result.auto_matched) == 1

    def test_no_match_different_date(self, db: Session, make_submission, make_claim):
        make_submission(service_date=date(2025, 11, 4))
        make_claim(service_date=date(2025, 10, 1))
        result = run_matching(db)
        assert result.auto_matched == []
        assert result.suggestions == []

    def test_no_match_different_member(self, db: Session, make_submission, make_claim):
        make_submission(member_name="Alex Carter")
        make_claim(patient_name="Jordan Rivera")
        result = run_matching(db)
        assert result.auto_matched == []
        assert result.suggestions == []

    def test_tier1_conflict_becomes_suggestion(self, db: Session, make_submission, make_claim):
        sub = make_submission()
        claim1 = make_claim(claim_number="CLM-001")
        claim2 = make_claim(claim_number="CLM-002")
        result = run_matching(db)
        assert result.auto_matched == []
        assert len(result.suggestions) == 1
        assert set(result.suggestions[0][1]) == {"CLM-001", "CLM-002"}

    def test_tier2_suggestion_provider_mismatch(self, db: Session, make_submission, make_claim):
        sub = make_submission(provider_name="Dr. Smith Psychiatry")
        claim = make_claim(provider_name="Smith John MD")
        result = run_matching(db)
        assert result.auto_matched == []
        assert len(result.suggestions) == 1
        assert result.suggestions[0][0] == sub.id

    def test_already_matched_submission_skipped(self, db: Session, make_submission, make_claim):
        sub = make_submission()
        claim = make_claim()
        db.add(Match(submission_id=sub.id, anthem_claim_number=claim.claim_number, match_type="manual"))
        db.commit()
        result = run_matching(db)
        assert result.auto_matched == []

    def test_already_matched_claim_skipped(self, db: Session, make_submission, make_claim):
        sub1 = make_submission(provider_name="Provider A")
        sub2 = make_submission(provider_name="Provider A")
        claim = make_claim(provider_name="Provider A")
        db.add(Match(submission_id=sub1.id, anthem_claim_number=claim.claim_number, match_type="manual"))
        db.commit()
        result = run_matching(db)
        # claim is already matched, sub2 should get no match
        assert result.auto_matched == []

    def test_date_range_auto_matches_exact_received_date_split_ignoring_noise(
        self, db: Session, make_submission, make_claim
    ):
        # Mirrors real Jan 2026 Azzolino 5-way split with unrelated "Patient View Only" noise.
        db.add(ProviderAlias(
            canonical_name="azzolino chiropractic neurology",
            anthem_name="patient view only",
        ))
        db.commit()
        sub = make_submission(
            member_name="Vladyslav Tymchyshyn",
            provider_name="Azzolino Chiropractic Neurology",
            service_date=date(2026, 1, 10),
            service_date_end=date(2026, 1, 31),
            amount_billed=480_500,
            expected_reimbursement=480_500,
        )
        # 5 true split claims sharing received_date=2026-04-06, summing to $4,805.00
        split_specs = [
            ("CLM-A1", date(2026, 1, 10), 66_500),
            ("CLM-A2", date(2026, 1, 14), 69_500),
            ("CLM-A3", date(2026, 1, 17), 84_500),
            ("CLM-A4", date(2026, 1, 28), 66_500),
            ("CLM-A5", date(2026, 1, 31), 193_500),
        ]
        for num, dt, amt in split_specs:
            make_claim(
                claim_number=num, patient_name="Vladyslav", provider_name="Patient View Only",
                service_date=dt, received_date=date(2026, 4, 6),
                status="Approved", billed=amt, plan_paid=amt,
            )
        # Unrelated "Patient View Only" noise inside the same date range on different received_dates
        make_claim(
            claim_number="CLM-NOISE-1", patient_name="Vladyslav", provider_name="Patient View Only",
            service_date=date(2026, 1, 16), received_date=date(2026, 4, 11),
            status="Approved", billed=15_000, plan_paid=15_000,
        )
        make_claim(
            claim_number="CLM-NOISE-2", patient_name="Vladyslav", provider_name="Patient View Only",
            service_date=date(2026, 1, 19), received_date=date(2026, 1, 26),
            status="Approved", billed=21_315, plan_paid=1_521,
        )

        result = run_matching(db)
        matched_nums = {cn for _, cn in result.auto_matched}
        assert matched_nums == {"CLM-A1", "CLM-A2", "CLM-A3", "CLM-A4", "CLM-A5"}
        assert result.suggestions == []

    def test_chaotic_multi_claim_set_goes_to_suggestions_not_auto(
        self, db: Session, make_submission, make_claim
    ):
        # Mirrors July 2026 case where Anthem created duplicate Approved/Pending/Denied claims
        # on the same received_date whose sum exceeds amount_billed.
        sub = make_submission(
            service_date=date(2026, 7, 8),
            service_date_end=date(2026, 7, 29),
            amount_billed=394_000,
            expected_reimbursement=394_000,
        )
        make_claim(claim_number="CLM-1", service_date=date(2026, 7, 8), received_date=date(2026, 12, 12),
                   status="Approved", billed=186_000, plan_paid=186_000)
        make_claim(claim_number="CLM-2", service_date=date(2026, 7, 8), received_date=date(2026, 12, 12),
                   status="Pending", billed=215_500, plan_paid=0)
        make_claim(claim_number="CLM-3", service_date=date(2026, 7, 18), received_date=date(2026, 12, 12),
                   status="Approved", billed=156_000, plan_paid=156_000)
        make_claim(claim_number="CLM-4", service_date=date(2026, 7, 29), received_date=date(2026, 12, 12),
                   status="Approved", billed=52_000, plan_paid=52_000)

        result = run_matching(db)
        assert result.auto_matched == []
        assert len(result.suggestions) == 1
        assert result.suggestions[0][0] == sub.id
        assert set(result.suggestions[0][1]) == {"CLM-1", "CLM-2", "CLM-3", "CLM-4"}

    def test_partially_matched_submission_suggests_remaining_claims_never_auto(
        self, db: Session, make_submission, make_claim
    ):
        sub = make_submission(
            service_date=date(2026, 4, 1),
            service_date_end=date(2026, 4, 29),
            amount_billed=208_000,
            expected_reimbursement=208_000,
        )
        c1 = make_claim(claim_number="CLM-1", service_date=date(2026, 4, 1), received_date=date(2026, 5, 23),
                        status="Approved", billed=136_000, plan_paid=136_000)
        c2 = make_claim(claim_number="CLM-2", service_date=date(2026, 4, 29), received_date=date(2026, 5, 23),
                        status="Approved", billed=72_000, plan_paid=72_000)
        db.add(Match(submission_id=sub.id, anthem_claim_number=c1.claim_number, match_type="auto"))
        db.commit()

        result = run_matching(db)
        # Never auto-matches onto an already-matched submission, but surfaces CLM-2 as suggestion.
        assert result.auto_matched == []
        assert result.suggestions == [(sub.id, ["CLM-2"])]
