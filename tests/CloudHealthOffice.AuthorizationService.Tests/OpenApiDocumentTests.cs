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

    [Fact]
    public async Task SwaggerDocument_RequiresBearer_ExceptOnAnonymousOperations()
    {
        using var document = await ReadDocument();

        // No document-wide requirement: each operation says what it needs.
        Assert.False(document.RootElement.TryGetProperty("security", out _));

        var anonymous = new List<string>();
        foreach (var (method, path, operation) in Operations(document))
        {
            if (RequiresBearer(operation))
                continue;
            anonymous.Add($"{method} {path}");
        }

        // The backend status check is the one [AllowAnonymous] action here
        // (BackendStatus_StaysAnonymous). Anything else showing up unsecured
        // is a new anonymous endpoint and needs a reviewed reason.
        Assert.Equal(["GET /api/Authorizations/backend-status"], anonymous);
    }

    [Fact]
    public async Task SecuredGetOperations_RefuseAnUnauthenticatedCall()
    {
        // What Schemathesis' ignored_auth check does in the open security
        // testing run, here for every GET with no path parameter: an operation
        // the document says needs a token must answer 401 without one.
        using var document = await ReadDocument();
        using var client = _factory.CreateClient();
        var checkedCount = 0;

        foreach (var (method, path, operation) in Operations(document))
        {
            if (method != "GET" || path.Contains('{') || !RequiresBearer(operation))
                continue;
            using var response = await client.GetAsync(path);
            Assert.True(response.StatusCode == HttpStatusCode.Unauthorized,
                $"GET {path} answered {(int)response.StatusCode} without a token.");
            checkedCount++;
        }

        Assert.True(checkedCount > 0);
    }

    private async Task<JsonDocument> ReadDocument()
    {
        using var client = _factory.CreateClient();
        var body = await client.GetStringAsync("/swagger/v1/swagger.json");
        return JsonDocument.Parse(body);
    }

    private static IEnumerable<(string Method, string Path, JsonElement Operation)> Operations(JsonDocument document)
    {
        foreach (var path in document.RootElement.GetProperty("paths").EnumerateObject())
        {
            foreach (var operation in path.Value.EnumerateObject())
            {
                if (operation.Name is "parameters" or "summary" or "description" or "servers")
                    continue;
                yield return (operation.Name.ToUpperInvariant(), path.Name, operation.Value);
            }
        }
    }

    private static bool RequiresBearer(JsonElement operation) =>
        operation.TryGetProperty("security", out var security)
        && security.EnumerateArray().Any(requirement => requirement.TryGetProperty("Bearer", out _));
}
