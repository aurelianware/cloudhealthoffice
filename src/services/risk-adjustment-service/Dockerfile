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
COPY src/services/risk-adjustment-service/risk-adjustment-service.csproj src/services/risk-adjustment-service/
COPY src/services/shared/CloudHealthOffice.Infrastructure/CloudHealthOffice.Infrastructure.csproj src/services/shared/CloudHealthOffice.Infrastructure/
COPY src/engines/CloudHealthOffice.RiskAdjustmentEngine/CloudHealthOffice.RiskAdjustmentEngine.csproj src/engines/CloudHealthOffice.RiskAdjustmentEngine/
RUN dotnet restore src/services/risk-adjustment-service/risk-adjustment-service.csproj

# Copy source code and build
COPY src/services/risk-adjustment-service/ src/services/risk-adjustment-service/
COPY src/services/shared/CloudHealthOffice.Infrastructure/ src/services/shared/CloudHealthOffice.Infrastructure/
COPY src/engines/CloudHealthOffice.RiskAdjustmentEngine/ src/engines/CloudHealthOffice.RiskAdjustmentEngine/
RUN dotnet build src/services/risk-adjustment-service/risk-adjustment-service.csproj -c Release --no-restore

# Publish stage
FROM build AS publish
RUN dotnet publish src/services/risk-adjustment-service/risk-adjustment-service.csproj -c Release -o /app/publish /p:UseAppHost=false --no-restore --no-build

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

ENTRYPOINT ["dotnet", "risk-adjustment-service.dll"]
