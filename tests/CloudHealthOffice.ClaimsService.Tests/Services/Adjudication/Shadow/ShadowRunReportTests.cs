using ClaimsService.Controllers;
using ClaimsService.Services.Adjudication;
using ClaimsService.Services.Adjudication.Shadow;
using CloudHealthOffice.Infrastructure.Security;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using NSubstitute;
using Xunit;

namespace CloudHealthOffice.ClaimsService.Tests.Services.Adjudication.Shadow;

public class ShadowRunReportTests
{
    [Fact]
    public void TheReport_SplitsUndecidedFromDecided_AndMoneyByDirection()
    {
        var report = ShadowRunReportBuilder.Build(new ShadowAdjudicationRun(), Results());

        Assert.Equal(7, report.ComparableClaims);
        Assert.Equal(4, report.DecidedClaims);
        // Core paid more than CHO would have: C2 (-30) and C4 (-60).
        Assert.Equal(2, report.CorePaidMore.Claims);
        Assert.Equal(90m, report.CorePaidMore.Amount);
        // Core paid less: C3 (+15).
        Assert.Equal(1, report.CorePaidLess.Claims);
        Assert.Equal(15m, report.CorePaidLess.Amount);
        Assert.Equal(ShadowDiscrepancyKind.All, report.ByKind.Select(r => r.Key));
        Assert.Equal(1, report.ByKind.Single(r => r.Key == ShadowDiscrepancyKind.NotComparable).Claims);
    }

    [Fact]
    public void DecidedClaimsHeldForProviderScreening_AreCountedSeparately()
    {
        var results = Results();
        results[0].HeldForProviderScreening = true;
        results[0].ChoPendCode = ShadowDiscrepancyComparer.ProviderScreeningCode;

        var report = ShadowRunReportBuilder.Build(new ShadowAdjudicationRun(), results);

        Assert.Equal(4, report.DecidedClaims);
        Assert.Equal(ShadowDiscrepancyComparer.ProviderScreeningCode, report.HeldForProviderScreening.Key);
        Assert.Equal(1, report.HeldForProviderScreening.Claims);
        Assert.Equal(60m, report.HeldForProviderScreening.CorePaid);
        Assert.DoesNotContain(report.UndecidedByGap, r => r.Key == ShadowDiscrepancyComparer.ProviderScreeningCode);
    }

    [Fact]
    public void UndecidedGaps_AreRankedByClaims_WithTheMoneyCHOCannotCheckYet()
    {
        var report = ShadowRunReportBuilder.Build(new ShadowAdjudicationRun(), Results());

        var first = report.UndecidedByGap[0];
        Assert.Equal("NOCONTRACT", first.Key);
        Assert.Equal(2, first.Claims);
        Assert.Equal(140m, first.CorePaid);
        Assert.Equal("MEMBERNOTLOADED", report.UndecidedByGap[1].Key);
    }

    [Fact]
    public void StagesDenialsProceduresAndProviders_AreRankedByDollars()
    {
        var report = ShadowRunReportBuilder.Build(new ShadowAdjudicationRun(), Results());

        // C4 (TimelyFiling, 60) outranks C2 (no finding, benefit difference, 30) and C3 (pricing, 15).
        Assert.Equal(["TimelyFiling", "BenefitCalculation", "Pricing"], report.ByChoStage.Select(r => r.Key));
        Assert.Equal("paid → 29", Assert.Single(report.ByDenialCodes).Key);
        Assert.Equal("99214", report.ByProcedure[0].Key);
        Assert.Equal(1, report.ByProcedure[0].Lines);
        Assert.Equal(-30m, report.ByProcedure[0].NetPaidVariance);
        Assert.Equal("2222222222", report.ByBillingProvider[0].Key);
        Assert.Equal(75m, report.ByBillingProvider[0].AbsolutePaidVariance);
        Assert.Equal(["C4", "C3"], report.ByBillingProvider[0].ExampleClaims);
    }

