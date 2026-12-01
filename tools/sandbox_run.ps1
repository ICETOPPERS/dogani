# Windows Sandbox 안에서 도는 시험 (tools/sandbox.py 가 이 파일을 BOM 붙여 작업 폴더에 복사하고 로그인 때 실행)
#   -Mode install : 설치 → 실행 → 실행 중 덮어 설치 → 자동 업데이트식 설치(/RELAUNCH=1) → 제거, 결과는 result\result.txt
#   -Mode pc      : 설치해서 켜 둔 채로 둠 (다른 IP 의 PC 로 참여·방화벽 확인)
# Sandbox 는 닫으면 다 사라지므로 이 안에서는 마음대로 설치·삭제함
param([string]$Mode = "install")

$ErrorActionPreference = "Continue"
$Out = Join-Path $PSScriptRoot "result"
New-Item -ItemType Directory -Force $Out | Out-Null
$Log = Join-Path $Out "result.txt"
$Setup = Join-Path $PSScriptRoot "dogani-setup.exe"
$App = "$env:LOCALAPPDATA\Programs\dogani"
$Exe = "$App\dogani.exe"
$Cfg = "$env:APPDATA\dogani"
$RunKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
$Silent = @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-")
$script:Fails = 0

function Write-Result($line) {
    $line | Out-File $Log -Append -Encoding utf8
    Write-Host $line
}

function Test-Step($name, $ok, $detail = "") {
    if ($ok) { Write-Result "PASS $name" }
    else { $script:Fails++; Write-Result "FAIL $name  <- $detail" }
}

function Test-Port {
    try { $c = New-Object Net.Sockets.TcpClient; $c.Connect("127.0.0.1", 8765); $c.Close(); return $true }
    catch { return $false }
}

function Wait-Port($sec, $open = $true) {
    for ($i = 0; $i -lt $sec; $i++) {
        if ((Test-Port) -eq $open) { return $true }
        Start-Sleep 1
    }
    return $false
}

function Stop-Dogani {
    Get-Process dogani, QtWebEngineProcess -ErrorAction SilentlyContinue | Stop-Process -Force
    Wait-Port 30 $false | Out-Null
}

function Install-Dogani($name, $extra) {
    try {
        # -Wait 는 자식 프로세스까지 기다림 → /RELAUNCH=1 로 다시 띄운 dogani 가 꺼질 때까지 멈춤. 설치 파일만 기다림
        $p = Start-Process $Setup -ArgumentList ($Silent + $extra + "/LOG=$Out\$name.log") -PassThru -ErrorAction Stop
        $p.WaitForExit()
        return $p.ExitCode
    } catch {
        return "실행 못 함: $($_.Exception.Message)"
    }
}

