@echo off
setlocal EnableExtensions DisableDelayedExpansion
title VeoVeo Desktop
pushd "%~dp0" || goto :folder
echo.
echo   VeoVeo  /  Desktop
echo.
echo Checking Docker Desktop...
if not exist "compose.yaml" goto :folder
rem Run built-in commands without changing PowerShell policy or installing tools.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -NonInteractive -Command ^
 "function Fail-Launch($message) { Write-Host $message -ForegroundColor Yellow; exit 1 };" ^
 "function Invoke-VeoCompose { docker.exe compose -p veoveo -f compose.yaml @args };" ^
 "if (!(Get-Command docker.exe -ErrorAction SilentlyContinue)) { Fail-Launch 'Install Docker Desktop for Windows from https://docs.docker.com/desktop/setup/install/windows-install/ and open it first.' };" ^
 "if (!(Get-Command curl.exe -ErrorAction SilentlyContinue)) { Fail-Launch 'Use a current version of Windows with curl.exe.' };" ^
 "docker.exe compose version | Out-Null; if ($LASTEXITCODE) { Fail-Launch 'Update Docker Desktop to a version with Docker Compose V2.' };" ^
 "$engine=$env:DOCKER_HOST; if (!$engine -or $env:DOCKER_CONTEXT) { $engine=docker.exe context inspect --format '{{.Endpoints.docker.Host}}' };" ^
 "if ($engine -notlike 'npipe://*') { Fail-Launch 'Select the local Docker Desktop context. Remote engines are unsupported.' };" ^
 "$os=docker.exe info --format '{{.OSType}}'; if ($LASTEXITCODE -or $os -ne 'linux') { Fail-Launch 'Open Docker Desktop with Linux containers. Wait for the engine and double-click again.' };" ^
 "Invoke-VeoCompose config --quiet; if ($LASTEXITCODE) { Fail-Launch 'Check compose.yaml and any local .env settings.' };" ^
 "$port='8099'; Invoke-VeoCompose config --environment | ForEach-Object {" ^
 " if ($_ -match '^VEOVEO_PORT=(.+)$') { $port=$Matches[1] };" ^
 " if ($_ -match '^VEO_LAN_CIDR=(.+)$' -and $Matches[1] -ne 'loopback') { Fail-Launch 'Use the original network deployment for LAN access.' };" ^
 " if ($_ -match '^(VEOVEO_BIND|VEO_LAN_IP)=(.+)$' -and $Matches[2] -ne '127.0.0.1') { Fail-Launch 'Desktop mode uses loopback. Manage network installations with their original Compose settings.' }" ^
 "}; if ($LASTEXITCODE) { Fail-Launch 'Update Docker Desktop and check your Compose configuration.' };" ^
 "if ($port -notmatch '^[1-9][0-9]{0,4}$' -or [int]$port -gt 65535) { Fail-Launch 'Set VEOVEO_PORT to a number from 1 to 65535.' };" ^
 "$url='http://127.0.0.1:'+$port+'/';" ^
 "$project=@(docker.exe ps -aq --filter label=com.docker.compose.project=veoveo); if ($LASTEXITCODE) { Fail-Launch 'Could not check existing installations in Docker Desktop.' };" ^
 "foreach ($id in $project) {" ^
 " $labels=docker.exe inspect --format '{{json .Config.Labels}}' $id | ConvertFrom-Json;" ^
 " if ($LASTEXITCODE -or $labels.'com.docker.compose.project.working_dir' -ne (Get-Location).Path) { Fail-Launch 'Another folder owns this VeoVeo installation. Start it from the original folder.' }" ^
 "};" ^
 "if ($project.Count) {" ^
 " Write-Host 'Opening your existing recorder...'; Invoke-VeoCompose start" ^
 "} else {" ^
 " $volumes=docker.exe volume ls -q --filter label=com.docker.compose.project=veoveo;" ^
 " if ($LASTEXITCODE -or $volumes) { Fail-Launch 'Cannot confirm a fresh install. Check Docker Desktop for existing VeoVeo volumes without containers.' };" ^
 " curl.exe -q --noproxy '*' --max-time 2 --silent $url | Out-Null; if (!$LASTEXITCODE) { Fail-Launch 'The web port is already in use. Check Docker Desktop or choose a free VEOVEO_PORT.' };" ^
 " Write-Host 'Preparing VeoVeo. The first build can take several minutes.';" ^
 " docker.exe compose -p veoveo -f compose.yaml up -d --build" ^
 "}; if ($LASTEXITCODE) { Fail-Launch 'Check the Docker Desktop messages above, available disk space, folder access and ports for web and UDP 8189.' };" ^
 "Write-Host 'Waiting for the local web interface...'; $ready=$false;" ^
 "for ($try=0; $try -lt 60; $try++) {" ^
 " $published=Invoke-VeoCompose port web 8099 2>$null;" ^
 " if ($published -eq ('127.0.0.1:'+$port)) {" ^
 "  $page=curl.exe -q --noproxy '*' --max-time 2 --silent $url;" ^
 "  if (!$LASTEXITCODE -and $page -match '<title>VeoVeo</title>') { $ready=$true; break }" ^
 " }; Start-Sleep -Seconds 1" ^
 "}; if (!$ready) { Fail-Launch 'Web interface not ready. Check the web logs in Docker Desktop and confirm the original port.' };" ^
 "Write-Host ('VeoVeo is ready at '+$url);" ^
 "if (Test-Path -LiteralPath 'setup\VeoVeo-Setup.txt' -PathType Leaf) {" ^
 " Write-Host 'Use the one-time code in setup\VeoVeo-Setup.txt. Keep it private.';" ^
 " Start-Process -FilePath explorer.exe -ArgumentList ('/select,'+[char]34+(Join-Path (Get-Location).Path 'setup\VeoVeo-Setup.txt')+[char]34)" ^
 "}; try { Start-Process -FilePath $url -ErrorAction Stop } catch { Fail-Launch 'Open the address above in your browser.' }; exit 0"
if errorlevel 1 goto :failed
popd
exit /b 0

:folder
echo Extract the complete VeoVeo download first. Keep the launcher beside compose.yaml.
:failed
echo See START-HERE.md or docs\DESKTOP.md for help.
pause
exit /b 1