    [Fact]
    public void FindingsByCategory_UsePlainWords_AndAddUpToTheMoneyBuckets()
    {
        var report = ShadowRunReportBuilder.Build(new ShadowAdjudicationRun(), Results());

        // C4 (CHO denies as filed late, 60) outranks C2 (benefit difference, 30).
        Assert.Equal(
            ["Paid although filed after the deadline", "Paid more than the member's benefits allow"],
            report.OverpaymentsByCategory.Select(r => r.Key));
        Assert.Equal(report.CorePaidMore.Claims, report.OverpaymentsByCategory.Sum(r => r.Claims));
        Assert.Equal(report.CorePaidMore.Amount, report.OverpaymentsByCategory.Sum(r => r.AbsolutePaidVariance));

        var under = Assert.Single(report.UnderpaymentsByCategory);
        Assert.Equal("Paid below the contract or fee schedule", under.Key);
        Assert.Equal(report.CorePaidLess.Amount, under.AbsolutePaidVariance);
    }

    [Fact]
    public void FindingsByCategory_ListEveryCategory_EvenPastTopN()
    {
        var results = Results();
        results.Add(Decided("D1", ShadowDiscrepancyKind.OutcomeMismatch, "3333333333", -40m, choDenial: "18",
            finding: "DuplicateClaim: Exact duplicate of claim C1"));

        var report = ShadowRunReportBuilder.Build(new ShadowAdjudicationRun(), results, topN: 1);

        Assert.Single(report.ByChoStage);
        Assert.Equal(3, report.OverpaymentsByCategory.Count);
        Assert.Equal(report.CorePaidMore.Amount, report.OverpaymentsByCategory.Sum(r => r.AbsolutePaidVariance));
    }

    [Theory]
    [InlineData("18", "DuplicateClaim: Exact duplicate", ShadowFindingCategory.Duplicate)]
    [InlineData("236", "NcciEdits: Column 2 code bundled", ShadowFindingCategory.Bundling)]
    [InlineData("22", "ThirdPartyLiability: Other coverage on file", ShadowFindingCategory.OtherPayer)]
    [InlineData("119", "BenefitCalculation: Visit limit reached", ShadowFindingCategory.BenefitLimit)]
    [InlineData("197", "BenefitCalculation: Prior authorization required but not provided", ShadowFindingCategory.Authorization)]
    [InlineData("242", "NetworkCredentialing: Not in network", ShadowFindingCategory.Network)]
    [InlineData(null, "Pricing: Fee schedule rate applied", ShadowFindingCategory.Pricing)]
    [InlineData(null, "CoordinationOfBenefits: Secondary payer", ShadowFindingCategory.OtherPayer)]
    [InlineData(null, "SomeNewStage: Something else", ShadowFindingCategory.Other)]
    public void AnOverpayment_IsCategorizedByCHOsDenialCode_ThenByStage(string? choDenial, string finding, string expected)
    {
        var result = Decided("X1", ShadowDiscrepancyKind.OutcomeMismatch, "1111111111", -50m,
            choDenial: choDenial, finding: finding);

        Assert.Equal(expected, ShadowFindingCategory.For(result));
    }

    [Fact]
    public void AnUnderpayment_IsCategorizedByTheCoresDenial()
    {
        // The core denied as a duplicate; CHO found no earlier payment and would pay.
        var result = new ShadowAdjudicationResult
        {
            ClaimNumber = "U1",
            Kind = ShadowDiscrepancyKind.OutcomeMismatch,
            CoreOutcome = ShadowOutcome.Denied,
            ChoOutcome = ShadowOutcome.Paid,
            CoreDenialCode = "18",
            CorePaid = 0m,
            ChoPaid = 45m,
            PaidVariance = 45m,
            AbsolutePaidVariance = 45m,
        };

        Assert.Equal(ShadowFindingCategory.Duplicate, ShadowFindingCategory.For(result));
        Assert.Equal("Denied as a duplicate, but CHO found no earlier payment",
            ShadowFindingCategory.Label(ShadowFindingCategory.Duplicate, overpayment: false));
    }

