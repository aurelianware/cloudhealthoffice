using System.Collections.Concurrent;

namespace CloudHealthOffice.Infrastructure.Extensions;

/// <summary>
/// OpenAPI schema ids that survive two types with the same name.
/// </summary>
/// <remarks>
/// Swashbuckle names a schema after the type's short name and refuses to build
/// the document when two types share it (for example
/// <c>ClaimsService.Models.AccumulatorUpdate</c> and
/// <c>CloudHealthOffice.BenefitEngine.Services.AccumulatorUpdate</c>): the
/// service then answers 500 for <c>/swagger/v1/swagger.json</c>. This selector
/// keeps Swashbuckle's default id for the first type that claims it, so
/// existing schema names do not change, and gives any later type with the same
/// short name an id prefixed with its namespace.
/// </remarks>
public static class ChoSwaggerSchemaIds
{
    /// <summary>A selector for <c>SwaggerGenOptions.CustomSchemaIds</c>. Use one per document generator.</summary>
    public static Func<Type, string> Create()
    {
        var owners = new ConcurrentDictionary<string, Type>(StringComparer.Ordinal);
        return type =>
        {
            var id = DefaultId(type);
            var owner = owners.GetOrAdd(id, type);
            return owner == type ? id : QualifiedId(type);
        };
    }

    /// <summary>Swashbuckle's default: the short name, generic arguments first, <c>[]</c> as <c>Array</c>.</summary>
    internal static string DefaultId(Type type)
    {
        if (!type.IsConstructedGenericType)
            return type.Name.Replace("[]", "Array");

        var prefix = string.Concat(type.GetGenericArguments().Select(DefaultId));
        return prefix + type.Name.Split('`')[0];
    }

    /// <summary>The default id prefixed with the namespace, dots removed: <c>ClaimsServiceModelsAccumulatorUpdate</c>.</summary>
    internal static string QualifiedId(Type type)
        => (type.Namespace ?? string.Empty).Replace(".", string.Empty) + DefaultId(type);
}
