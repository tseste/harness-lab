# Usage: irm https://raw.githubusercontent.com/tseste/harness-lab/main/install.ps1 | iex
[CmdletBinding()]
param([Parameter(Position = 0)][string]$Revision)

& {
    param($RequestedRevision)
    $ErrorActionPreference = 'Stop'
    $temporary = $null
    $savedEnvironment = @{}
    foreach ($name in @('UV_UNMANAGED_INSTALL', 'UV_INSTALL_DIR', 'UV_INSTALLER_GITHUB_BASE_URL', 'HARNESS_LAB_UV')) {
        $savedEnvironment[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
    }
    $securityProtocol = [Net.ServicePointManager]::SecurityProtocol
    try {
        [Net.ServicePointManager]::SecurityProtocol = $securityProtocol -bor [Net.SecurityProtocolType]::Tls12
        if ($RequestedRevision -cmatch '\A[0-9a-fA-F]{40}\z') {
            $commit = $RequestedRevision.ToLowerInvariant()
        } else {
            if ($RequestedRevision -and $RequestedRevision -cnotmatch '\Av[0-9]+\.[0-9]+\.[0-9]+\z') {
                throw 'Revision must be vMAJOR.MINOR.PATCH or a full 40-hex commit.'
            }
            $api = 'https://api.github.com/repos/tseste/harness-lab'
            $headers = @{ 'User-Agent' = 'harness-lab-installer' }
            $revision = $RequestedRevision
            if (!$revision) {
                try {
                    $revision = (Invoke-RestMethod -UseBasicParsing -Uri "$api/releases/latest" -Headers $headers -TimeoutSec 30).tag_name
                } catch {
                    if ($_.Exception.Response.StatusCode -ne [Net.HttpStatusCode]::NotFound) { throw }
                    $revision = 'main'
                    Write-Host 'No published release; using main.'
                }
            }
            $escapedRevision = [Uri]::EscapeDataString($revision)
            $commit = (Invoke-RestMethod -UseBasicParsing -Uri "$api/commits/$escapedRevision" -Headers $headers -TimeoutSec 30).sha
            if ($commit -isnot [string] -or $commit -cnotmatch '\A[0-9a-f]{40}\z') {
                throw 'GitHub did not return a full commit.'
            }
        }
        $uv = Get-Command uv -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($uv) {
            $uvPath = $uv.Source
        } else {
            $temporary = [IO.Path]::GetFullPath((Join-Path ([IO.Path]::GetTempPath()) ('harness-lab-uv.' + [Guid]::NewGuid().ToString('N'))))
            [IO.Directory]::CreateDirectory($temporary) > $null
            $temporaryIdentity = [Guid]::NewGuid().ToString('N')
            [IO.File]::WriteAllText((Join-Path $temporary '.harness-lab-owner'), $temporaryIdentity)
            $installer = Join-Path $temporary 'uv-installer.ps1'
            Invoke-WebRequest -UseBasicParsing -Uri 'https://github.com/astral-sh/uv/releases/latest/download/uv-installer.ps1' -OutFile $installer
            $env:UV_UNMANAGED_INSTALL = $temporary
            $env:UV_INSTALL_DIR = $temporary
            $env:UV_INSTALLER_GITHUB_BASE_URL = 'https://github.com'
            $powershell = Join-Path $PSHOME 'powershell.exe'
            if ($PSVersionTable.PSEdition -eq 'Core') {
                $powershell = Join-Path $PSHOME 'pwsh'
                if ($env:OS -eq 'Windows_NT') { $powershell += '.exe' }
            }
            & $powershell -NoProfile -ExecutionPolicy Bypass -File $installer
            if ($LASTEXITCODE -ne 0) { throw "uv bootstrap failed (exit $LASTEXITCODE)." }
            $uvPath = Join-Path $temporary 'uv.exe'
        }
        $helper = "https://raw.githubusercontent.com/tseste/harness-lab/$commit/scripts/install.py"
        $env:HARNESS_LAB_UV = $uvPath
        $uvArguments = @('run', '--isolated', '--no-project', '--python', '>=3.11', $helper, $commit)
        & $uvPath @uvArguments
        if ($LASTEXITCODE -ne 0) { throw "Harness Lab installation failed (exit $LASTEXITCODE)." }
    } finally {
        foreach ($name in $savedEnvironment.Keys) {
            [Environment]::SetEnvironmentVariable($name, $savedEnvironment[$name], 'Process')
        }
        [Net.ServicePointManager]::SecurityProtocol = $securityProtocol
        if ($temporary) {
            try {
                $current = Get-Item -LiteralPath $temporary -Force
                $owner = Join-Path $temporary '.harness-lab-owner'
                if ($current.PSIsContainer -and $current.FullName -eq $temporary -and
                    -not ($current.Attributes -band [IO.FileAttributes]::ReparsePoint) -and
                    -not ([IO.File]::GetAttributes($owner) -band [IO.FileAttributes]::ReparsePoint) -and
                    [IO.File]::ReadAllText($owner) -eq $temporaryIdentity) {
                    foreach ($leaf in @('uv.exe', 'uvx.exe', 'uvw.exe', 'uv-installer.ps1', '.harness-lab-owner')) {
                        [IO.File]::Delete((Join-Path $temporary $leaf))
                    }
                    [IO.Directory]::Delete($temporary, $false)
                }
            } catch { } # Leave unexpected entries untouched; preserve the installation result.
        }
    }
} $Revision