    [Fact]
    public void AnAuthorizationDisagreement_IsItsOwnCategory_InBothDirections()
    {
        var paidWithoutAuth = Decided("A1", ShadowDiscrepancyKind.OutcomeMismatch, "1111111111", -300m,
            choDenial: "197", finding: "BenefitCalculation: Prior authorization required but not provided");
        var deniedWithAuthOnFile = new ShadowAdjudicationResult
        {
            ClaimNumber = "A2",
            Kind = ShadowDiscrepancyKind.OutcomeMismatch,
            CoreOutcome = ShadowOutcome.Denied,
            ChoOutcome = ShadowOutcome.Paid,
            CoreDenialCode = "15",
            PaidVariance = 120m,
            AbsolutePaidVariance = 120m,
        };

        var report = ShadowRunReportBuilder.Build(new ShadowAdjudicationRun(), [paidWithoutAuth, deniedWithAuthOnFile]);

        Assert.Equal("Paid without the authorization the plan's policy requires", Assert.Single(report.OverpaymentsByCategory).Key);
        Assert.Equal("Denied for authorization, but an approved one was on file", Assert.Single(report.UnderpaymentsByCategory).Key);
    }

    [Fact]
    public void EveryCategory_HasALabel_InBothDirections()
    {
        string[] categories =
        [
            ShadowFindingCategory.Pricing, ShadowFindingCategory.Duplicate, ShadowFindingCategory.Bundling,
            ShadowFindingCategory.OtherPayer, ShadowFindingCategory.Authorization, ShadowFindingCategory.BenefitLimit,
            ShadowFindingCategory.Eligibility, ShadowFindingCategory.TimelyFiling, ShadowFindingCategory.Network,
            ShadowFindingCategory.CodeValidity, ShadowFindingCategory.PlanEdit, ShadowFindingCategory.NotCovered,
            ShadowFindingCategory.Benefits, ShadowFindingCategory.Other,
        ];
        var over = categories.Select(c => ShadowFindingCategory.Label(c, overpayment: true)).ToList();
        var under = categories.Select(c => ShadowFindingCategory.Label(c, overpayment: false)).ToList();

        Assert.Equal(categories.Length, over.Distinct().Count());
        Assert.Equal(categories.Length, under.Distinct().Count());
        Assert.DoesNotContain(over.Concat(under), l => l.Contains("Stage", StringComparison.Ordinal));
    }

    [Fact]
    public void TopN_LimitsEveryBreakdown()
    {
        var report = ShadowRunReportBuilder.Build(new ShadowAdjudicationRun(), Results(), topN: 1);

        Assert.Single(report.ByChoStage);
        Assert.Single(report.UndecidedByGap);
        Assert.Equal(ShadowDiscrepancyKind.All.Count, report.ByKind.Count);
    }

    [Fact]
    public void AClaimHeldForProviderScreening_IsAttributedToWhatChangedItsAmounts_NotTheHold()
    {
        var held = Decided("H1", ShadowDiscrepancyKind.AllowedVariance, "1000010045", -4.30m,
            finding: "ProviderIntegrity: Billing provider: Provider verification could not reach a confident determination");
        held.HeldForProviderScreening = true;
        var heldWithAnotherFinding = Decided("H2", ShadowDiscrepancyKind.PaidVariance, "1000010045", -10m,
            finding: "ProviderIntegrity: Billing provider: not screened");
        heldWithAnotherFinding.HeldForProviderScreening = true;
        heldWithAnotherFinding.ChoStageFindings.Add("NcciEdits: Bundled");
        var notHeld = Decided("N1", ShadowDiscrepancyKind.AllowedVariance, "1000010045", -4.30m,
            finding: "ProviderIntegrity: Billing provider: not screened");

        Assert.Equal("Pricing", ShadowRunReportBuilder.DrivingStage(held));
        Assert.Equal("NcciEdits", ShadowRunReportBuilder.DrivingStage(heldWithAnotherFinding));
        Assert.Equal("ProviderIntegrity", ShadowRunReportBuilder.DrivingStage(notHeld));
    }

    [Fact]
    public void TheCsv_HasOneRowPerDifferingLine_AndLeavesOutMatches()
    {
        var csv = ShadowDiscrepancyCsv.Write(Results(), includeUndecided: false);
        var rows = csv.Split("\r\n", StringSplitOptions.RemoveEmptyEntries);

        Assert.Equal(string.Join(",", ShadowDiscrepancyCsv.Header), rows[0]);
        Assert.Equal(4, rows.Length); // header + C2 line 2 + C3 line 1 + C4 claim row
        Assert.Contains(rows, r => r.StartsWith("C2,") && r.Contains(",2,99214,") && r.Contains(",-30.00,"));
        Assert.Contains(rows, r => r.StartsWith("C4,") && r.Contains("OutcomeMismatch") && r.Contains("TimelyFiling: Filed late"));
        Assert.DoesNotContain(rows, r => r.StartsWith("C1,") || r.StartsWith("C5,") || r.StartsWith("C8,"));
    }

