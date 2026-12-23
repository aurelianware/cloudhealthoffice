using FhirService.Controllers;
using FhirService.Models;
using FhirService.Services;
using FluentAssertions;
using Hl7.Fhir.Model;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Microsoft.Extensions.Logging.Abstractions;
using Moq;

namespace CloudHealthOffice.FhirService.Tests.Controllers;

public class BulkExportControllerTests
{
    private static BulkExportController Controller(IBulkExportService? service = null)
    {
        var http = new DefaultHttpContext();
        http.Items["TenantId"] = "tenant-a";
        http.User = new System.Security.Claims.ClaimsPrincipal(new System.Security.Claims.ClaimsIdentity(
            [new System.Security.Claims.Claim("sub", "prov-1")], "test"));
        http.Request.Scheme = "https";
        http.Request.Host = new HostString("test.example.com");
        http.Request.Headers["Prefer"] = "respond-async";
        return new BulkExportController(service ?? new BulkExportService(), NullLogger<BulkExportController>.Instance)
        {
            ControllerContext = new ControllerContext { HttpContext = http },
        };
    }

    [Theory]
    [InlineData("system")]
    [InlineData("patient")]
    [InlineData("group")]
    public async Task DefaultService_Returns501OutcomeWithoutJobLocationOrManifest(string level)
    {
        var controller = Controller();
        var result = level switch
        {
            "group" => await controller.GroupExport("group-1", null, null, null, null, null, default),
            "patient" => await controller.PatientExport(null, null, null, null, null, default),
            _ => await controller.SystemExport("Patient,Coverage", null, null, null, null, default),
        };

        var obj = result.Should().BeOfType<ObjectResult>().Subject;
        obj.StatusCode.Should().Be(501);
        obj.ContentTypes.Should().Contain("application/fhir+json");
        var outcome = obj.Value.Should().BeOfType<OperationOutcome>().Subject;
        outcome.Issue.Single().Code.Should().Be(OperationOutcome.IssueType.NotSupported);
        controller.Response.Headers.Should().NotContainKey("Content-Location");
        controller.Response.Headers.Should().NotContainKey("X-Progress");
    }

    [Fact]
    public async Task MissingPreferHeader_Remains400()
    {
        var controller = Controller();
        controller.Request.Headers.Remove("Prefer");
        (await controller.SystemExport(null, null, null, null, null, default)).Should().BeOfType<ObjectResult>()
            .Which.StatusCode.Should().Be(400);
    }

    [Fact]
    public async Task NoDefaultJobsCanBePolledOrCancelled()
    {
        var controller = Controller();
        ShouldBeFhirNotFound(await controller.ExportStatus("unknown", default));
        ShouldBeFhirNotFound(await controller.CancelExport("unknown", default));
    }

    [Fact]
    public async Task ACancelledJobTheWorkerAlreadyPurged_StillPollsAs404WithAnOperationOutcome()
    {
        // The worker purges a cancelled job on its next pass, after which the
        // service no longer returns it. Inferno's Bulk Data cancel test polls
        // after its DELETE and requires an OperationOutcome either way.
        var service = new Mock<IBulkExportService>();
        service.Setup(s => s.GetJobStatusAsync("purged", "tenant-a", default)).ReturnsAsync((BulkExportJob?)null);

        ShouldBeFhirNotFound(await Controller(service.Object).ExportStatus("purged", default));
    }

    private static void ShouldBeFhirNotFound(IActionResult result)
    {
        var obj = result.Should().BeOfType<ObjectResult>().Subject;
        obj.StatusCode.Should().Be(404);
        obj.Value.Should().BeOfType<OperationOutcome>()
            .Which.Issue.Should().ContainSingle(i => i.Code == OperationOutcome.IssueType.NotFound);
    }

