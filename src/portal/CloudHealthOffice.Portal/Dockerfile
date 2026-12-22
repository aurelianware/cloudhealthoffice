ARG REGISTRY=mcr.microsoft.com
# Stage 1: Build
FROM ${REGISTRY}/dotnet/sdk:8.0 AS build
WORKDIR /repo
# Central Package Management: every PackageReference resolves its version from
# Directory.Packages.props, so restore fails without it in the build context.
COPY Directory.Packages.props ./
# Required by src/Directory.Build.props: retain the repository-wide warning gate.
COPY Directory.Build.props ./
# Carries the CVE-motivated pins applied to every project under src/.
COPY src/Directory.Build.props src/

COPY src/portal/CloudHealthOffice.Portal/CloudHealthOffice.Portal.csproj src/portal/CloudHealthOffice.Portal/
COPY src/services/shared/CloudHealthOffice.Infrastructure/CloudHealthOffice.Infrastructure.csproj src/services/shared/CloudHealthOffice.Infrastructure/
RUN dotnet restore src/portal/CloudHealthOffice.Portal/CloudHealthOffice.Portal.csproj

COPY src/portal/CloudHealthOffice.Portal/ src/portal/CloudHealthOffice.Portal/
COPY src/services/shared/CloudHealthOffice.Infrastructure/ src/services/shared/CloudHealthOffice.Infrastructure/
RUN dotnet build src/portal/CloudHealthOffice.Portal/CloudHealthOffice.Portal.csproj -c Release --no-restore

# Publish stage
FROM build AS publish
RUN dotnet publish src/portal/CloudHealthOffice.Portal/CloudHealthOffice.Portal.csproj -c Release -o /app/publish /p:UseAppHost=false --no-restore --no-build

# Stage 2: Runtime
FROM ${REGISTRY}/dotnet/aspnet:8.0 AS runtime
WORKDIR /app

RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

# Development Data Protection uses LocalApplicationData. The non-root user must
# have an existing writable XDG directory; otherwise .NET falls back to /app.
RUN groupadd -r appuser && useradd -r -g appuser appuser \
    && install -d -o appuser -g appuser -m 0700 \
       /home/appuser/.local/share/CloudHealthOffice/DataProtection-Keys
ENV XDG_DATA_HOME=/home/appuser/.local/share
USER appuser

COPY --from=publish /app/publish .

ENV ASPNETCORE_URLS=http://+:8080
EXPOSE 8080

HEALTHCHECK --interval=10s --timeout=5s --start-period=15s --retries=10 \
    CMD curl -f http://localhost:8080/health || exit 1

ENTRYPOINT ["dotnet", "CloudHealthOffice.Portal.dll"]
