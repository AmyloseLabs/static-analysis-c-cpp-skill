# 설치의 첫 단계. Python을 찾고, 없으면 휴대용 Python을 받은 뒤 setup.py를 실행한다.
# 사용법: powershell -NoProfile -File scripts\setup.ps1 check | install --yes | verify | uninstall
$ErrorActionPreference = 'Stop'
$Rest = @($args)
if ($Rest.Count -eq 0) { $Rest = @('check') }
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Data = [IO.File]::ReadAllText((Join-Path $Here '..\data\tools.json'), [Text.Encoding]::UTF8) | ConvertFrom-Json
if ($env:C_CHECK_HOME) { $Base = $env:C_CHECK_HOME } else { $Base = Join-Path $env:LOCALAPPDATA 'static-analysis-c-cpp-skill' }

function Test-Python([string]$Exe, [string[]]$Pre) {
    # Microsoft Store로 연결되는 가짜 python.exe를 걸러내기 위해 실제로 실행해 본다.
    try {
        $o = & $Exe @Pre -c "import sys;print(sys.version_info[0]*100+sys.version_info[1]);print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and [int]$o[0] -ge 308) { return [string]$o[1] }
    } catch { }
    return $null
}

function Find-Python {
    $own = Join-Path $Base ('tools\' + $Data.python.dir + '\python.exe')
    if ((Test-Path $own)) { $p = Test-Python $own @(); if ($p) { return $p } }
    if (Get-Command py -ErrorAction SilentlyContinue) { $p = Test-Python 'py' @('-3'); if ($p) { return $p } }
    foreach ($n in 'python', 'python3') {
        foreach ($c in @(Get-Command $n -All -CommandType Application -ErrorAction SilentlyContinue)) {
            $p = Test-Python $c.Source @(); if ($p) { return $p }
        }
    }
    foreach ($g in "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe", "$env:ProgramFiles\Python3*\python.exe") {
        foreach ($f in @(Get-ChildItem $g -ErrorAction SilentlyContinue | Sort-Object FullName -Descending)) {
            $p = Test-Python $f.FullName @(); if ($p) { return $p }
        }
    }
    return $null
}

$Py = Find-Python
if (-not $Py) {
    $t = $Data.python
    Write-Output ("Python 3.8 이상이 없다. 설치할 것: {0} {1}, 약 {2}MB, {3}" -f $t.name, $t.version, $t.size_mb, $t.license)
    Write-Output ("  받는 곳: " + $t.url)
    Write-Output ("  설치 위치: " + (Join-Path $Base 'tools'))
    if (-not ($Rest -contains 'install' -and $Rest -contains '--yes')) {
        Write-Output '설치하려면 승인받은 뒤 "install --yes"로 다시 실행한다. 나머지 도구는 Python을 설치한 뒤 확인한다.'
        exit 3
    }
    $Dir = Join-Path $Base ('tools\' + $t.dir)
    $Zip = Join-Path $Base 'download\python.zip'
    New-Item -ItemType Directory -Force (Split-Path $Zip) | Out-Null
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    $ProgressPreference = 'SilentlyContinue'
    Invoke-WebRequest -Uri $t.url -OutFile $Zip -UseBasicParsing -UseDefaultCredentials
    $h = (Get-FileHash $Zip -Algorithm SHA256).Hash.ToLower()
    if ($h -ne $t.sha256) { Remove-Item $Zip; throw "받은 파일의 SHA-256이 다르다: $h" }
    Expand-Archive -Path $Zip -DestinationPath $Dir -Force
    Remove-Item $Zip
    $Py = Test-Python (Join-Path $Dir 'python.exe') @()
    if (-not $Py) { throw '설치한 Python이 실행되지 않는다' }
    Write-Output "Python을 설치했다: $Py"
}
& $Py (Join-Path $Here 'setup.py') @Rest
exit $LASTEXITCODE
