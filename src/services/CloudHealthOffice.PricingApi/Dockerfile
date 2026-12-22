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

# Copy csproj and restore (preserves layer caching)
COPY src/services/CloudHealthOffice.PricingApi/CloudHealthOffice.PricingApi.csproj src/services/CloudHealthOffice.PricingApi/
COPY src/services/shared/CloudHealthOffice.Infrastructure/CloudHealthOffice.Infrastructure.csproj src/services/shared/CloudHealthOffice.Infrastructure/
# Repricing runs on the shared rate resolution engine (ADR 016) + its ReferenceData dependency.
COPY src/engines/CloudHealthOffice.FeeScheduleEngine/CloudHealthOffice.FeeScheduleEngine.csproj src/engines/CloudHealthOffice.FeeScheduleEngine/
COPY src/engines/CloudHealthOffice.ReferenceData/CloudHealthOffice.ReferenceData.csproj src/engines/CloudHealthOffice.ReferenceData/
# The MS-DRG grouper seam (ADR 024): an inpatient claim without a DRG is put to
# a grouper rather than refused. Without this copy, restore skips the project
# ("because it was not found") and the build fails on the namespace.
COPY src/engines/CloudHealthOffice.GrouperEngine/CloudHealthOffice.GrouperEngine.csproj src/engines/CloudHealthOffice.GrouperEngine/
RUN dotnet restore src/services/CloudHealthOffice.PricingApi/CloudHealthOffice.PricingApi.csproj

# Copy source code and build
COPY src/services/CloudHealthOffice.PricingApi/ src/services/CloudHealthOffice.PricingApi/
COPY src/services/shared/CloudHealthOffice.Infrastructure/ src/services/shared/CloudHealthOffice.Infrastructure/
COPY src/engines/CloudHealthOffice.FeeScheduleEngine/ src/engines/CloudHealthOffice.FeeScheduleEngine/
COPY src/engines/CloudHealthOffice.ReferenceData/ src/engines/CloudHealthOffice.ReferenceData/
COPY src/engines/CloudHealthOffice.GrouperEngine/ src/engines/CloudHealthOffice.GrouperEngine/
RUN dotnet build src/services/CloudHealthOffice.PricingApi/CloudHealthOffice.PricingApi.csproj -c Release --no-restore

# Publish stage
FROM build AS publish
RUN dotnet publish src/services/CloudHealthOffice.PricingApi/CloudHealthOffice.PricingApi.csproj -c Release -o /app/publish /p:UseAppHost=false --no-restore --no-build

# Runtime stage
FROM ${REGISTRY}/dotnet/aspnet:8.0 AS runtime
WORKDIR /app

RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

LABEL org.opencontainers.image.title="CloudHealthOffice Pricing API"
LABEL org.opencontainers.image.description="Vendor-neutral claims repricing API"
LABEL org.opencontainers.image.vendor="Aurelianware, Inc."
LABEL org.opencontainers.image.source="https://github.com/aurelianware/cloudhealthoffice"

COPY --from=publish /app/publish .

RUN groupadd -r appuser && useradd -r -g appuser appuser \
    && chown -R appuser:appuser /app
USER appuser

ENV ASPNETCORE_URLS=http://+:8080
ENV ASPNETCORE_ENVIRONMENT=Production

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD curl -f http://localhost:8080/health || exit 1

ENTRYPOINT ["dotnet", "CloudHealthOffice.PricingApi.dll"]
