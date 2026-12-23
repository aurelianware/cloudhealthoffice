using Microsoft.AspNetCore.Authorization;
using Microsoft.OpenApi.Models;
using Swashbuckle.AspNetCore.SwaggerGen;

namespace CloudHealthOffice.Infrastructure.Extensions;

/// <summary>
/// Puts the bearer-token requirement on each OpenAPI operation that needs a
/// caller, and leaves it off operations marked <c>[AllowAnonymous]</c>.
/// </summary>
/// <remarks>
/// A document-wide <c>AddSecurityRequirement</c> claims every operation needs a
/// token, including the few that are anonymous by design. The open security
/// testing fuzz suite (docs/security/open-security-testing.md) reads that claim:
/// Schemathesis' <c>ignored_auth</c> check retries each secured operation
/// without credentials and reports any 2xx answer. A document that says what the
/// service actually enforces keeps that check pointed at real gaps.
/// Register with <c>c.OperationFilter&lt;ChoBearerSecurityRequirementFilter&gt;()</c>
/// after <c>c.AddSecurityDefinition(ChoBearerSecurityRequirementFilter.SchemeId, ...)</c>.
/// </remarks>
public sealed class ChoBearerSecurityRequirementFilter : IOperationFilter
{
    /// <summary>The security scheme id the requirement references.</summary>
    public const string SchemeId = "Bearer";

    public void Apply(OpenApiOperation operation, OperationFilterContext context)
    {
        if (IsAnonymous(context))
        {
            operation.Security = new List<OpenApiSecurityRequirement>();
            return;
        }

        operation.Security ??= new List<OpenApiSecurityRequirement>();
        operation.Security.Add(new OpenApiSecurityRequirement
        {
            {
                new OpenApiSecurityScheme
                {
                    Reference = new OpenApiReference { Type = ReferenceType.SecurityScheme, Id = SchemeId },
                },
                Array.Empty<string>()
            },
        });
    }

    private static bool IsAnonymous(OperationFilterContext context)
    {
        // Same test the authorization middleware makes: any IAllowAnonymous on
        // the endpoint (controller or action) lets an unauthenticated call through.
        var metadata = context.ApiDescription.ActionDescriptor.EndpointMetadata;
        return metadata is not null && metadata.OfType<IAllowAnonymous>().Any();
    }
}
