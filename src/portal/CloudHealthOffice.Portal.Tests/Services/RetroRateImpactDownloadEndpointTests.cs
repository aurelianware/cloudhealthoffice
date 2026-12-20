using CloudHealthOffice.Portal.Infrastructure;
using CloudHealthOffice.Portal.Services;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Http.HttpResults;

namespace CloudHealthOffice.Portal.Tests.Services;

/// <summary>GET /retro-rate/impact-runs/{id}/claims.csv: the claim list a plan hands to its core's mass adjustment.</summary>
public class RetroRateImpactDownloadEndpointTests
{
    private readonly Mock<IRetroRateService> _retro = new();

    [Fact]
    public async Task Returns_the_claim_list_as_a_csv_file_that_is_not_cached()
    {
        var bytes = "claim_number,net\nTXC-1,3.50\n"u8.ToArray();
        _retro.Setup(r => r.GetImpactClaimsCsvAsync("imp-1")).ReturnsAsync(bytes);
        var http = new DefaultHttpContext();

        var result = await RetroRateImpactDownloadEndpoint.HandleAsync("imp-1", http, _retro.Object);

        var file = result.Should().BeOfType<FileContentHttpResult>().Subject;
        file.ContentType.Should().Be("text/csv; charset=utf-8");
        file.FileDownloadName.Should().Be("rate-change-impact-imp-1.csv");
        file.FileContents.ToArray().Should().Equal(bytes);
        http.Response.Headers["Cache-Control"].ToString().Should().Be("no-store");
        http.Response.Headers["X-Content-Type-Options"].ToString().Should().Be("nosniff");
    }

    [Theory]
    [InlineData("../secrets")]
    [InlineData("imp 1")]
    [InlineData("")]
    public async Task A_run_id_that_is_not_an_id_is_not_found_and_never_reaches_the_service(string runId)
    {
        var result = await RetroRateImpactDownloadEndpoint.HandleAsync(runId, new DefaultHttpContext(), _retro.Object);

        result.Should().BeOfType<NotFound>();
        _retro.Verify(r => r.GetImpactClaimsCsvAsync(It.IsAny<string>()), Times.Never);
    }

    [Fact]
    public async Task A_run_the_user_cannot_read_is_not_found()
    {
        _retro.Setup(r => r.GetImpactClaimsCsvAsync("imp-1")).ReturnsAsync((byte[]?)null);

        (await RetroRateImpactDownloadEndpoint.HandleAsync("imp-1", new DefaultHttpContext(), _retro.Object))
            .Should().BeOfType<NotFound>();
    }

    [Fact]
    public async Task An_unreachable_claims_service_is_a_503()
    {
        _retro.Setup(r => r.GetImpactClaimsCsvAsync("imp-1"))
            .ThrowsAsync(new ServiceUnavailableException("Claims Service", new HttpRequestException("down")));

        var result = await RetroRateImpactDownloadEndpoint.HandleAsync("imp-1", new DefaultHttpContext(), _retro.Object);

        result.Should().BeOfType<StatusCodeHttpResult>().Which.StatusCode.Should().Be(StatusCodes.Status503ServiceUnavailable);
    }
}