    [Fact]
    public async Task AnImplementedBackend_CanStillAcceptAndReturnARealManifest()
    {
        var service = new Mock<IBulkExportService>();
        var job = new BulkExportJob { JobId = "real-job", Status = BulkExportStatus.Complete, RequestedBy = "prov-1",
            Manifest = new BulkExportManifest { Output = new() { new BulkExportOutput {
                Type = "Patient", Url = "https://test.example.com/authorized/patients.ndjson", Count = 1 } } } };
        service.Setup(s => s.InitiateExportAsync(It.IsAny<BulkExportRequest>(), "tenant-a", default)).ReturnsAsync(job);
        service.Setup(s => s.GetJobStatusAsync("real-job", "tenant-a", default)).ReturnsAsync(job);
        var controller = Controller(service.Object);

        (await controller.PatientExport(null, null, null, null, null, default)).Should().BeOfType<StatusCodeResult>()
            .Which.StatusCode.Should().Be(202);
        controller.Response.Headers["Content-Location"].ToString().Should().EndWith("/$export-status/real-job");
        (await controller.ExportStatus("real-job", default)).Should().BeOfType<OkObjectResult>().Which.Value.Should().BeSameAs(job.Manifest);
    }

    [Fact]
    public async Task CancelledJobs_DoNotPollAsInProgressForever()
    {
        var service = new Mock<IBulkExportService>();
        service.Setup(s => s.GetJobStatusAsync("cancelled", "tenant-a", default)).ReturnsAsync(
            new BulkExportJob { JobId = "cancelled", Status = BulkExportStatus.Cancelled, RequestedBy = "prov-1" });
        // Bulk Data 2.0: after a DELETE the status URL is 404 with an OperationOutcome.
        var result = (await Controller(service.Object).ExportStatus("cancelled", default))
            .Should().BeOfType<ObjectResult>().Subject;
        result.StatusCode.Should().Be(404);
        result.Value.Should().BeOfType<OperationOutcome>();
    }

    [Fact]
    public async Task AJobAnotherCallerStarted_IsNotFound_AndNotCancelled()
    {
        var service = new Mock<IBulkExportService>();
        service.Setup(s => s.GetJobStatusAsync("theirs", "tenant-a", default)).ReturnsAsync(
            new BulkExportJob { JobId = "theirs", Status = BulkExportStatus.Complete, RequestedBy = "prov-2" });
        var controller = Controller(service.Object);

        ShouldBeFhirNotFound(await controller.ExportStatus("theirs", default));
        ShouldBeFhirNotFound(await controller.CancelExport("theirs", default));
        ShouldBeFhirNotFound(await controller.ExportFile("theirs", "Patient-1.ndjson", default));
        service.Verify(s => s.CancelJobAsync(It.IsAny<string>(), It.IsAny<string>(), It.IsAny<CancellationToken>()), Times.Never);
        service.Verify(s => s.OpenFileAsync(It.IsAny<string>(), It.IsAny<string>(), It.IsAny<string>(), It.IsAny<CancellationToken>()), Times.Never);
    }

    [Fact]
    public async Task ACompletedJobWithoutAStoredManifest_IsListedFromItsFiles()
    {
        var service = new Mock<IBulkExportService>();
        var expires = new DateTimeOffset(2026, 10, 29, 12, 0, 0, TimeSpan.Zero);
        service.Setup(s => s.GetJobStatusAsync("j1", "tenant-a", default)).ReturnsAsync(new BulkExportJob
        {
            JobId = "j1", Status = BulkExportStatus.Complete, RequestedBy = "prov-1", ExpiresAt = expires,
            Request = "https://test.example.com/fhir/r4/Group/prov-1/$export",
            Files = [new BulkExportFile { Type = "Patient", Name = "Patient-1.ndjson", Count = 3 }],
        });
        var controller = Controller(service.Object);

        var manifest = (await controller.ExportStatus("j1", default)).Should().BeOfType<OkObjectResult>()
            .Which.Value.Should().BeOfType<BulkExportManifest>().Subject;
        manifest.RequiresAccessToken.Should().BeTrue();
        manifest.Output.Single().Url.Should().Be("https://test.example.com/fhir/r4/$export-file/j1/Patient-1.ndjson");
        manifest.Output.Single().Count.Should().Be(3);
        controller.Response.Headers["Expires"].ToString().Should().Be(expires.ToString("R"));
    }
}