    [Fact]
    public void TheCsv_AddsUndecidedClaims_OnRequest_WithoutChoAmounts()
    {
        var rows = ShadowDiscrepancyCsv.Write(Results(), includeUndecided: true)
            .Split("\r\n", StringSplitOptions.RemoveEmptyEntries);

        var c5 = Assert.Single(rows, r => r.StartsWith("C5,"));
        Assert.Contains(",NOCONTRACT,", c5);
        Assert.Contains(",80.00,,60.00,,,", c5);
    }

    [Fact]
    public void AuthorizationDisagreements_AreReportedBothWays_WithTheirDollars()
    {
        var results = Results();
        // The core denied for a missing authorization (197); CHO found the
        // authorization the claim names and would pay.
        results.Add(new ShadowAdjudicationResult
        {
            Id = "r-A1", ClaimNumber = "A1", Kind = ShadowDiscrepancyKind.OutcomeMismatch,
            BillingProviderNpi = "4444444444", PriorAuthorizationNumber = "PA-1",
            CoreOutcome = ShadowOutcome.Denied, ChoOutcome = ShadowOutcome.Paid,
            CoreDenialCode = "197", CorePaid = 0m, ChoPaid = 900m,
            PaidVariance = 900m, AbsolutePaidVariance = 900m,
        });
        // The core paid; CHO denies line 1 for authorization (CARC 15, the
        // number is not valid for this service).
        results.Add(new ShadowAdjudicationResult
        {
            Id = "r-A2", ClaimNumber = "A2", Kind = ShadowDiscrepancyKind.PaidVariance,
            BillingProviderNpi = "4444444444", PriorAuthorizationNumber = "PA-2",
            CoreOutcome = ShadowOutcome.Paid, ChoOutcome = ShadowOutcome.Paid,
            CorePaid = 500m, ChoPaid = 200m, PaidVariance = -300m, AbsolutePaidVariance = 300m,
            Lines =
            [
                new ShadowLineComparison
                {
                    LineNumber = 1, ProcedureCode = "97110", CoreAmountsPresent = true,
                    CorePaid = 300m, ChoPaid = 0m, ChoDenialCode = "15", PriorAuthorizationNumber = "PA-2-L1",
                    Differences = [ShadowLineDifference.Paid, ShadowLineDifference.LineOutcome],
                },
            ],
        });

        var report = ShadowRunReportBuilder.Build(new ShadowAdjudicationRun(), results);

        Assert.Equal(
            [ShadowAuthorizationMismatch.CoreDeniedChoPays, ShadowAuthorizationMismatch.CorePaidChoDenies],
            report.AuthorizationMismatches.Select(r => r.Key));
        Assert.Equal(900m, report.AuthorizationMismatches[0].AbsolutePaidVariance);
        Assert.Equal(["A1"], report.AuthorizationMismatches[0].ExampleClaims);
        Assert.Equal(300m, report.AuthorizationMismatches[1].AbsolutePaidVariance);

        var rows = ShadowDiscrepancyCsv.Write(results, includeUndecided: false)
            .Split("\r\n", StringSplitOptions.RemoveEmptyEntries);
        Assert.EndsWith(",PA-1,\"Core denied for authorization, CHO would pay\",,,,,", Assert.Single(rows, r => r.StartsWith("A1,")));
        Assert.EndsWith(",PA-2-L1,\"Core paid, CHO denies for authorization\",,,,,", Assert.Single(rows, r => r.StartsWith("A2,")));
    }

