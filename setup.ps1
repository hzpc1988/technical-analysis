# technical-analysis-stock-selection - zero-Python Windows bootstrapper
#
# 典型用法（新 Windows x64 + PowerShell + 可写目录，无需 git / 无需预装 Python）：
#   powershell -ExecutionPolicy Bypass -File .\setup.ps1
#   powershell -ExecutionPolicy Bypass -File .\setup.ps1 -Dest "D:\DSH\workspace\technical-analysis-stock-selection"
#   powershell -ExecutionPolicy Bypass -File .\setup.ps1 -GiteeTokenFile "C:\private\gitee.txt"
#
# 流程：
#   1. 发现已有可用 Python >= 3.10；找不到才下载 python.org 官方 embeddable ZIP 3.13.1 (amd64)。
#      固定 SHA-256 校验；只解压到 DSH 可读写的私有 RuntimeDir；不改 PATH / 注册表 / 系统 Python。
#   2. 给便携 Python 配好私有 pip（固定 SHA-256 的官方 PyPI wheel），不触碰任何其他解释器。
#   3. 由便携 Python 调云端 remote_sync.py install：从 Gitee 下载该 commit 的全部跟踪文件，
#      逐文件校验 Git blob SHA、大小；再按发布清单逐文件校验 SHA-256。
#   4. 调仓库 bootstrap_env.py：把运行依赖装到项目专属可写运行时目录（只装一次）。
#   5. 调 bootstrap_baseline.py init-environment：从封存归档恢复 57 个基线文件。
#   6. 可选 -GiteeTokenFile：私密导入令牌到仓库外凭据文件；令牌不作为命令行值、不打印、不入库。
#   7. 提醒人工安装通达信并更新数据、确认 Gitee 令牌；跑离线合成自检。
#
# 退出码：0 安装/就绪；1 安装失败；2 参数错误；3 -DiscoverOnly 未找到 Python。
[CmdletBinding()]
param(
    [string]$Dest = $env:TAS_SKILL_DIR,
    [string]$PythonPath = $env:TAS_PYTHON,
    [string]$RuntimeDir = $env:TAS_PY_RUNTIME,
    [string]$GiteeTokenFile = "",
    [string]$GiteeUser = "",
    [string]$PythonZipPath = "",
    [string]$PipWheelPath = "",
    [string]$RemoteSyncPath = "",
    [string]$PipIndexUrl = "",
    [switch]$DiscoverOnly,
    [switch]$IgnoreSystemPython
)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch { }

$repo = "rising-of-the-dragon/technical-analysis"
$rawBranch = "https://gitee.com/$repo/raw/master"
$PyVersion = "3.13.1"
$PyUrl = "https://www.python.org/ftp/python/$PyVersion/python-$PyVersion-embed-amd64.zip"
$PySha256 = "7b7923ff0183a8b8fca90f6047184b419b108cb437f75fc1c002f9d2f8bcec16"
$PipVersion = "25.3"
$PipUrl = "https://files.pythonhosted.org/packages/44/3c/d717024885424591d5376220b5e836c2d5293ce2011523c9de23ff7bf068/pip-$PipVersion-py3-none-any.whl"
$PipSha256 = "9655943313a94722b7774661c21049070f6bbb0a1516bf02f7c8d5d9201514cd"
# pytdx 只有 sdist（官方无 Windows wheel）；embeddable Python 是隔离 ._pth，pip 的 build isolation
# 临时目录不会进入它的 sys.path。把固定 SHA 的 setuptools/wheel 一并放进私有解释器，并用
# --no-build-isolation 构建，就能在完全便携环境装好 pytdx，而不依赖系统 Python。
$BuildWheels = @(
    @{ Name = "setuptools"; Version = "80.9.0"; File = "setuptools-80.9.0-py3-none-any.whl";
       Url = "https://files.pythonhosted.org/packages/a3/dc/17031897dae0efacfea57dfd3a82fdd2a2aeb58e0ff71b77b87e44edc772/setuptools-80.9.0-py3-none-any.whl";
       Sha256 = "062d34222ad13e0cc312a4c02d73f059e86a4acbfbdea8f8f76b28c99f306922" },
    @{ Name = "wheel"; Version = "0.45.1"; File = "wheel-0.45.1-py3-none-any.whl";
       Url = "https://files.pythonhosted.org/packages/0b/2c/87f3254fd8ffd29e4c02732eee68a83a1d3c346ae39bc6822dcbcb697f2b/wheel-0.45.1-py3-none-any.whl";
       Sha256 = "708e7481cc80179af0e556bbf0cc00b8444c7321e2700b8d8580231d13017248" }
)

