using System.Text.Json;

namespace CloudHealthOffice.Portal.Services;

/// <summary>
/// Wire shapes returned by appeals-service (<c>Appeal</c> and
/// <c>AppealListResponse</c> in appeals-service) and their mapping to the
/// portal's view models. The service returns <c>{ "items": [...] }</c> for
/// list endpoints and serializes enums either as names or as numbers, so the
/// enum-valued fields are read as <see cref="JsonElement"/>.
/// </summary>
internal sealed class AppealListWire
{
    public List<AppealWire> Items { get; set; } = new();
}

internal sealed class AppealWire
{
    public string Id { get; set; } = string.Empty;
    public string AppealNumber { get; set; } = string.Empty;
    public string ClaimId { get; set; } = string.Empty;
    public string ClaimNumber { get; set; } = string.Empty;
    public string MemberId { get; set; } = string.Empty;
    public string PatientName { get; set; } = string.Empty;
    public string? DenialReasonCode { get; set; }
    public string? DenialReason { get; set; }
    public string? GrievanceCategory { get; set; }
    public JsonElement AppealType { get; set; }
    public JsonElement Status { get; set; }
    public string AppealReason { get; set; } = string.Empty;
    public bool IsUrgent { get; set; }
    public DateTime SubmittedDate { get; set; }
    public DateTime? TargetResponseDate { get; set; }
    public DateTime? DecisionDate { get; set; }
    public string? AssignedReviewerId { get; set; }
    public bool IsOverdue { get; set; }
    public AppealDecisionWire? Decision { get; set; }
    public List<AppealNoteWire> Notes { get; set; } = new();
    public List<AppealAttachmentWire> Attachments { get; set; } = new();
}

internal sealed class AppealDecisionWire
{
    public JsonElement DecisionType { get; set; }
    public string? DecisionReason { get; set; }
    public string? DecisionMaker { get; set; }
    public DateTime DecisionDate { get; set; }
}

internal sealed class AppealNoteWire
{
    public DateTime CreatedAt { get; set; }
    public string CreatedBy { get; set; } = string.Empty;
    public string NoteText { get; set; } = string.Empty;
}

internal sealed class AppealAttachmentWire
{
    public string AttachmentId { get; set; } = string.Empty;
    public string? FileName { get; set; }
    public string? AttachmentTypeDescription { get; set; }
    public string AttachmentTypeCode { get; set; } = string.Empty;
    public DateTime UploadedAt { get; set; }
}

/// <summary><c>GET /api/appeals/{id}/history</c>: the case's append-only event log.</summary>
internal sealed class AppealHistoryWire
{
    public List<AppealEventWire> Items { get; set; } = new();
}

internal sealed class AppealEventWire
{
    public JsonElement EventType { get; set; }
    public JsonElement FromStatus { get; set; }
    public JsonElement ToStatus { get; set; }
    public string ActorId { get; set; } = string.Empty;
    public DateTime OccurredAt { get; set; }
}

internal static class AppealWireMapper
{
    // Mirrors the appeals-service enums (1-based).
    private static readonly string[] AppealTypes = { "", "Reconsideration", "PeerReview", "ExternalReview", "Grievance" };
    private static readonly string[] Statuses = { "", "Draft", "Submitted", "InReview", "PendingInfo", "Closed" };
    private static readonly string[] DecisionTypes = { "", "Approved", "Denied", "PartialApproval" };
    private static readonly string[] EventTypes =
    {
        "", "AppealCreated", "AppealStatusChanged", "AppealClosed", "AppealNoteAdded", "AppealAttachmentAdded",
        "AppealAttachmentAcknowledged", "AppealOverdueObserved", "AppealAssigned", "AppealStatusMigrated",
        "AppealDeadlineExtended", "AppealNoticeSent"
    };

    internal const string Grievance = "Grievance";

    internal static string EnumText(JsonElement value, string[] names)
    {
        return value.ValueKind switch
        {
            JsonValueKind.String => value.GetString() ?? string.Empty,
            JsonValueKind.Number when value.TryGetInt32(out var n) && n > 0 && n < names.Length => names[n],
            JsonValueKind.Number => value.GetRawText(),
            _ => string.Empty
        };
    }

    internal static AppealSummary ToSummary(AppealWire a, DateTime nowUtc)
    {
        var status = EnumText(a.Status, Statuses);
        var due = a.TargetResponseDate ?? a.SubmittedDate;
        return new AppealSummary
        {
            Id = a.Id,
            AppealId = string.IsNullOrEmpty(a.AppealNumber) ? a.Id : a.AppealNumber,
            MemberId = a.MemberId,
            MemberName = a.PatientName,
            AppealType = EnumText(a.AppealType, AppealTypes),
            OriginalDecisionId = string.IsNullOrEmpty(a.ClaimNumber) ? a.ClaimId : a.ClaimNumber,
            // A grievance is a complaint, not a challenge to a decision: it has no denial to show.
            OriginalDecision = EnumText(a.AppealType, AppealTypes) == Grievance ? string.Empty : "Denied",
            OriginalDenialReason = JoinNonEmpty(a.DenialReasonCode, a.DenialReason),
            Status = status,
            IsExpedited = a.IsUrgent,
            FiledDate = a.SubmittedDate,
            DueDate = due,
            DaysRemaining = a.TargetResponseDate is null ? 0 : (int)Math.Ceiling((due - nowUtc).TotalDays),
            AssignedReviewer = a.AssignedReviewerId ?? "Unassigned",
            ComplianceStatus = Compliance(a, status, due, nowUtc)
        };
    }

