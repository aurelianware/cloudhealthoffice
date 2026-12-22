using CloudHealthOffice.Portal.Services;

namespace CloudHealthOffice.Portal.Tests.Services;

public class AiExaminerAgreementTests
{
    private static ClaimEditItem Pair(string key = "ncci-1") => new()
    {
        EditKey = key,
        EditType = "NcciPair",
        RuleId = "NE001",
        OverrideLevel = "Examiner",
        CanOverride = true,
        LineNumbers = [2],
        SuggestedCarc = "B20",
    };

    private static ClaimEditItem Mue() => new()
    {
        EditKey = "mue-1",
        EditType = "Mue",
        RuleId = "NE002",
        OverrideLevel = "Examiner",
        CanOverride = true,
        LineNumbers = [1],
    };

    private static EditReviewDraft Draft(params ClaimEditItem[] edits) =>
        new(new ClaimEditsView { ClaimId = "C1", Edits = edits.ToList() });

    [Fact]
    public void Upholding_the_bundling_agrees_with_an_AI_Deny_though_the_claim_resolves_as_Approved()
    {
        var draft = Draft(Pair());

        AiExaminerAgreement.For("Deny", "Approved", draft).Should().Be("Accepted");
    }

    [Fact]
    public void Overriding_the_bundling_overrides_an_AI_Deny()
    {
        var edit = Pair();
        var draft = Draft(edit);
        draft.SetOverride(edit, true);

        AiExaminerAgreement.For("Deny", "Approved", draft).Should().Be("Overridden");
    }

    [Fact]
    public void Overriding_the_bundling_agrees_with_an_AI_Approve_and_upholding_it_does_not()
    {
        var edit = Pair();
        var draft = Draft(edit);

        AiExaminerAgreement.For("Approve", "Approved", draft).Should().Be("Overridden");

        draft.SetOverride(edit, true);
        AiExaminerAgreement.For("Approve", "Approved", draft).Should().Be("Accepted");
    }

    [Theory]
    [InlineData("RequestInfo")]
    [InlineData("EscalateToHuman")]
    public void A_recommendation_with_no_matching_portal_action_is_recorded_as_overridden(string ai)
    {
        AiExaminerAgreement.For(ai, "Approved", Draft(Pair())).Should().Be("Overridden");
        AiExaminerAgreement.For(ai, "Denied").Should().Be("Overridden");
    }

    [Fact]
    public void The_AI_edit_is_the_first_NCCI_pair_edit_not_an_earlier_unit_edit()
    {
        var mue = Mue();
        var pair = Pair();
        var draft = Draft(mue, pair);
        draft.SetOverride(mue, true);

        AiExaminerAgreement.ExaminedEdit(draft).Should().BeSameAs(pair);
        AiExaminerAgreement.For("Deny", "Approved", draft).Should().Be("Accepted");
    }

    [Theory]
    [InlineData("Approve", "Approved", "Accepted")]
    [InlineData("Approve", "Denied", "Overridden")]
    [InlineData("Deny", "Denied", "Accepted")]
    [InlineData("Deny", "Approved", "Overridden")]
    public void Without_an_edit_review_the_whole_claim_disposition_is_compared(string ai, string examiner, string expected)
    {
        AiExaminerAgreement.For(ai, examiner).Should().Be(expected);
    }

    [Fact]
    public void A_review_without_an_NCCI_pair_edit_falls_back_to_the_claim_disposition()
    {
        AiExaminerAgreement.For("Deny", "Approved", Draft(Mue())).Should().Be("Overridden");
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    public void No_recommendation_records_no_agreement(string? ai)
    {
        AiExaminerAgreement.For(ai, "Approved", Draft(Pair())).Should().BeNull();
    }
}
