using System.Collections.Concurrent;

namespace CloudHealthOffice.FeeScheduleEngine.Persistence;

/// <summary>
/// Tells every <see cref="CachingFeeScheduleRepository"/> in the process that a
/// tenant's fee schedules or provider contracts changed.
///
/// <para>
/// Register it as a singleton, next to the <c>IMemoryCache</c> it guards. The
/// repositories are scoped, so the request that imports a schedule and the
/// request that prices a claim never share an instance: anything a repository
/// remembers about its own reads is unknown to the next one. The signal has to
/// live as long as the cache does.
/// </para>
///
/// <para>
/// It covers one process. A second replica still serves its own cached answers
/// until they expire.
/// </para>
/// </summary>
public sealed class FeeScheduleCacheInvalidator
{
    private readonly ConcurrentDictionary<string, CancellationTokenSource> _schedules = new(StringComparer.Ordinal);
    private readonly ConcurrentDictionary<string, CancellationTokenSource> _contracts = new(StringComparer.Ordinal);

    /// <summary>
    /// Cancelled at the tenant's next schedule change. Take it before the
    /// database read it guards, so a change that lands during the read expires
    /// the answer instead of letting it be cached.
    /// </summary>
    public CancellationToken SchedulesToken(string tenantId) => TokenFor(_schedules, tenantId);

    /// <summary>The same as <see cref="SchedulesToken"/>, for provider contracts.</summary>
    public CancellationToken ContractsToken(string tenantId) => TokenFor(_contracts, tenantId);

    /// <summary>Drops every cached schedule answer of the tenant.</summary>
    public void SchedulesChanged(string tenantId) => Signal(_schedules, tenantId);

    /// <summary>Drops every cached contract answer of the tenant.</summary>
    public void ContractsChanged(string tenantId) => Signal(_contracts, tenantId);

    private static CancellationToken TokenFor(ConcurrentDictionary<string, CancellationTokenSource> sources, string tenantId)
        => sources.GetOrAdd(tenantId, static _ => new CancellationTokenSource()).Token;

    // Not disposed: a reader may be about to register on the token, and a source
    // with no timer holds nothing that needs releasing.
    private static void Signal(ConcurrentDictionary<string, CancellationTokenSource> sources, string tenantId)
    {
        if (sources.TryRemove(tenantId, out var source))
        {
            source.Cancel();
        }
    }
}
