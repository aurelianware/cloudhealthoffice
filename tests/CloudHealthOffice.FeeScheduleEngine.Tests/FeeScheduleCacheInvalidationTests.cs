using CloudHealthOffice.FeeScheduleEngine.Domain;
using CloudHealthOffice.FeeScheduleEngine.Models;
using CloudHealthOffice.FeeScheduleEngine.Persistence;
using Microsoft.Extensions.Caching.Memory;
using Xunit;

namespace CloudHealthOffice.FeeScheduleEngine.Tests;

/// <summary>
/// A save made through one <see cref="CachingFeeScheduleRepository"/> must
/// reach the answers another one cached. Every call here uses its own
/// repository, as every request does in a host; the same cases on the engine's
/// registration and a real store are in
/// <see cref="FeeScheduleCacheAcrossRequestsTests"/>.
/// </summary>
public sealed class FeeScheduleCacheInvalidationTests : IDisposable
{
    internal const string Tenant = "tenant-a";
    internal const string PlanId = "plan-001";
    internal static readonly DateTime ServiceDate = new(2026, 3, 8);

    private readonly MemoryCache _cache = new(new MemoryCacheOptions());
    private readonly FeeScheduleCacheInvalidator _invalidator = new();

    public void Dispose() => _cache.Dispose();

    private CachingFeeScheduleRepository Request(Store store) => new(store, store, _cache, _invalidator);

    [Fact]
    public async Task SavedSchedule_ReplacesTheRateAnotherRequestCached()
    {
        var store = new Store(Schedule("plan-default", 100m, planDefault: true));
        Assert.Equal(100m, Rate(await Request(store).GetDefaultForPlanAsync(Tenant, PlanId, ServiceDate)));
        Assert.Equal(100m, Rate(await Request(store).GetByIdAsync(Tenant, "plan-default")));

        await Request(store).UpsertAsync(Schedule("plan-default", 112m, planDefault: true));

        Assert.Equal(112m, Rate(await Request(store).GetDefaultForPlanAsync(Tenant, PlanId, ServiceDate)));
        Assert.Equal(112m, Rate(await Request(store).GetByIdAsync(Tenant, "plan-default")));
    }

    [Fact]
    public async Task SavedContract_ReplacesTheContractAnotherRequestCached()
    {
        var store = new Store(Schedule("plan-default", 100m, planDefault: true));
        Assert.Null(await Request(store).GetContractAsync(Tenant, "1234567890", PlanId, ServiceDate));

        await Request(store).UpsertAsync(new ProviderContract { Id = "c1", TenantId = Tenant, ProviderNpi = "1234567890", PlanId = PlanId });

        Assert.Equal("c1", (await Request(store).GetContractAsync(Tenant, "1234567890", PlanId, ServiceDate))?.Id);
    }

    /// <summary>
    /// A refused save means the stored schedule moved on, for instance on
    /// another replica. The caller's retry has to read the new revision.
    /// </summary>
    [Fact]
    public async Task RefusedSave_DropsTheOutOfDateCopy()
    {
        var store = new Store(Schedule("plan-default", 100m, planDefault: true));
        await Request(store).GetByIdAsync(Tenant, "plan-default");
        store.Current = Schedule("plan-default", 112m, planDefault: true);
        store.RefuseSaves = true;

        await Assert.ThrowsAsync<InvalidOperationException>(
            () => Request(store).UpsertAsync(Schedule("plan-default", 120m, planDefault: true)));

        Assert.Equal(112m, Rate(await Request(store).GetByIdAsync(Tenant, "plan-default")));
    }

    /// <summary>
    /// A read that started on the old rate and finishes after the save must not
    /// put the old rate back for the next ten minutes.
    /// </summary>
    [Fact]
    public async Task ReadInFlightDuringASave_IsNotCached()
    {
        var store = new Store(Schedule("plan-default", 100m, planDefault: true)) { Held = new TaskCompletionSource() };
        CachingFeeScheduleRepository NewRequest() => Request(store);

        var slow = NewRequest().GetDefaultForPlanAsync(Tenant, PlanId, ServiceDate);
        await NewRequest().UpsertAsync(Schedule("plan-default", 112m, planDefault: true));
        store.Held.SetResult();
        Assert.Equal(100m, (await slow)!.Lines.Single().Rate);

        var next = await NewRequest().GetDefaultForPlanAsync(Tenant, PlanId, ServiceDate);

        Assert.Equal(112m, next!.Lines.Single().Rate);
    }

    private static decimal? Rate(FeeSchedule? schedule) => schedule?.Lines.Single().Rate;

    internal static FeeSchedule Schedule(string id, decimal rate, bool planDefault = false, bool supplemental = false, string tenant = Tenant) => new()
    {
        Id = id, TenantId = tenant, Name = id,
        Type = supplemental ? FeeScheduleType.Supplemental : FeeScheduleType.Commercial,
        DefaultForPlanId = planDefault ? PlanId : null,
        SupplementalForPlanIds = supplemental ? [PlanId] : [],
        EffectiveDate = new DateTime(2026, 1, 1),
        Lines = [new FeeScheduleLine { ProcedureCode = "99213", Rate = rate }],
    };

    private sealed class Store(FeeSchedule stored) : IFeeScheduleRepository, IProviderContractRepository
    {
        private ProviderContract? _contract;

        public FeeSchedule Current { get; set; } = stored;
        public bool RefuseSaves { get; set; }

        /// <summary>When set, a plan-default read takes its answer and then waits for this before returning it.</summary>
        public TaskCompletionSource? Held { get; init; }

        public async Task<FeeSchedule?> GetDefaultForPlanAsync(string tenantId, string planId, DateTime serviceDate, CancellationToken ct = default)
        {
            var read = Current;
            if (Held is not null) await Held.Task;
            return read;
        }

        public Task<FeeSchedule> UpsertAsync(FeeSchedule schedule, CancellationToken ct = default)
        {
            if (RefuseSaves) throw new InvalidOperationException("revision conflict");
            Current = schedule;
            return Task.FromResult(schedule);
        }

        public Task<ProviderContract> UpsertAsync(ProviderContract contract, CancellationToken ct = default)
        {
            _contract = contract;
            return Task.FromResult(contract);
        }

        public Task<FeeSchedule?> GetByIdAsync(string tenantId, string id, CancellationToken ct = default) => Task.FromResult<FeeSchedule?>(Current);
        public Task<FeeScheduleLine?> GetLineAsync(string feeScheduleId, string procedureCode, string? modifier, CancellationToken ct = default) => Task.FromResult<FeeScheduleLine?>(null);
        public Task<IReadOnlyList<FeeSchedule>> ListAsync(string tenantId, int page = 1, int pageSize = 50, CancellationToken ct = default) => Task.FromResult<IReadOnlyList<FeeSchedule>>([Current]);
        public Task<ProviderContract?> GetContractAsync(string tenantId, string providerNpi, string planId, DateTime serviceDate, CancellationToken ct = default) => Task.FromResult(_contract);
        public Task<IReadOnlyList<ProviderContract>> ListByProviderAsync(string tenantId, string providerNpi, CancellationToken ct = default) => Task.FromResult<IReadOnlyList<ProviderContract>>([]);
    }
}
