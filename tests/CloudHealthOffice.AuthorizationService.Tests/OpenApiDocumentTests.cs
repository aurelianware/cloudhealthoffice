using System.Net;
using System.Text.Json;

namespace CloudHealthOffice.AuthorizationService.Tests;

/// <summary>
/// The service's OpenAPI document builds in Development. The open security
/// testing scans (docs/security/open-security-testing.md) read it to drive
/// OWASP ZAP and Schemathesis; a document that fails to build left this
/// service unscanned.
/// </summary>
public class OpenApiDocumentTests : IClassFixture<AuthorizationApiFactory>
{
    private readonly AuthorizationApiFactory _factory;

    public OpenApiDocumentTests(AuthorizationApiFactory factory) => _factory = factory;

    [Fact]
    public async Task SwaggerDocument_Builds()
    {
        using var client = _factory.CreateClient();

        using var response = await client.GetAsync("/swagger/v1/swagger.json");
        var body = await response.Content.ReadAsStringAsync();

        Assert.True(response.StatusCode == HttpStatusCode.OK, $"HTTP {(int)response.StatusCode}: {body[..Math.Min(body.Length, 2000)]}");
        using var document = JsonDocument.Parse(body);
        Assert.True(document.RootElement.GetProperty("paths").EnumerateObject().Any());
    }
}
