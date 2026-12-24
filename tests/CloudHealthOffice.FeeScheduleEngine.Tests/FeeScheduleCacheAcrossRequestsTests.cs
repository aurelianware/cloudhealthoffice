using CloudHealthOffice.FeeScheduleEngine.Configuration;
using CloudHealthOffice.FeeScheduleEngine.Domain;
using CloudHealthOffice.FeeScheduleEngine.Models;
using CloudHealthOffice.FeeScheduleEngine.Persistence;
using CloudHealthOffice.FeeScheduleEngine.Services;
using CloudHealthOffice.Testing.Mongo;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using MongoDB.Driver;
using Xunit;

namespace CloudHealthOffice.FeeScheduleEngine.Tests;

/// <summary>
/// The import that changes a rate and the claim that is priced next are two
/// requests, so two scopes and two repository instances over one memory cache.
/// These run the engine's own registration on a real mongod: a claim priced
/// right after a new schedule is saved must use the new rate.
/// </summary>
[Collection(MongoRunnerFixture.CollectionName)]
public sealed class FeeScheduleCacheAcrossRequestsTests(MongoRunnerFixture mongo) : IAsyncLifetime
{
    private const string Tenant = FeeScheduleCacheInvalidationTests.Tenant;
    private const string PlanId = FeeScheduleCacheInvalidationTests.PlanId;
    private const string Npi = "1234567890";
    private static readonly DateTime ServiceDate = FeeScheduleCacheInvalidationTests.ServiceDate;

    private IMongoDatabase _db = null!;
    private ServiceProvider _services = null!;

    public Task InitializeAsync()
    {
        _db = mongo.CreateDatabase("fee_cache");
        var services = new ServiceCollection();
        services.AddLogging();
        services.AddSingleton<IConfiguration>(new ConfigurationBuilder().Build());
        services.AddSingleton(_db);
        services.AddFeeScheduleEngine().UseMongoRepositories();
        _services = services.BuildServiceProvider(validateScopes: true);
        return Task.CompletedTask;
    }

    public async Task DisposeAsync()
    {
        await _services.DisposeAsync();
        await mongo.DropDatabaseAsync(_db);
    }

    [Fact]
    public async Task NewPlanDefaultRate_PricesTheNextClaim()
    {
        await SaveScheduleAsync("plan-default", 100m, planDefault: true);
        Assert.Equal(100m, await PriceAsync());

        await SaveScheduleAsync("plan-default", 112m, planDefault: true);

        Assert.Equal(112m, await PriceAsync());
    }

    [Fact]
    public async Task FirstPlanDefault_PricesTheNextClaim_AfterALookupFoundNone()
    {
        Assert.Null(await InRequest<IFeeScheduleRepository, FeeSchedule?>(r => r.GetDefaultForPlanAsync(Tenant, PlanId, ServiceDate)));

        await SaveScheduleAsync("plan-default", 100m, planDefault: true);

        Assert.Equal(100m, await PriceAsync());
    }

    [Fact]
    public async Task NewContractedSchedule_PricesTheNextClaim()
    {
        await SaveScheduleAsync("low", 80m);
        await SaveScheduleAsync("high", 95m);
        await SaveContractAsync("low");
        Assert.Equal(80m, await PriceAsync());

        await SaveContractAsync("high");

        Assert.Equal(95m, await PriceAsync());
    }

    [Fact]
    public async Task NewSupplementalSchedule_IsSeenByTheNextRequest()
    {
        Task<IReadOnlyList<FeeSchedule>> Read() => InRequest<IFeeScheduleRepository, IReadOnlyList<FeeSchedule>>(
            r => r.GetSupplementalSchedulesAsync(Tenant, [PlanId], ServiceDate));
        Assert.Empty(await Read());

        await SaveScheduleAsync("extra", 10m, supplemental: true);

        Assert.Equal(10m, Assert.Single(await Read()).Lines.Single().Rate);
    }

    [Fact]
    public async Task AnotherTenantsImport_LeavesTheCacheAlone()
    {
        await SaveScheduleAsync("plan-default", 100m, planDefault: true);
        var before = await InRequest<IFeeScheduleRepository, FeeSchedule?>(r => r.GetDefaultForPlanAsync(Tenant, PlanId, ServiceDate));

        // Its own id: one collection holds every tenant's schedules, and real ids start with the tenant.
        await SaveScheduleAsync("tenant-b:plan-default", 50m, planDefault: true, tenant: "tenant-b");

        var after = await InRequest<IFeeScheduleRepository, FeeSchedule?>(r => r.GetDefaultForPlanAsync(Tenant, PlanId, ServiceDate));
        Assert.NotNull(before);
        Assert.Same(before, after);
    }

    // ── Helpers ─────────────────────────────────────────────────────────

    /// <summary>Runs <paramref name="act"/> as its own request: a fresh scope, disposed after.</summary>
    private async Task<TResult> InRequest<TService, TResult>(Func<TService, Task<TResult>> act) where TService : notnull
    {
        await using var scope = _services.CreateAsyncScope();
        return await act(scope.ServiceProvider.GetRequiredService<TService>());
    }

    private Task<FeeSchedule> SaveScheduleAsync(string id, decimal rate, bool planDefault = false, bool supplemental = false, string tenant = Tenant)
        => InRequest<IFeeScheduleRepository, FeeSchedule>(async repo =>
        {
            var schedule = FeeScheduleCacheInvalidationTests.Schedule(id, rate, planDefault, supplemental, tenant);
            schedule.Revision = (await repo.GetByIdAsync(tenant, id))?.Revision ?? 0;
            return await repo.UpsertAsync(schedule);
        });

    private Task<ProviderContract> SaveContractAsync(string scheduleId)
        => InRequest<IProviderContractRepository, ProviderContract>(async repo =>
        {
            var id = ProviderContract.MakeId(Tenant, Npi, PlanId);
            var stored = (await repo.ListByProviderAsync(Tenant, Npi)).SingleOrDefault(c => c.Id == id);
            return await repo.UpsertAsync(new ProviderContract
            {
                Id = id, TenantId = Tenant, ProviderNpi = Npi, PlanId = PlanId, Revision = stored?.Revision ?? 0,
                EffectiveDate = new DateTime(2026, 1, 1), NetworkStatus = NetworkStatus.InNetwork, FeeScheduleId = scheduleId,
            });
        });

    private async Task<decimal> PriceAsync()
        => (await InRequest<IRateResolutionService, PricingResult>(engine => engine.ResolveAsync(new PricingRequest
        {
            TenantId = Tenant, ProcedureCode = "99213", ProviderNpi = Npi, PlaceOfServiceCode = "11",
            ServiceDate = ServiceDate, PlanId = PlanId, BilledAmount = 500m, Units = 1m, LineNumber = 1, TotalLineCount = 1,
        }))).AllowedAmount;
}