function Write-Step([string]$m) { Write-Host "==> $m" }
function Write-Err([string]$m) { Write-Host "ERROR: $m" -ForegroundColor Red }

if (-not $Dest) {
    $dshWorkspace = Join-Path $HOME "Documents\deepseek-harness\default-workspace"
    if (Test-Path -LiteralPath $dshWorkspace -PathType Container) {
        $Dest = Join-Path $dshWorkspace "technical-analysis-stock-selection"
    } else {
        $Dest = Join-Path $HOME "technical-analysis-stock-selection"
    }
}
$Dest = [IO.Path]::GetFullPath($Dest)
if (-not $RuntimeDir) {
    $RuntimeDir = Join-Path (Split-Path -Parent $Dest) ".tas_runtime\python313"
}
$RuntimeDir = [IO.Path]::GetFullPath($RuntimeDir)

function Test-Python([string]$exe) {
    if (-not $exe) { return $null }
    if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { return $null }
    if ($exe -match '\\WindowsApps\\') { return $null }
    try {
        $out = & $exe -c "import sys; print(str(sys.version_info[0])+'.'+str(sys.version_info[1]))" 2>$null
        if ($LASTEXITCODE -ne 0) { return $null }
        $s = (($out | Select-Object -First 1) -as [string]).Trim()
        if ($s -notmatch '^(\d+)\.(\d+)$') { return $null }
        $maj = [int]$Matches[1]; $min = [int]$Matches[2]
        if (-not ($maj -gt 3 -or ($maj -eq 3 -and $min -ge 10))) { return $null }
        & $exe -m pip --version *> $null
        if ($LASTEXITCODE -ne 0) { return $null }
        return $s
    } catch { }
    return $null
}

function Find-Python {
    $tried = @()
    if ($PythonPath) {
        $v = Test-Python $PythonPath
        if (-not $v) { throw "TAS_PYTHON / -PythonPath is not a runnable Python >= 3.10 with pip: $PythonPath" }
        return [pscustomobject]@{ Path = [IO.Path]::GetFullPath($PythonPath); Version = $v; Source = "explicit" }
    }
    $cands = @()
    $portable = Join-Path $RuntimeDir "python.exe"
    $cands += [pscustomobject]@{ Path = $portable; Source = "private-runtime" }
    if (-not $IgnoreSystemPython) {
        foreach ($name in @("python.exe", "python3.exe")) {
            try {
                Get-Command $name -All -CommandType Application -ErrorAction SilentlyContinue | ForEach-Object {
                    $cands += [pscustomobject]@{ Path = $_.Source; Source = "PATH" }
                }
            } catch { }
        }
        $patterns = @(
            (Join-Path $env:LOCALAPPDATA "Programs\Python\Python3*\python.exe"),
            (Join-Path $HOME "AppData\Local\Programs\Python\Python3*\python.exe"),
            (Join-Path $env:ProgramFiles "Python3*\python.exe")
        )
        if (${env:ProgramFiles(x86)}) { $patterns += (Join-Path ${env:ProgramFiles(x86)} "Python3*\python.exe") }
        foreach ($pat in $patterns) {
            try {
                Get-ChildItem -Path $pat -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | ForEach-Object {
                    $cands += [pscustomobject]@{ Path = $_.FullName; Source = "common-install" }
                }
            } catch { }
        }
    }
    foreach ($c in $cands) {
        $p = $c.Path
        if (-not $p -or ($tried -contains $p)) { continue }
        $tried += $p
        $v = Test-Python $p
        if ($v) { return [pscustomobject]@{ Path = $p; Version = $v; Source = $c.Source } }
    }
    return $null
}

function Save-Download([string]$Uri, [string]$OutFile) {
    try { Remove-Item -LiteralPath $OutFile -Force -ErrorAction SilentlyContinue } catch { }
    $curl = Get-Command curl.exe -ErrorAction SilentlyContinue
    if ($curl) {
        try {
            & $curl.Source -fsSL --retry 3 --connect-timeout 25 --max-time 600 -A "tas-bootstrap/1.0" -o $OutFile $Uri
            if ($LASTEXITCODE -eq 0 -and (Test-Path -LiteralPath $OutFile) -and ((Get-Item -LiteralPath $OutFile).Length -gt 0)) { return }
        } catch { Write-Host "  curl.exe failed: $($_.Exception.Message)" }
    }
    try {
        Invoke-WebRequest -UseBasicParsing -Uri $Uri -OutFile $OutFile -TimeoutSec 240 -Headers @{ "User-Agent" = "tas-bootstrap/1.0" }
        if ((Test-Path -LiteralPath $OutFile) -and ((Get-Item -LiteralPath $OutFile).Length -gt 0)) { return }
    } catch {
        Write-Host "  Invoke-WebRequest failed: $($_.Exception.Message)"
    }
    throw "Download failed: $Uri"
}

