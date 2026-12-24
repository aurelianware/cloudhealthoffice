using CloudHealthOffice.FeeScheduleEngine.Models;
using Microsoft.Extensions.Caching.Memory;
using Microsoft.Extensions.Primitives;

namespace CloudHealthOffice.FeeScheduleEngine.Persistence;

/// <summary>
/// Per-process cache for adjudication-time fee schedule and provider contract reads.
/// Writes go to the inner repository and then drop the tenant's cached answers for
/// every request in the process, through the shared <see cref="FeeScheduleCacheInvalidator"/>.
/// The TTLs only bound how long another replica can serve an old answer.
/// </summary>
public sealed class CachingFeeScheduleRepository : IFeeScheduleRepository, IProviderContractRepository
{
    private static readonly TimeSpan ReadHitTtl = TimeSpan.FromMinutes(10);
    private static readonly TimeSpan ReadMissTtl = TimeSpan.FromMinutes(1);

    private readonly IFeeScheduleRepository _feeSchedules;
    private readonly IProviderContractRepository _contracts;
    private readonly IMemoryCache _cache;
    private readonly FeeScheduleCacheInvalidator _invalidator;

    public CachingFeeScheduleRepository(
        IFeeScheduleRepository feeSchedules,
        IProviderContractRepository contracts,
        IMemoryCache cache,
        FeeScheduleCacheInvalidator invalidator)
    {
        _feeSchedules = feeSchedules;
        _contracts = contracts;
        _cache = cache;
        _invalidator = invalidator;
    }

    public async Task<FeeSchedule?> GetByIdAsync(
        string tenantId,
        string id,
        CancellationToken ct = default)
    {
        var key = $"fee-schedule:id:{tenantId}:{id}";
        var cached = await GetOrCreateAsync(
            key,
            _invalidator.SchedulesToken(tenantId),
            () => _feeSchedules.GetByIdAsync(tenantId, id, ct));
        return cached.Value;
    }

    public async Task<FeeSchedule?> GetDefaultForPlanAsync(
        string tenantId,
        string planId,
        DateTime serviceDate,
        CancellationToken ct = default)
    {
        var key = $"fee-schedule:default:{tenantId}:{planId}:{serviceDate.Date:yyyyMMdd}";
        var cached = await GetOrCreateAsync(
            key,
            _invalidator.SchedulesToken(tenantId),
            () => _feeSchedules.GetDefaultForPlanAsync(tenantId, planId, serviceDate, ct));
        return cached.Value;
    }

    public async Task<IReadOnlyList<FeeSchedule>> GetSupplementalSchedulesAsync(
        string tenantId,
        IReadOnlyCollection<string> planKeys,
        DateTime serviceDate,
        CancellationToken ct = default)
    {
        var keys = string.Join("|", planKeys.Where(k => !string.IsNullOrWhiteSpace(k)).Distinct(StringComparer.Ordinal).Order(StringComparer.Ordinal));
        var key = $"fee-schedule:supplemental:{tenantId}:{keys}:{serviceDate.Date:yyyyMMdd}";
        var cached = await GetOrCreateAsync<IReadOnlyList<FeeSchedule>>(
            key,
            _invalidator.SchedulesToken(tenantId),
            async () => await _feeSchedules.GetSupplementalSchedulesAsync(tenantId, planKeys, serviceDate, ct));
        return cached.Value ?? Array.Empty<FeeSchedule>();
    }

    public Task<FeeScheduleLine?> GetLineAsync(
        string feeScheduleId,
        string procedureCode,
        string? modifier,
        CancellationToken ct = default)
        => _feeSchedules.GetLineAsync(feeScheduleId, procedureCode, modifier, ct);

    public async Task<FeeSchedule> UpsertAsync(FeeSchedule schedule, CancellationToken ct = default)
    {
        // Also after a failure: the write may have landed before the error, and a
        // revision conflict means the copy the caller read here is out of date.
        try
        {
            return await _feeSchedules.UpsertAsync(schedule, ct);
        }
        finally
        {
            _invalidator.SchedulesChanged(schedule.TenantId);
        }
    }

    public Task<IReadOnlyList<FeeSchedule>> ListAsync(
        string tenantId,
        int page = 1,
        int pageSize = 50,
        CancellationToken ct = default)
        => _feeSchedules.ListAsync(tenantId, page, pageSize, ct);

    public async Task<ProviderContract?> GetContractAsync(
        string tenantId,
        string providerNpi,
        string planId,
        DateTime serviceDate,
        CancellationToken ct = default)
    {
        var key = $"provider-contract:{tenantId}:{providerNpi}:{planId}:{serviceDate.Date:yyyyMMdd}";
        var cached = await GetOrCreateAsync(
            key,
            _invalidator.ContractsToken(tenantId),
            () => _contracts.GetContractAsync(tenantId, providerNpi, planId, serviceDate, ct));
        return cached.Value;
    }

    public async Task<ProviderContract> UpsertAsync(ProviderContract contract, CancellationToken ct = default)
    {
        try
        {
            return await _contracts.UpsertAsync(contract, ct);
        }
        finally
        {
            _invalidator.ContractsChanged(contract.TenantId);
        }
    }

    public Task<IReadOnlyList<ProviderContract>> ListByProviderAsync(
        string tenantId,
        string providerNpi,
        CancellationToken ct = default)
        => _contracts.ListByProviderAsync(tenantId, providerNpi, ct);

    /// <param name="changed">Taken by the caller before the read starts, so an answer read across a write is never cached.</param>
    private async Task<CachedValue<T>> GetOrCreateAsync<T>(
        string key,
        CancellationToken changed,
        Func<Task<T?>> factory)
    {
        var cached = await _cache.GetOrCreateAsync(key, async entry =>
        {
            var value = await factory();
            entry.AbsoluteExpirationRelativeToNow = value is null ? ReadMissTtl : ReadHitTtl;
            entry.AddExpirationToken(new CancellationChangeToken(changed));
            return new CachedValue<T>(value);
        });

        return cached ?? new CachedValue<T>(default);
    }

    private sealed record CachedValue<T>(T? Value);
}