    /// <param name="history">
    /// The case's event log, when it could be read. With it the timeline shows
    /// each recorded step and who took it; without it, the filing date and the
    /// notes only.
    /// </param>
    internal static AppealDetails ToDetails(AppealWire a, DateTime nowUtc, IReadOnlyList<AppealEventWire>? history = null)
    {
        var s = ToSummary(a, nowUtc);
        var details = new AppealDetails
        {
            AppealId = s.AppealId,
            RecordId = s.Id,
            MemberName = s.MemberName,
            MemberId = s.MemberId,
            AppealType = s.AppealType,
            OriginalDecisionId = s.OriginalDecisionId,
            OriginalDecision = s.OriginalDecision,
            OriginalDenialReason = s.OriginalDenialReason,
            AppealReason = a.AppealReason,
            GrievanceCategory = a.GrievanceCategory ?? string.Empty,
            Status = s.Status,
            IsExpedited = s.IsExpedited,
            FiledDate = s.FiledDate,
            DueDate = s.DueDate,
            DaysRemaining = s.DaysRemaining,
            AssignedReviewer = s.AssignedReviewer,
            ComplianceStatus = s.ComplianceStatus,
            FinalDecision = a.Decision is null ? string.Empty : EnumText(a.Decision.DecisionType, DecisionTypes),
            FinalDecisionNotes = a.Decision?.DecisionReason ?? string.Empty,
            DecisionDate = a.DecisionDate ?? a.Decision?.DecisionDate,
            Documents = a.Attachments.Select(att => new AppealDocument
            {
                DocumentId = att.AttachmentId,
                DocumentName = att.FileName ?? att.AttachmentTypeDescription ?? att.AttachmentTypeCode,
                DocumentType = att.AttachmentTypeDescription ?? att.AttachmentTypeCode,
                UploadedDate = att.UploadedAt,
                UploadedBy = string.Empty
            }).ToList(),
            Timeline = a.Notes
                .OrderBy(n => n.CreatedAt)
                .Select(n => new AppealTimelineEvent
                {
                    EventDate = n.CreatedAt,
                    EventType = "Note",
                    Description = n.NoteText,
                    PerformedBy = n.CreatedBy
                }).ToList()
        };
        var steps = (history ?? []).Select(e => Describe(e, s.AppealType == Grievance)).OfType<AppealTimelineEvent>().ToList();
        if (steps.Count == 0)
        {
            // No event log to read: the filing date is the one step known for certain.
            steps.Add(new AppealTimelineEvent
            {
                EventDate = a.SubmittedDate,
                EventType = "Filed",
                Description = s.AppealType == Grievance ? "Grievance submitted" : "Appeal submitted",
                PerformedBy = string.Empty
            });
        }
        details.Timeline = steps.Concat(details.Timeline).OrderBy(t => t.EventDate).ToList();
        return details;
    }

    /// <summary>
    /// One event-log row as a timeline step, or <c>null</c> for a row the
    /// timeline already shows another way (a note appears with its text) or
    /// that says nothing a reader needs (a bookkeeping migration).
    /// </summary>
    internal static AppealTimelineEvent? Describe(AppealEventWire e, bool grievance)
    {
        var noun = grievance ? "Grievance" : "Appeal";
        var to = EnumText(e.ToStatus, Statuses);
        var (type, text) = EnumText(e.EventType, EventTypes) switch
        {
            "AppealCreated" => ("Filed", $"{noun} opened"),
            "AppealStatusChanged" => to switch
            {
                "Submitted" => ("Filed", $"{noun} submitted"),
                "InReview" => ("Assigned", "Review started"),
                "PendingInfo" => ("Escalated", "Waiting on information"),
                "Closed" => ("Decision", $"{noun} closed"),
                "" => ("Note", "Status changed"),
                _ => ("Note", $"Status changed to {to}"),
            },
            "AppealClosed" => ("Decision", $"{noun} closed"),
            "AppealAttachmentAdded" => ("Note", "Document added"),
            "AppealAttachmentAcknowledged" => ("Acknowledged", "Document acknowledged"),
            "AppealOverdueObserved" => ("Escalated", "Deadline passed without a decision"),
            "AppealAssigned" => ("Assigned", "Reviewer assigned"),
            "AppealDeadlineExtended" => ("Escalated", "Deadline extended"),
            "AppealNoticeSent" => ("Notified", "Notice sent to the member"),
            _ => (string.Empty, string.Empty),
        };
        return text.Length == 0 ? null : new AppealTimelineEvent
        {
            EventDate = e.OccurredAt, EventType = type, Description = text, PerformedBy = e.ActorId
        };
    }

    private static string Compliance(AppealWire a, string status, DateTime due, DateTime nowUtc)
    {
        if (string.Equals(status, "Closed", StringComparison.OrdinalIgnoreCase)) return "Closed";
        if (a.IsOverdue) return "Overdue";
        if (a.TargetResponseDate is null) return "No deadline set";
        return (due - nowUtc).TotalDays <= 3 ? "At risk" : "On track";
    }

    private static string JoinNonEmpty(params string?[] parts) =>
        string.Join(" — ", parts.Where(p => !string.IsNullOrWhiteSpace(p)));
}
