ARG REGISTRY=mcr.microsoft.com
FROM ${REGISTRY}/dotnet/sdk:8.0 AS build
WORKDIR /repo
# Central Package Management: every PackageReference resolves its version from
# Directory.Packages.props, so restore fails without it in the build context.
COPY Directory.Packages.props ./
# Required by src/Directory.Build.props: retain the repository-wide warning gate.
COPY Directory.Build.props ./
# Carries the CVE-motivated pins applied to every project under src/.
COPY src/Directory.Build.props src/

# Copy csproj files and restore (preserves layer caching)
COPY src/services/payment-service/payment-service.csproj src/services/payment-service/
COPY src/services/shared/CloudHealthOffice.Infrastructure/CloudHealthOffice.Infrastructure.csproj src/services/shared/CloudHealthOffice.Infrastructure/
COPY src/services/shared/CloudHealthOffice.PlanConfiguration/CloudHealthOffice.PlanConfiguration.csproj src/services/shared/CloudHealthOffice.PlanConfiguration/
COPY src/services/shared/CloudHealthOffice.FieldProtection/CloudHealthOffice.FieldProtection.csproj src/services/shared/CloudHealthOffice.FieldProtection/
COPY src/services/shared/CloudHealthOffice.NachaTransmission/CloudHealthOffice.NachaTransmission.csproj src/services/shared/CloudHealthOffice.NachaTransmission/
COPY src/services/shared/CloudHealthOffice.BankReconciliation/CloudHealthOffice.BankReconciliation.csproj src/services/shared/CloudHealthOffice.BankReconciliation/
COPY src/services/shared/CloudHealthOffice.Finance.Contracts/CloudHealthOffice.Finance.Contracts.csproj src/services/shared/CloudHealthOffice.Finance.Contracts/
RUN dotnet restore src/services/payment-service/payment-service.csproj

# Copy source code and build
COPY src/services/payment-service/ src/services/payment-service/
COPY src/services/shared/CloudHealthOffice.Infrastructure/ src/services/shared/CloudHealthOffice.Infrastructure/
COPY src/services/shared/CloudHealthOffice.PlanConfiguration/ src/services/shared/CloudHealthOffice.PlanConfiguration/
COPY src/services/shared/CloudHealthOffice.FieldProtection/ src/services/shared/CloudHealthOffice.FieldProtection/
COPY src/services/shared/CloudHealthOffice.NachaTransmission/ src/services/shared/CloudHealthOffice.NachaTransmission/
COPY src/services/shared/CloudHealthOffice.BankReconciliation/ src/services/shared/CloudHealthOffice.BankReconciliation/
COPY src/services/shared/CloudHealthOffice.Finance.Contracts/ src/services/shared/CloudHealthOffice.Finance.Contracts/
RUN dotnet build src/services/payment-service/payment-service.csproj -c Release --no-restore

# Publish stage
FROM build AS publish
RUN dotnet publish src/services/payment-service/payment-service.csproj -c Release -o /app/publish /p:UseAppHost=false --no-restore --no-build

# Runtime stage
FROM ${REGISTRY}/dotnet/aspnet:8.0 AS runtime
WORKDIR /app

RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY --from=publish /app/publish .

RUN groupadd -r appuser && useradd -r -g appuser appuser \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD curl -f http://localhost:8080/health/live || exit 1

ENTRYPOINT ["dotnet", "payment-service.dll"]
