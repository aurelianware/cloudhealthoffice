namespace ClaimsService.Services.Adjudication.Shadow;

/// <summary>
/// The plain-language reason behind a shadow difference, for the people who
/// read a run's results without knowing CHO's stage names: a CFO, a VP of
/// Claims, a payment integrity lead. Each differing decided claim falls in one
/// category, named for the direction of the money: "Paid above the contract
/// or fee schedule" when the core paid more than CHO would have, "Paid below
/// the contract or fee schedule" when it paid less.
///
/// <para>
/// The category comes from, in order: a prior-authorization disagreement
/// (<see cref="ShadowAuthorizationMismatch"/>); the denial code of the side
/// that denied (CHO's for an overpayment, the core's for an underpayment);
/// then the stage that drove the difference
/// (<see cref="ShadowRunReportBuilder.DrivingStage"/>). Every category is a
/// lead for the plan's review, not a determination.
/// </para>
/// </summary>
public static class ShadowFindingCategory
{
    public const string Pricing = "Pricing";
    public const string Duplicate = "Duplicate";
    public const string Bundling = "Bundling";
    public const string OtherPayer = "OtherPayer";
    public const string Authorization = "Authorization";
    public const string BenefitLimit = "BenefitLimit";
    public const string Eligibility = "Eligibility";
    public const string TimelyFiling = "TimelyFiling";
    public const string Network = "Network";
    public const string CodeValidity = "CodeValidity";
    public const string PlanEdit = "PlanEdit";
    public const string NotCovered = "NotCovered";
    public const string Benefits = "Benefits";
    public const string Other = "Other";

    /// <summary>The category of a differing, decided claim.</summary>
    public static string For(ShadowAdjudicationResult result)
    {
        ArgumentNullException.ThrowIfNull(result);

        if (ShadowAuthorizationMismatch.For(result) is not null)
            return Authorization;

        // The side that denied says why: CHO's code when CHO would pay less,
        // the core's when the core paid less than CHO would have.
        var denial = result.PaidVariance < 0 ? result.ChoDenialCode : result.CoreDenialCode;
        if (ByDenialCode(denial) is { } byCode)
            return byCode;

        return ShadowRunReportBuilder.DrivingStage(result) switch
        {
            Stages.PricingStage.StageName => Pricing,
            Stages.DuplicateClaimStage.StageName => Duplicate,
            Stages.NcciEditsStage.StageName => Bundling,
            Stages.CoordinationOfBenefitsStage.StageName or Stages.ThirdPartyLiabilityStage.StageName => OtherPayer,
            Stages.TimelyFilingStage.StageName => TimelyFiling,
            Stages.NetworkCredentialingStage.StageName or Stages.ProviderIntegrityStage.StageName => Network,
            Stages.CodeValidityStage.StageName => CodeValidity,
            Stages.PlanEditsStage.StageName => PlanEdit,
            Stages.BenefitCalculationStage.StageName => Benefits,
            _ => Other,
        };
    }

    private static string? ByDenialCode(string? code) => code?.Trim() switch
    {
        null or "" => null,
        Stages.DuplicateClaimStage.DuplicateCarc => Duplicate,
        Stages.AdjudicationDenialCodes.NcciIncompatibleCarc or "97" => Bundling,
        Stages.AdjudicationDenialCodes.CoveredByAnotherPayerCarc => OtherPayer,
        "119" => BenefitLimit,
        Stages.BenefitCalculationStage.MemberNotEligibleCarc or Stages.BenefitCalculationStage.MemberNotFoundCarc => Eligibility,
        Stages.AdjudicationDenialCodes.TimelyFilingExpiredCarc => TimelyFiling,
        Stages.AdjudicationDenialCodes.NotNetworkProviderCarc or Stages.AdjudicationDenialCodes.ProviderNotCertifiedCarc => Network,
        Stages.CodeValidityStage.DiagnosisInvalidCarc or Stages.CodeValidityStage.ProcedureInvalidCarc => CodeValidity,
        Stages.AdjudicationDenialCodes.NonCoveredCarc => NotCovered,
        _ when ShadowAuthorizationMismatch.IsAuthorizationCarc(code) => Authorization,
        _ => null,
    };

    /// <summary>A plan reader's name for a category, for possible overpayments (core paid more) or underpayments.</summary>
    public static string Label(string category, bool overpayment) => (category, overpayment) switch
    {
        (Pricing, true) => "Paid above the contract or fee schedule",
        (Pricing, false) => "Paid below the contract or fee schedule",
        (Duplicate, true) => "Paid twice for the same service",
        (Duplicate, false) => "Denied as a duplicate, but CHO found no earlier payment",
        (Bundling, true) => "Lines that should have been bundled",
        (Bundling, false) => "Denied for bundling, but the lines can be paid separately",
        (OtherPayer, true) => "Another insurer should have paid first",
        (OtherPayer, false) => "Denied for other insurance, but none was on file",
        (Authorization, true) => "Paid without the authorization the plan's policy requires",
        (Authorization, false) => "Denied for authorization, but an approved one was on file",
        (BenefitLimit, true) => "Paid after the benefit limit was reached",
        (BenefitLimit, false) => "Denied for a benefit limit not yet reached",
        (Eligibility, true) => "Paid for a member not eligible on the date of service",
        (Eligibility, false) => "Denied for eligibility, but the member was covered",
        (TimelyFiling, true) => "Paid although filed after the deadline",
        (TimelyFiling, false) => "Denied as filed late, but filed in time",
        (Network, true) => "Paid to a provider not in network or not enrolled",
        (Network, false) => "Denied for network, but the provider is in network",
        (CodeValidity, true) => "Paid with a code not valid on the date of service",
        (CodeValidity, false) => "Denied for a code that was valid on the date of service",
        (PlanEdit, true) => "Paid against one of the plan's own edit rules",
        (PlanEdit, false) => "Denied by an edit rule that does not apply",
        (NotCovered, true) => "Paid for a service the plan does not cover",
        (NotCovered, false) => "Denied as not covered, but the plan covers it",
        (Benefits, true) => "Paid more than the member's benefits allow",
        (Benefits, false) => "Paid less than the member's benefits allow",
        (_, true) => "Other differences where the core paid more",
        (_, false) => "Other differences where the core paid less",
    };
}