function Write-Blocked {
    # 애플리케이션 제어(스마트 앱 컨트롤·WDAC)가 막았을 때 어떤 정책인지 남김
    Get-WinEvent -LogName "Microsoft-Windows-CodeIntegrity/Operational" -MaxEvents 5 -ErrorAction SilentlyContinue |
        Where-Object { $_.LevelDisplayName -ne "Information" -or $_.Id -in 3076, 3077, 3033, 3034 } |
        ForEach-Object { Write-Result "INFO 차단 기록 $($_.Id): $(($_.Message -split "`n")[0])" }
}

function Stop-Run($why) {
    Write-Result "중단: $why"
    "fail" | Out-File "$Out\DONE" -Encoding ascii
}

Write-Result "dogani Sandbox 시험 ($Mode) $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
$ci = Get-ItemProperty "HKLM:\SYSTEM\CurrentControlSet\Control\CI\Policy" -ErrorAction SilentlyContinue
Write-Result "INFO 스마트 앱 컨트롤 $($ci.VerifiedAndReputablePolicyState) (0 꺼짐, 1 켜짐, 2 평가 중)"
if ($ci.VerifiedAndReputablePolicyState -ne 0) {
    # 새로 설치한 윈도우(이 Sandbox 포함)는 스마트 앱 컨트롤이 켜져 있어 서명 없는 설치 파일을 막음
    # → 관리되는 회사 PC(꺼짐)와 같게 끄고 진행. 재부팅 대신 CiTool 로 정책을 다시 읽힘
    Set-ItemProperty "HKLM:\SYSTEM\CurrentControlSet\Control\CI\Policy" -Name VerifiedAndReputablePolicyState -Value 0
    CiTool.exe --refresh --json | Out-Null
    $ci = Get-ItemProperty "HKLM:\SYSTEM\CurrentControlSet\Control\CI\Policy" -ErrorAction SilentlyContinue
    Write-Result "INFO 스마트 앱 컨트롤을 끔 → $($ci.VerifiedAndReputablePolicyState)"
}
if (-not (Test-Path $Setup)) {
    Write-Result "설치 파일이 없어 최신 Release 를 받습니다."
    try {
        Invoke-WebRequest "https://github.com/ICETOPPERS/dogani/releases/latest/download/dogani-setup.exe" -OutFile $Setup -UseBasicParsing
    } catch {
        Test-Step "설치 파일 받기" $false $_.Exception.Message
        Write-Result "DONE"; "fail" | Out-File "$Out\DONE" -Encoding ascii; return
    }
}

# 공유 폴더에서 바로 실행하지 않고 Sandbox 로컬 디스크로 복사 (공유 폴더 탓인지 정책 탓인지 가르기)
$local = "$env:TEMP\dogani-setup.exe"
Copy-Item $Setup $local -Force
Unblock-File $local -ErrorAction SilentlyContinue
$Setup = $local

# 1. 처음 설치 (자동 실행 켬)
$code = Install-Dogani "install" @("/MERGETASKS=autostart")
Test-Step "설치 끝 (종료 코드 0)" ($code -eq 0) "종료 코드 $code"
if ($code -ne 0) {
    Write-Blocked
    return Stop-Run "설치 파일을 실행하지 못해 뒤 단계는 건너뜁니다."
}
Test-Step "dogani.exe 설치됨" (Test-Path $Exe) $Exe
Test-Step "자동 실행 등록" ($null -ne (Get-ItemProperty $RunKey -Name dogani -ErrorAction SilentlyContinue))
Test-Step "시작 메뉴 바로가기" (Test-Path "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\dogani.lnk")

# 2. 실행
Start-Process $Exe
Test-Step "실행 → 8765 응답 (120초 안)" (Wait-Port 120) "launcher.log 확인"
Test-Step "설정 폴더 생김" (Test-Path $Cfg) $Cfg

if ($Mode -eq "pc") {
    # 다른 PC 에서 이 Sandbox 의 dogani 로 붙을 수 있게 (방화벽 확인창 대신)
    # 버리는 Sandbox 라 방화벽을 통째로 끔 (확인창을 누를 사람이 없음)
    try {
        Set-NetFirewallProfile -All -Enabled False -ErrorAction Stop
        Write-Result "INFO Sandbox 방화벽 끔"
    } catch {
        Write-Result "INFO 방화벽 끄기 실패: $($_.Exception.Message)"
    }
    # 반대 방향: Sandbox → 이 PC (기본 게이트웨이 = 이 PC 의 vEthernet). 이 PC 에서 dogani·fake_pc 가 듣는 포트
    $gw = (Get-NetRoute -DestinationPrefix "0.0.0.0/0" -ErrorAction SilentlyContinue | Select-Object -First 1).NextHop
    foreach ($port in 8765, 8766, 8767) {
        $c = New-Object Net.Sockets.TcpClient
        $ok = $c.ConnectAsync($gw, $port).Wait(3000) -and $c.Connected
        $c.Close()
        Write-Result "INFO 이 Sandbox → $($gw):$port 접속 $ok"
    }
    $ip = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" }).IPAddress -join ", "
    Write-Result "이 Sandbox 주소: $ip  (포트 8765)"
    Write-Result "트레이에서 초대장을 만들거나, 이 PC 의 dogani 에 참여해 보세요. Sandbox 를 닫으면 모두 지워집니다."
    "ok" | Out-File "$Out\DONE" -Encoding ascii
    return
}

# 3. 실행 중에 설치 파일을 다시 실행 (사용자가 새 설치 파일을 그냥 실행한 경우를 조용히)
#    조용히 설치는 실행 중(AppMutex)이면 확인창 대신 그만둠(종료 코드 1). 화면 설치는 닫으라는 창이 뜸 → 사실만 남김
$code = Install-Dogani "overwrite" @()
$running = [bool](Get-Process dogani -ErrorAction SilentlyContinue)
Write-Result "INFO 실행 중 덮어 설치: 종료 코드 $code, 끝난 뒤 실행 중 $running, 포트 $(Test-Port)"
Test-Step "덮어 설치 뒤 exe 그대로 있음" (Test-Path $Exe)

# 4. 자동 업데이트식 설치: 런처가 먼저 꺼진 뒤 updater.setup_command 와 같은 인자 → 끝나면 다시 떠야 함
Stop-Dogani
$code = Install-Dogani "relaunch" @("/NOCANCEL", "/MERGETASKS=autostart", "/RELAUNCH=1")
Test-Step "자동 업데이트식 설치 끝" ($code -eq 0) "종료 코드 $code"
Test-Step "설치 뒤 dogani 다시 뜸 (120초 안)" (Wait-Port 120)
# launcher.log 는 런처가 실패했을 때만 씀 → 없어야 정상
Test-Step "런처 오류 기록 없음 (launcher.log)" (-not (Test-Path "$Cfg\launcher.log")) "result\launcher.log 확인"

# 5. 제거 (제거 프로그램은 임시 폴더로 자신을 복사하고 바로 끝나므로 파일이 없어질 때까지 기다림)
function Uninstall-Dogani($name) {
    (Start-Process "$App\unins000.exe" -ArgumentList @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/LOG=$Out\$name.log") -PassThru).WaitForExit()
    for ($i = 0; $i -lt 60 -and (Test-Path $Exe); $i++) { Start-Sleep 1 }
    Start-Sleep 2
}
# 켜 둔 채로 조용히 제거: 설치와 같이 실행 중(AppMutex)이면 그만둘 수 있음 → 사실만 남김
Uninstall-Dogani "uninstall-running"
Write-Result "INFO 켜 둔 채 제거: exe 남음 $(Test-Path $Exe), 실행 중 $([bool](Get-Process dogani -ErrorAction SilentlyContinue))"
Stop-Dogani
if (Test-Path $Exe) { Uninstall-Dogani "uninstall" }
Test-Step "제거: exe 없어짐" (-not (Test-Path $Exe))
Test-Step "제거: 자동 실행 항목 지움" ($null -eq (Get-ItemProperty $RunKey -Name dogani -ErrorAction SilentlyContinue))
Test-Step "제거: 실행 중인 dogani 없음" (-not (Get-Process dogani -ErrorAction SilentlyContinue))
Test-Step "제거 뒤 설정 폴더는 남음" (Test-Path $Cfg)

# 로그·설정 사본 (자동 업데이트로 받은 코드 태그는 launcher.log 에)
foreach ($f in "launcher.log", "setup.log", "dogani.json", "app\version.json", "app.rejected", "app.bad") {
    if (Test-Path "$Cfg\$f") { Copy-Item "$Cfg\$f" "$Out\$($f -replace '\\', '_')" }
}
Get-ChildItem $Cfg -ErrorAction SilentlyContinue | Select-Object Name, Length, LastWriteTime | Out-File "$Out\config-dir.txt" -Encoding utf8
Write-Result "끝: 실패 $script:Fails 개"
$(if ($script:Fails) { "fail" } else { "ok" }) | Out-File "$Out\DONE" -Encoding ascii