    [Fact]
    public void AuthorizationFindings_CarryChosEvidence_AndThePolicyVersionBehindThem()
    {
        var results = Results();
        // The core denied for authorization; the claim had no number, and CHO
        // matched an approved authorization by member, date and service.
        results.Add(new ShadowAdjudicationResult
        {
            Id = "r-M1", ClaimNumber = "M1", Kind = ShadowDiscrepancyKind.OutcomeMismatch,
            CoreOutcome = ShadowOutcome.Denied, ChoOutcome = ShadowOutcome.Paid,
            CoreDenialCode = "197", CorePaid = 0m, ChoPaid = 400m, PaidVariance = 400m, AbsolutePaidVariance = 400m,
            PriorAuthorizationEvidence =
            [
                new PriorAuthorizationLineEvidence
                {
                    LineNumber = 1, ProcedureCode = "70551", RequiredBy = PriorAuthorizationRequiredBy.RuleSet,
                    RuleId = "import:imaging", RuleSetVersion = "a1b2c3d4e5f6",
                    PolicySource = "Plan medical policy MP-RAD-014", PolicyVersion = "v4",
                    AuthorizationNumber = "AUTH-9", NumberSource = PriorAuthorizationNumberSource.Matched, MatchCandidates = 2,
                    Outcome = PriorAuthorizationLineOutcome.Valid, CriteriaReference = "InterQual 2026 Imaging",
                },
            ],
        });

        var report = ShadowRunReportBuilder.Build(new ShadowAdjudicationRun(), results);

        Assert.Equal(1, report.AuthorizationsMatchedWithoutNumber.Claims);
        var policy = Assert.Single(report.AuthorizationMismatchesByPolicy);
        Assert.Equal("Plan medical policy MP-RAD-014 v4", policy.Key);
        Assert.Equal(400m, policy.AbsolutePaidVariance);

        var csv = ShadowDiscrepancyCsv.Write(results, includeUndecided: false).Split("\r\n", StringSplitOptions.RemoveEmptyEntries);
        Assert.EndsWith(
            ",AUTH-9,\"Matched by member, date and service (2 candidates)\",PA rule set," +
            "Plan medical policy MP-RAD-014 v4; rule import:imaging; rule set a1b2c3d4e5f6,InterQual 2026 Imaging",
            Assert.Single(csv, r => r.StartsWith("M1,")));
        Assert.EndsWith(",ChoAuthorizationNumber,ChoAuthorizationSource,AuthorizationRequiredBy,MedicalPolicy,AuthorizationCriteria", csv[0]);
    }

    [Fact]
    public void ClaimsWithNoAuthorizationDenial_HaveNoAuthorizationFinding()
    {
        var report = ShadowRunReportBuilder.Build(new ShadowAdjudicationRun(), Results());

        Assert.Empty(report.AuthorizationMismatches);
        Assert.All(Results(), r => Assert.Null(ShadowAuthorizationMismatch.For(r)));
    }

    [Theory]
    [InlineData("=HYPERLINK(\"x\")", "\"'=HYPERLINK(\"\"x\"\")\"")]
    [InlineData("+1", "'+1")]
    [InlineData("@SUM", "'@SUM")]
    [InlineData("-cmd", "'-cmd")]
    [InlineData("-30.00", "-30.00")]
    [InlineData("a,b", "\"a,b\"")]
    [InlineData(null, "")]
    public void CsvFields_AreQuoted_AndFormulasNeutralised(string? value, string expected) =>
        Assert.Equal(expected, ShadowDiscrepancyCsv.Escape(value));

    [Fact]
    public async Task TheEndpoints_Are404_ForAnotherTenantsOrUnknownRun()
    {
        var store = Substitute.For<IShadowAdjudicationRepository>();
        var controller = Controller(store);

        Assert.IsType<NotFoundResult>((await controller.Report("missing")).Result);
        Assert.IsType<NotFoundResult>(await controller.DiscrepanciesCsv("missing"));
        await store.DidNotReceiveWithAnyArgs().ListResultsAsync(default!, default!, default, default, default);
    }

    [Fact]
    public async Task TheCsvEndpoint_ReturnsAFileNamedForTheRun()
    {
        var store = Substitute.For<IShadowAdjudicationRepository>();
        store.GetRunAsync("tenant-1", "run-1", Arg.Any<CancellationToken>())
            .Returns(new ShadowAdjudicationRun { Id = "run-1", TenantId = "tenant-1" });
        store.ListResultsAsync("tenant-1", "run-1", null, Arg.Any<int>(), Arg.Any<CancellationToken>())
            .Returns(Results());

        var file = Assert.IsType<FileContentResult>(await Controller(store).DiscrepanciesCsv("run-1"));

        Assert.Equal("shadow-adjudication-run-1.csv", file.FileDownloadName);
        Assert.StartsWith("text/csv", file.ContentType);
        Assert.StartsWith("ClaimNumber,", System.Text.Encoding.UTF8.GetString(file.FileContents));
    }

