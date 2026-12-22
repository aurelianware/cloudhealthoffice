ARG REGISTRY=mcr.microsoft.com
FROM ${REGISTRY}/dotnet/sdk:8.0-alpine AS build
WORKDIR /repo
# Central Package Management: every PackageReference resolves its version from
# Directory.Packages.props, so restore fails without it in the build context.
COPY Directory.Packages.props ./
# Required by src/Directory.Build.props: retain the repository-wide warning gate.
COPY Directory.Build.props ./
# Carries the CVE-motivated pins applied to every project under src/.
COPY src/Directory.Build.props src/

# Copy csproj and restore (matches CI repo-root build context)
COPY src/services/CHO.TerminologyService/CHO.TerminologyService.csproj src/services/CHO.TerminologyService/
COPY src/services/shared/CloudHealthOffice.Infrastructure/CloudHealthOffice.Infrastructure.csproj src/services/shared/CloudHealthOffice.Infrastructure/
RUN dotnet restore src/services/CHO.TerminologyService/CHO.TerminologyService.csproj

# Copy source and publish
COPY src/services/CHO.TerminologyService/ src/services/CHO.TerminologyService/
COPY src/services/shared/CloudHealthOffice.Infrastructure/ src/services/shared/CloudHealthOffice.Infrastructure/
RUN dotnet publish src/services/CHO.TerminologyService/CHO.TerminologyService.csproj -c Release -o /app/publish /p:UseAppHost=false --no-restore

FROM ${REGISTRY}/dotnet/aspnet:8.0-alpine AS runtime
WORKDIR /app

# Take the OS package fixes published since the base image was built.
RUN apk upgrade --no-cache

# Create directory for map file mounts
RUN mkdir -p /data/maps

COPY --from=build /app/publish .

# UID 999, the same as the Debian-based service images, so one Kubernetes
# securityContext (runAsUser: 999) fits every CHO service. (GID 999 is
# Alpine's ping group, so the group keeps its system-assigned ID.)
RUN addgroup -S appuser && adduser -S -u 999 -G appuser appuser \
    && chown -R appuser:appuser /app
USER appuser

ENV ASPNETCORE_URLS=http://+:5080

EXPOSE 5080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD wget -qO- http://localhost:5080/health || exit 1

ENTRYPOINT ["dotnet", "CHO.TerminologyService.dll"]
