ARG REGISTRY=mcr.microsoft.com

FROM ${REGISTRY}/dotnet/sdk:8.0 AS build
WORKDIR /repo
# Central Package Management: every PackageReference resolves its version from
# Directory.Packages.props, so restore fails without it in the build context.
COPY Directory.Packages.props ./
# Required by src/Directory.Build.props: retain the repository-wide warning gate.
COPY Directory.Build.props ./

COPY src/Directory.Build.props src/
COPY src/tools/mcc-platform-validator/mcc-platform-validator.csproj src/tools/mcc-platform-validator/
COPY src/CloudHealthOffice.BenchmarkClaimGenerator/CloudHealthOffice.BenchmarkClaimGenerator.csproj src/CloudHealthOffice.BenchmarkClaimGenerator/

RUN dotnet restore src/tools/mcc-platform-validator/mcc-platform-validator.csproj

COPY src/tools/mcc-platform-validator/ src/tools/mcc-platform-validator/
COPY src/CloudHealthOffice.BenchmarkClaimGenerator/ src/CloudHealthOffice.BenchmarkClaimGenerator/

RUN dotnet publish src/tools/mcc-platform-validator/mcc-platform-validator.csproj \
    -c Release \
    -o /app/publish \
    --no-restore \
    /p:UseAppHost=false

FROM ${REGISTRY}/dotnet/runtime:8.0 AS runtime
WORKDIR /app

COPY --from=build /app/publish .

# The runtime image's built-in non-root user. The tool writes only to the
# paths it is given (the jobs use /tmp).
USER $APP_UID

ENTRYPOINT ["dotnet", "mcc-platform-validator.dll"]
