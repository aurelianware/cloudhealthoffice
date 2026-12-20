using System.Text.RegularExpressions;
using CloudHealthOffice.Portal.Services;

namespace CloudHealthOffice.Portal.Infrastructure;

/// <summary>
/// The claim list of a rate change impact run as a CSV download: what a plan
/// hands to its core system's mass adjustment when the claims were paid
/// there. The portal fetches it from claims-service as the signed-in user
/// (claims:adjust), so the browser never calls the service itself.
/// </summary>
public static class RetroRateImpactDownloadEndpoint
{
    public const string Route = "/retro-rate/impact-runs/{runId}/claims.csv";

    private static readonly Regex RunIdFormat = new(
        "^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$", RegexOptions.CultureInvariant, TimeSpan.FromMilliseconds(100));

    public static bool IsValidRunId(string? runId) => !string.IsNullOrEmpty(runId) && RunIdFormat.IsMatch(runId);

    public static string PathFor(string runId) => $"/retro-rate/impact-runs/{Uri.EscapeDataString(runId)}/claims.csv";

    public static RouteHandlerBuilder MapRetroRateImpactDownload(this IEndpointRouteBuilder endpoints)
        => endpoints.MapGet(Route, HandleAsync).RequireAuthorization().WithName("RetroRateImpactDownload");

    public static async Task<IResult> HandleAsync(string runId, HttpContext http, IRetroRateService retroRate)
    {
        if (!IsValidRunId(runId))
            return Results.NotFound();

        byte[]? csv;
        try
        {
            csv = await retroRate.GetImpactClaimsCsvAsync(runId);
        }
        catch (ServiceUnavailableException)
        {
            return Results.StatusCode(StatusCodes.Status503ServiceUnavailable);
        }

        if (csv is null)
            return Results.NotFound();

        http.Response.Headers["X-Content-Type-Options"] = "nosniff";
        http.Response.Headers["Cache-Control"] = "no-store";
        return Results.File(csv, "text/csv; charset=utf-8", $"rate-change-impact-{runId}.csv");
    }
}