    private static ShadowAdjudicationController Controller(IShadowAdjudicationRepository store)
    {
        var controller = new ShadowAdjudicationController(
            Substitute.For<IShadowAdjudicationService>(), store,
            new ShadowAdjudicationTenants(Microsoft.Extensions.Options.Options.Create(new ShadowAdjudicationOptions()),
                new InMemoryShadowAdjudicationTenantSettingsRepository()),
            Substitute.For<ICurrentActor>());
        var http = new DefaultHttpContext();
        http.Items["TenantId"] = "tenant-1";
        controller.ControllerContext = new ControllerContext { HttpContext = http };
        return controller;
    }

    /// <summary>
    /// C1 match; C2 paid less by CHO on line 2 (benefits); C3 priced higher by CHO;
    /// C4 CHO denies (timely filing); C5/C6 undecided NOCONTRACT; C7 member not loaded;
    /// C8 not comparable.
    /// </summary>
    private static List<ShadowAdjudicationResult> Results() =>
    [
        Decided("C1", ShadowDiscrepancyKind.Match, "1111111111", 0m),
        Decided("C2", ShadowDiscrepancyKind.PaidVariance, "1111111111", -30m, line: new ShadowLineComparison
        {
            LineNumber = 2, ProcedureCode = "99214", Charge = 150m, CoreAmountsPresent = true,
            CoreAllowed = 100m, ChoAllowed = 100m, CorePaid = 80m, ChoPaid = 50m,
            Differences = [ShadowLineDifference.Paid],
        }),
        Decided("C3", ShadowDiscrepancyKind.AllowedVariance, "2222222222", 15m, line: new ShadowLineComparison
        {
            LineNumber = 1, ProcedureCode = "99213", Charge = 120m, CoreAmountsPresent = true,
            CoreAllowed = 80m, ChoAllowed = 100m, CorePaid = 60m, ChoPaid = 75m,
            Differences = [ShadowLineDifference.Allowed, ShadowLineDifference.Paid],
        }),
        Decided("C4", ShadowDiscrepancyKind.OutcomeMismatch, "2222222222", -60m, choDenial: "29",
            finding: "TimelyFiling: Filed late"),
        Undecided("C5", "NOCONTRACT", 60m),
        Undecided("C6", "NOCONTRACT", 80m),
        Undecided("C7", "MEMBERNOTLOADED", 300m),
        new() { Id = "r8", ClaimNumber = "C8", Kind = ShadowDiscrepancyKind.NotComparable },
    ];

    private static ShadowAdjudicationResult Decided(
        string claim, string kind, string npi, decimal variance,
        ShadowLineComparison? line = null, string? choDenial = null, string? finding = null) => new()
    {
        Id = "r-" + claim,
        ClaimNumber = claim,
        Kind = kind,
        BillingProviderNpi = npi,
        CoreOutcome = ShadowOutcome.Paid,
        ChoOutcome = choDenial is null ? ShadowOutcome.Paid : ShadowOutcome.Denied,
        CoreAllowed = 80m,
        CorePaid = 60m,
        ChoAllowed = 80m,
        ChoPaid = 60m + variance,
        PaidVariance = variance,
        AbsolutePaidVariance = Math.Abs(variance),
        ChoDenialCode = choDenial,
        ChoStageFindings = finding is null ? [] : [finding],
        Lines = line is null ? [] : [line],
    };

    private static ShadowAdjudicationResult Undecided(string claim, string gap, decimal corePaid) => new()
    {
        Id = "r-" + claim,
        ClaimNumber = claim,
        Kind = ShadowDiscrepancyKind.ChoUndecided,
        BillingProviderNpi = "3333333333",
        CoreOutcome = ShadowOutcome.Paid,
        ChoOutcome = ShadowOutcome.Pended,
        CoreAllowed = 80m,
        CorePaid = corePaid,
        ChoPendCode = gap,
    };
}