function Install-PortablePython {
    $arch = $env:PROCESSOR_ARCHITECTURE
    if ($arch -and $arch -match 'ARM') {
        throw "Automatic portable Python download supports Windows x64 only (found $arch). Install Python 3.10+ with pip manually and rerun."
    }
    Write-Step "No usable Python found. Installing private embeddable Python $PyVersion into $RuntimeDir (no PATH/registry changes)"
    $parent = Split-Path -Parent $RuntimeDir
    if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
    $zip = Join-Path $parent "python-$PyVersion-embed-amd64.zip"
    if ($PythonZipPath) {
        if (-not (Test-Path -LiteralPath $PythonZipPath -PathType Leaf)) { throw "PythonZipPath not found: $PythonZipPath" }
        $zip = $PythonZipPath
        Write-Step "Using pre-downloaded official Python package: $zip"
    } else {
        $existingZipOk = (Test-Path -LiteralPath $zip -PathType Leaf) -and ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLowerInvariant() -eq $PySha256)
        if ($existingZipOk) { Write-Step "Reusing SHA-256 verified official Python package: $zip" }
        else { Write-Step "Downloading $PyUrl"; Save-Download $PyUrl $zip }
    }
    $actual = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $PySha256) { throw "Python package SHA-256 mismatch. Expected $PySha256 but got $actual. Refusing to execute." }
    Write-Host "  Python SHA-256 verified: $actual"

    $whl = Join-Path $parent "pip-$PipVersion-py3-none-any.whl"
    if ($PipWheelPath) {
        if (-not (Test-Path -LiteralPath $PipWheelPath -PathType Leaf)) { throw "PipWheelPath not found: $PipWheelPath" }
        $whl = $PipWheelPath
        Write-Step "Using pre-downloaded official pyPI pip wheel: $whl"
    } else {
        $existingPipOk = (Test-Path -LiteralPath $whl -PathType Leaf) -and ((Get-FileHash -LiteralPath $whl -Algorithm SHA256).Hash.ToLowerInvariant() -eq $PipSha256)
        if ($existingPipOk) { Write-Step "Reusing SHA-256 verified official pip wheel: $whl" }
        else { Write-Step "Downloading $PipUrl"; Save-Download $PipUrl $whl }
    }
    $pipActual = (Get-FileHash -LiteralPath $whl -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($pipActual -ne $PipSha256) { throw "pip wheel SHA-256 mismatch. Expected $PipSha256 but got $pipActual. Refusing to execute." }
    Write-Host "  pip wheel SHA-256 verified: $pipActual"
    foreach ($extra in $BuildWheels) {
        $extraPath = Join-Path $parent $extra.File
        $existingExtraOk = (Test-Path -LiteralPath $extraPath -PathType Leaf) -and ((Get-FileHash -LiteralPath $extraPath -Algorithm SHA256).Hash.ToLowerInvariant() -eq $extra.Sha256)
        if (-not $existingExtraOk) {
            Write-Step "Downloading pinned $($extra.Name) $($extra.Version) build wheel"
            Save-Download $extra.Url $extraPath
        }
        $extraActual = (Get-FileHash -LiteralPath $extraPath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($extraActual -ne $extra.Sha256) { throw "$($extra.Name) wheel SHA-256 mismatch. Expected $($extra.Sha256) but got $extraActual. Refusing to execute." }
        Write-Host "  $($extra.Name) wheel SHA-256 verified: $extraActual"
    }

    $stage = "$RuntimeDir.staging-$PID"
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
    New-Item -ItemType Directory -Path $stage -Force | Out-Null
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::ExtractToDirectory($zip, $stage)
    if (-not (Test-Path -LiteralPath (Join-Path $stage "python.exe") -PathType Leaf)) {
        throw "Python archive did not contain python.exe at its root."
    }
    $siteDir = Join-Path $stage "Lib\site-packages"
    New-Item -ItemType Directory -Path $siteDir -Force | Out-Null
    [IO.Compression.ZipFile]::ExtractToDirectory($whl, $siteDir)
    foreach ($extra in $BuildWheels) {
        [IO.Compression.ZipFile]::ExtractToDirectory((Join-Path $parent $extra.File), $siteDir)
    }
    $pth = Get-ChildItem -LiteralPath $stage -Filter "python*._pth" | Select-Object -First 1
    if ($pth) {
        $lines = New-Object System.Collections.Generic.List[string]
        foreach ($ln in [IO.File]::ReadAllLines($pth.FullName)) {
            if ($ln -match '^\s*#\s*import\s+site\s*$') { $lines.Add("import site") } else { $lines.Add($ln) }
        }
        foreach ($extra in @("Lib\site-packages", $Dest)) {
            if (-not ($lines | Where-Object { $_ -eq $extra })) { $lines.Add($extra) }
        }
        [IO.File]::WriteAllLines($pth.FullName, $lines, (New-Object System.Text.UTF8Encoding($false)))
    }
    if (Test-Path -LiteralPath $RuntimeDir) { Remove-Item -LiteralPath $RuntimeDir -Recurse -Force }
    Move-Item -LiteralPath $stage -Destination $RuntimeDir
    $exe = Join-Path $RuntimeDir "python.exe"
    $v = Test-Python $exe
    if (-not $v) { throw "Portable Python extracted but failed version/pip self-test: $exe" }
    Write-Host "  Portable Python OK: $exe (v$v, private pip included). Only this private runtime directory was created."
    return [pscustomobject]@{ Path = $exe; Version = $v; Source = "portable-embeddable" }
}

$savedEnv = @{}
foreach ($name in @("PYTHONUTF8", "PYTHONIOENCODING", "PYTHONPATH", "TAS_BOOTSTRAP_GITEE_TOKEN_FILE", "TAS_PIP_INDEX_URL", "TAS_PIP_NO_BUILD_ISOLATION", "TAS_SETUP_ORCHESTRATED")) {
    $savedEnv[$name] = [Environment]::GetEnvironmentVariable($name, "Process")
}
$tmpRemote = $null
try {
    if ($GiteeTokenFile -and -not (Test-Path -LiteralPath $GiteeTokenFile -PathType Leaf)) {
        throw "GiteeTokenFile not found: $GiteeTokenFile"
    }
    $py = Find-Python
    if (-not $py) {
        if ($DiscoverOnly) { Write-Host "PYTHON_FOUND=false"; exit 3 }
        $py = Install-PortablePython
    }
    Write-Host "PYTHON_FOUND=true"
    Write-Host "PYTHON_PATH=$($py.Path)"
    Write-Host "PYTHON_VERSION=$($py.Version)"
    Write-Host "PYTHON_SOURCE=$($py.Source)"
    Write-Host "RUNTIME_DIR=$RuntimeDir"
    if ($DiscoverOnly) { exit 0 }

    $env:PYTHONUTF8 = "1"
    $env:PYTHONIOENCODING = "utf-8"
    if ($PipIndexUrl) { $env:TAS_PIP_INDEX_URL = $PipIndexUrl }
    if ($py.Source -match 'portable|private-runtime') { $env:TAS_PIP_NO_BUILD_ISOLATION = "1" }

    Write-Step "Installing repository from Gitee via remote_sync.py (per-file Git blob + release SHA-256 verification) to $Dest"
    $env:TAS_SETUP_ORCHESTRATED = "1"
    $tmpRemote = Join-Path ([IO.Path]::GetTempPath()) ("tas_remote_sync_" + [guid]::NewGuid().ToString("N") + ".py")
    if ($RemoteSyncPath) {
        if (-not (Test-Path -LiteralPath $RemoteSyncPath -PathType Leaf)) { throw "RemoteSyncPath not found: $RemoteSyncPath" }
        Copy-Item -LiteralPath $RemoteSyncPath -Destination $tmpRemote -Force
    } else {
        Save-Download "$rawBranch/remote_sync.py" $tmpRemote
    }
    if ($GiteeTokenFile) { $env:TAS_BOOTSTRAP_GITEE_TOKEN_FILE = $GiteeTokenFile }
    & $py.Path $tmpRemote install --dest $Dest
    $rc = $LASTEXITCODE
    if ($rc -ne 0) { throw "remote_sync.py install failed with exit code $rc" }

    Write-Step "Installing Python packages into project-owned writable runtime (no system Python changes)"
    $bootstrap = Join-Path $Dest "scripts\bootstrap_env.py"
    if (-not (Test-Path -LiteralPath $bootstrap -PathType Leaf)) { throw "bootstrap_env.py missing after install: $bootstrap" }
    $envJson = & $py.Path $bootstrap ensure --repo $Dest --groups core,cloud --json
    if ($LASTEXITCODE -ne 0) { throw "bootstrap_env.py ensure failed with exit code $LASTEXITCODE" }
    $envInfo = (($envJson -join "`n") | ConvertFrom-Json)
    $depsDir = [string]$envInfo.deps_dir
    if (-not $depsDir) { $depsDir = "" }
    Write-Host "  Python deps ready: source=$($envInfo.source) deps=$depsDir"
    if ($depsDir) {
        # Embeddable Python 的 ._pth 会忽略 PYTHONPATH；把项目专属依赖目录加入这个私有解释器
        # 的搜索路径，后续用户直接运行 "<portable>\python.exe -m tas ..." 也能找到依赖。
        $portablePth = Get-ChildItem -LiteralPath $RuntimeDir -Filter "python*._pth" -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($portablePth) {
            $pthLines = New-Object System.Collections.Generic.List[string]
            foreach ($ln in [IO.File]::ReadAllLines($portablePth.FullName)) { $pthLines.Add($ln) }
            if (-not ($pthLines | Where-Object { $_ -eq $depsDir })) {
                $pthLines.Add($depsDir)
                [IO.File]::WriteAllLines($portablePth.FullName, $pthLines, (New-Object System.Text.UTF8Encoding($false)))
            }
        }
    }

    Write-Step "Restoring and verifying sealed baseline in first-time environment"
    Push-Location -LiteralPath $Dest
    try {
        & $py.Path (Join-Path $Dest "scripts\bootstrap_baseline.py") init-environment
        if ($LASTEXITCODE -ne 0) { throw "bootstrap_baseline.py init-environment failed with exit code $LASTEXITCODE" }
    } finally { Pop-Location }

    $tokenImported = $false
    if ($GiteeTokenFile) {
        Write-Step "Importing Gitee token from private local file (value is never printed or stored in the repo)"
        $tokenArgs = @((Join-Path $Dest "scripts\configure_gitee_token.py"), "--repo", $Dest, "--source", $GiteeTokenFile)
        if ($GiteeUser) { $tokenArgs += @("--user", $GiteeUser) }
        & $py.Path @tokenArgs
        if ($LASTEXITCODE -ne 0) { throw "Gitee token import failed; token file was not accepted." }
        $tokenImported = $true
    }

    Write-Step "Running offline synthetic self-test with installed dependencies"
    $env:PYTHONPATH = if ($depsDir) { "$Dest;$depsDir" } else { "$Dest" }
    Push-Location -LiteralPath $Dest
    try {
        & $py.Path -m tas selftest
        if ($LASTEXITCODE -ne 0) { throw "synthetic self-test failed with exit code $LASTEXITCODE" }
        Write-Step "Manual checklist on this new environment (shown once per environment)"
        & $py.Path (Join-Path $Dest "scripts\setup_reminder.py") --repo $Dest
        if ($LASTEXITCODE -ne 0) { throw "setup reminder failed with exit code $LASTEXITCODE" }
    } finally { Pop-Location }

    Write-Host ""
    Write-Host "BOOTSTRAP_OK" -ForegroundColor Green
    Write-Host "  Python   : $($py.Path) (v$($py.Version), $($py.Source))"
    Write-Host "  Repo     : $Dest"
    Write-Host "  Deps     : $depsDir"
    Write-Host "  Token    : $(if ($tokenImported) { 'imported into private outside-repo credential file' } else { 'not imported; configure only when you need authenticated sync/publish' })"
    Write-Host "Next steps:"
    Write-Host "  1. Install Tongdaxin and download/update its market + financial data (default D:\app\new_tdx64; otherwise pass --tdx-root)."
    Write-Host "  2. If you need Gitee sync/publish, configure GITEE_USER/GITEE_TOKEN or run scripts\configure_gitee_token.py --source <private-file>."
    Write-Host "  3. cd `"$Dest`""
    Write-Host "     `"$($py.Path)`" scripts\session_start.py"
    exit 0
} catch {
    Write-Err $_.Exception.Message
    exit 1
} finally {
    foreach ($name in $savedEnv.Keys) {
        [Environment]::SetEnvironmentVariable($name, $savedEnv[$name], "Process")
    }
    if ($tmpRemote -and (Test-Path -LiteralPath $tmpRemote)) {
        Remove-Item -LiteralPath $tmpRemote -Force -ErrorAction SilentlyContinue
    }
}
