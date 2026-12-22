namespace CloudHealthOffice.Portal.Services;

/// <summary>
/// Whether an examiner's decision agreed with the AI claims examiner's
/// recommendation: the value the portal sends as <c>aiExaminerAgreement</c>
/// when it resolves a pended claim (Accepted or Overridden; null without a
/// recommendation).
///
/// The AI rules on one NCCI pair edit (the first NE001 pair edit on the
/// claim; see ExaminerOrchestrator.SelectAddressableEdit). Its Deny means
/// "the bundling stands" and its Approve means "override the edit", not a
/// disposition of the whole claim. So when the examiner decides edit by edit,
/// agreement is read from what they did to that edit: upholding it agrees
/// with Deny, overriding it agrees with Approve. Comparing the whole-claim
/// disposition instead would record Overridden whenever an examiner upholds
/// the bundling and the rest of the claim pays (it resolves as Approved).
/// RequestInfo and EscalateToHuman have no matching portal action, so any
/// decision on them is recorded as Overridden.
/// </summary>
public static class AiExaminerAgreement
{
    public const string Accepted = "Accepted";
    public const string Overridden = "Overridden";

    /// <param name="aiDisposition">The AI's recommended disposition (Approve, Deny, RequestInfo, EscalateToHuman).</param>
    /// <param name="examinerDisposition">The whole-claim disposition sent (Approved or Denied).</param>
    /// <param name="review">The edit-by-edit review sent with it, if any.</param>
    public static string? For(string? aiDisposition, string examinerDisposition, EditReviewDraft? review = null)
    {
        if (string.IsNullOrWhiteSpace(aiDisposition)) return null;

        var aiEdit = review is null ? null : ExaminedEdit(review);
        if (review is not null && aiEdit is not null)
        {
            var overridden = review.IsOverridden(aiEdit);
            return aiDisposition.Trim().ToLowerInvariant() switch
            {
                "approve" => overridden ? Accepted : Overridden,
                "deny" => overridden ? Overridden : Accepted,
                _ => Overridden,
            };
        }

        var expected = aiDisposition.Trim().ToLowerInvariant() switch
        {
            "approve" => "Approved",
            "deny" => "Denied",
            _ => aiDisposition,
        };
        return string.Equals(expected, examinerDisposition, StringComparison.OrdinalIgnoreCase)
            ? Accepted
            : Overridden;
    }

    /// <summary>The edit the AI examined: the first NCCI pair edit (NE001), as the examiner service picks it.</summary>
    public static ClaimEditItem? ExaminedEdit(EditReviewDraft review) => review.Edits.FirstOrDefault(e =>
        string.Equals(e.EditType, "NcciPair", StringComparison.OrdinalIgnoreCase)
        && string.Equals(e.RuleId, "NE001", StringComparison.OrdinalIgnoreCase));
}
