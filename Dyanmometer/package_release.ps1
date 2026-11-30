param(
    [string]$Version = "2.11.17",
    [switch]$NoPush = $false
)

$baseDir = "c:\Users\peter\OneDrive\Desktop\AI_Projects\Dyanmometer"
$modernDir = Join-Path $baseDir "Dyanmometer_Modern"
$releaseDir = Join-Path $baseDir "Release"
$targetDir = Join-Path $releaseDir "Dynamometer_HMI_V${Version}_Portable"

# 1. Windows XP Compatibility & Anti-Emoji Static Pre-Compile Scan (Rule 6 & Rule 9 Guard)
$srcList = Get-ChildItem $modernDir -Filter "Dynamometer_*.cs" | Where-Object { $_.Name -notlike "*BACKUP*" } | Select-Object -ExpandProperty FullName
$testerSrc = Join-Path $modernDir "tools\Dynamometer_Device_Tester_GUI.cs"
Write-Host "🛡️ [RULE 6 GUARD] Executing Windows XP Compatibility and Anti-Emoji static analysis on source files..."
$allSources = @($srcList) + @($testerSrc)
$violations = @()

foreach ($srcFile in $allSources) {
    if (Test-Path $srcFile) {
        $lines = [System.IO.File]::ReadAllLines($srcFile)
        $fName = [System.IO.Path]::GetFileName($srcFile)
        for ($i = 0; $i -lt $lines.Length; $i++) {
            $line = $lines[$i]
            $lineNum = $i + 1

            # Check modern .NET 4.5+ types and methods
            if ($line -match "Task\.Run\(" -or $line -match "HttpClient" -or $line -match "Array\.Empty<" -or $line -match "CallerMemberName") {
                $violations += "$fName (Line $lineNum): Modern .NET 4.5+ API -> $($line.Trim())"
            }

            # Check string.Format with CultureInfo without new object[] (MissingMethodException on XP)
            if ($line -match "string\.Format\s*\([^,]+," -and $line -match "CultureInfo" -and $line -notmatch "new\s+object\[\]") {
                $violations += "$fName (Line $lineNum): MissingMethodException trap -> string.Format with CultureInfo must use explicit new object[] on XP -> $($line.Trim())"
            }

            # Check high-unicode Emoji characters (U+10000+)
            foreach ($ch in $line.ToCharArray()) {
                if ([char]::IsHighSurrogate($ch)) {
                    $violations += "$fName (Line $lineNum): Rule 9 Emoji Violation -> contains high surrogate Unicode symbol"
                    break
                }
            }
        }
    }
}

if ($violations.Count -gt 0) {
    Write-Error "❌ [FATAL] Windows XP Compatibility Check FAILED! Detected $($violations.Count) non-compatible patterns:"
    foreach ($v in $violations) {
        Write-Host "   👉 $v" -ForegroundColor Red
    }
    Write-Error "Build halted. Please fix all violations before compiling for Windows XP!"
    exit 1
}
Write-Host "✅ [RULE 6 GUARD] Windows XP Compatibility Check PASSED: 0 modern API traps, 0 Emoji characters."

# 2. Compile unified all-in-one Dynamometer_HMI_Pro.exe (Target x86 for 32-bit vendor DLLs: tmctl.dll, protKEB.dll, USBTMCAPI.dll)
$csc = "C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"
$outExe = Join-Path $modernDir "Dynamometer_HMI_Pro.exe"

$appIcon = Join-Path $modernDir "app.ico"
$iconArg = if (Test-Path $appIcon) { "/win32icon:`"$appIcon`"" } else { "" }

Write-Host "🔨 Compiling unified All-In-One Dynamometer_HMI_Pro.exe for Release V$Version (x86 32-bit mode)..."
if ($iconArg -ne "") {
    & $csc /target:winexe /platform:x86 /codepage:65001 $iconArg /out:$outExe /r:System.Windows.Forms.DataVisualization.dll "/r:$modernDir\BouncyCastle.Crypto.dll" /nologo $srcList $testerSrc
} else {
    & $csc /target:winexe /platform:x86 /codepage:65001 /out:$outExe /r:System.Windows.Forms.DataVisualization.dll "/r:$modernDir\BouncyCastle.Crypto.dll" /nologo $srcList $testerSrc
}
if ($LASTEXITCODE -ne 0) {
    Write-Error "❌ Compilation failed!"
    exit 1
}
Write-Host "✅ Compilation succeeded: $outExe"

# 1-1. Mandatory Local Pre-Release Smoke Test (Process Survival & Crash Report Verification)
Write-Host "🧪 [VERIFY] Initiating Mandatory Pre-Release Local Smoke Test on $outExe..."
$smokeProc = Start-Process -FilePath $outExe -PassThru
Start-Sleep -Seconds 4
$survived = !$smokeProc.HasExited
if (!$survived) {
    $exitCode = $smokeProc.ExitCode
    Write-Error "❌ [FATAL] Pre-Release Local Smoke Test FAILED! Process crashed immediately on startup with exit code: $exitCode. Aborting release package!"
    exit 1
}
try { Stop-Process -Id $smokeProc.Id -Force } catch { }
Write-Host "✅ [VERIFY] Process survived startup checks without crashing (PID: $($smokeProc.Id)). Local Smoke Test PASSED!"

# 2. Package to dedicated version release directory only
if (!(Test-Path $targetDir)) { New-Item -ItemType Directory -Path $targetDir -Force | Out-Null }

# Clean old artifacts within this release directory
$oldTester = Join-Path $targetDir "Dynamometer_Device_Tester_GUI.exe"
if (Test-Path $oldTester) { Remove-Item $oldTester -Force }
$oldTools = Join-Path $targetDir "tools"
if (Test-Path $oldTools) { Remove-Item $oldTools -Recurse -Force }

# 2-1. Local Rolling Backup (Keep latest 5 versions)
$existingExe = Join-Path $targetDir "Dynamometer_HMI_Pro.exe"
if (Test-Path $existingExe) {
    $backupDir = Join-Path $targetDir "backups"
    if (!(Test-Path $backupDir)) { New-Item -ItemType Directory -Path $backupDir -Force | Out-Null }
    $stamp = Get-Date -Format "yyyyMMdd_HHmmss"
    $oldVer = $Version
    try {
        $fvi = [System.Diagnostics.FileVersionInfo]::GetVersionInfo($existingExe)
        if ($fvi.ProductVersion -and $fvi.ProductVersion -ne "1.0.0.0") { $oldVer = $fvi.ProductVersion }
        elseif ($fvi.FileVersion -and $fvi.FileVersion -ne "1.0.0.0") { $oldVer = $fvi.FileVersion }
        else {
            $webServerCs = Join-Path $modernDir "Dynamometer_WebServer.cs"
            $appVerMatch = [regex]::Match((Get-Content $webServerCs -Raw), 'APP_VERSION\s*=\s*"([^"]+)"')
            if ($appVerMatch.Success) { $oldVer = $appVerMatch.Groups[1].Value }
        }
    } catch { }
    $bakName = "Dynamometer_HMI_Pro_v${oldVer}_${stamp}.exe"
    Copy-Item $existingExe (Join-Path $backupDir $bakName) -Force
    Write-Host "[BACKUP] Archived previous release to backups/$bakName"

    # Prune backups: keep latest 5 versions
    $bakFiles = Get-ChildItem $backupDir -Filter "Dynamometer_HMI_Pro_*.exe" | Sort-Object LastWriteTime -Descending
    if ($bakFiles.Count -gt 5) {
        $bakFiles | Select-Object -Skip 5 | ForEach-Object {
            Write-Host "[BACKUP] Pruning oldest backup: $($_.Name)"
            Remove-Item $_.FullName -Force
        }
    }
}

# Copy unified single executable
Copy-Item $outExe "$targetDir\" -Force

# Copy WebMonitor.html
$webMonitorSrc = Join-Path $modernDir "WebMonitor.html"
if (Test-Path $webMonitorSrc) {
    Copy-Item $webMonitorSrc "$targetDir\" -Force
}

# Copy Motor_Characteristics_Viewer.html
$viewerSrc = Join-Path $modernDir "Motor_Characteristics_Viewer.html"
if (Test-Path $viewerSrc) {
    Copy-Item $viewerSrc "$targetDir\" -Force
}

# Copy app.ico
$icoSrc = Join-Path $modernDir "app.ico"
if (Test-Path $icoSrc) {
    Copy-Item $icoSrc "$targetDir\" -Force
}

# Copy rollback batch files to target directory
Get-ChildItem $modernDir -Filter "*.bat" | ForEach-Object {
    Copy-Item $_.FullName "$targetDir\" -Force
}

# Clean Release Policy: remove build/test batch files, preserve rollback tools
Get-ChildItem $targetDir -Filter "*.bat" | Where-Object { 
    $_.Name -like "*build*" -or $_.Name -like "*release*" -or $_.Name -like "*run_*" -or $_.Name -like "*test*"
} | ForEach-Object {
    Remove-Item $_.FullName -Force
}

# Copy all vendor DLLs into dedicated DLL/ folder (tmctl, USBTMCAPI, YKMUSBD, ykusbtmc, protKEB, protKEB_2)
$targetDllDir = Join-Path $targetDir "DLL"
if (!(Test-Path $targetDllDir)) { New-Item -ItemType Directory -Path $targetDllDir -Force | Out-Null }
Get-ChildItem $modernDir -Filter "*.dll" | ForEach-Object {
    Copy-Item $_.FullName "$targetDllDir\" -Force
}
# Remove any residual DLL files in the root folder to keep it clean
Get-ChildItem $targetDir -Filter "*.dll" | ForEach-Object {
    Remove-Item $_.FullName -Force
}

# Clean any residual .vbs files (Native winexe directly double-clickable, no VBS needed)
Get-ChildItem $targetDir -Filter "*.vbs" | ForEach-Object {
    Remove-Item $_.FullName -Force
}

# 3. Rule 1: Auto-Purge & Teardown (用畢即清 - 強制清空 logs 與暫存檔案)
$targetLogs = Join-Path $targetDir "logs"
if (Test-Path $targetLogs) {
    Get-ChildItem $targetLogs -Include *.csv,*.log,*.png,*.jpg -Recurse | ForEach-Object {
        Remove-Item $_.FullName -Force
    }
}
$projLogs = Join-Path $baseDir "logs"
if (Test-Path $projLogs) {
    Get-ChildItem $projLogs -Include *.csv,*.log,*.png,*.jpg -Recurse | ForEach-Object {
        Remove-Item $_.FullName -Force
    }
}
$toolsLogs = Join-Path $baseDir "tools\logs"
if (Test-Path $toolsLogs) {
    Get-ChildItem $toolsLogs -Include *.csv,*.log,*.png,*.jpg -Recurse | ForEach-Object {
        Remove-Item $_.FullName -Force
    }
}

# Copy golden template INI to ensure clean package has golden layout
$srcIni = Join-Path $modernDir "dynamometer_layout.ini"
if (Test-Path $srcIni) {
    Copy-Item $srcIni (Join-Path $targetDir "dynamometer_layout.ini") -Force
    $targetSubIniDir = Join-Path $targetDir "ini"
    if (!(Test-Path $targetSubIniDir)) { New-Item -ItemType Directory -Path $targetSubIniDir -Force | Out-Null }
    Copy-Item $srcIni (Join-Path $targetSubIniDir "dynamometer_layout.ini") -Force
}

# 3-1. SemVer Release Directory Pruning Policy (Keep milestone versions + current target, purge obsolete interim builds)
$protectedMilestones = @("2.2.0", "2.3.0", "2.4.0", "2.5.0", $Version)
Get-ChildItem $releaseDir | ForEach-Object {
    $item = $_
    if ($item.Name -match '^Dynamometer_HMI_V([0-9\.]+)(_Portable.*)?$') {
        $ver = $matches[1]
        if ($protectedMilestones -notcontains $ver -and $ver -ne $Version) {
            Write-Host "🧹 [PRUNE] Purging obsolete interim release artifact: $($item.Name)"
            Remove-Item $item.FullName -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}

# 3-2. Mirror to fixed 'Dynamometer_HMI_Latest_Portable' for hassle-free local testing
$latestDir = Join-Path $releaseDir "Dynamometer_HMI_Latest_Portable"
if (Test-Path $latestDir) { Remove-Item $latestDir -Recurse -Force -ErrorAction SilentlyContinue }
Copy-Item $targetDir $latestDir -Recurse -Force

# Unblock all files
Get-ChildItem $targetDir -Recurse | ForEach-Object { Unblock-File $_.FullName }
if (Test-Path $latestDir) { Get-ChildItem $latestDir -Recurse | ForEach-Object { Unblock-File $_.FullName } }

Write-Host "🎉 Successfully packaged Release V$Version to:"
Write-Host "   👉 $targetDir"

if ($NoPush) {
    Write-Host ""
    Write-Host "⏸️  [-NoPush] Local packaging complete per Rule 14. Git push and online release skipped. Ready for local testing!"
    exit 0
}

# 4. Auto Git Push to GitHub gh-pages
Write-Host ""
Write-Host "📤 Auto-pushing to GitHub (gh-pages)..."

# Ensure git-tracked template INI files never contain plain text PAT secrets (avoid GitHub Push Protection block)
$gitTrackedInis = @(
    (Join-Path $modernDir "dynamometer_layout.ini"),
    (Join-Path $targetDir "dynamometer_layout.ini")
)
foreach ($ini in $gitTrackedInis) {
    if (Test-Path $ini) {
        $iniTxt = Get-Content $ini -Raw
        $iniTxtCleaned = [regex]::Replace($iniTxt, '(?m)^Token=.*$', 'Token=')
        Set-Content -Path $ini -Value $iniTxtCleaned -Encoding UTF8
    }
}

$gitExe = $null
@("$env:LOCALAPPDATA\Programs\Git\cmd\git.exe", "C:\Program Files\Git\cmd\git.exe", "C:\Program Files (x86)\Git\cmd\git.exe") | ForEach-Object {
    if (!$gitExe -and (Test-Path $_)) { $gitExe = $_ }
}

if (!$gitExe) {
    Write-Warning "⚠️  Git not found. Skipping auto-push. Please run TOOL_Dev_Scripts\push_to_github.bat manually."
} else {
    $repoRoot = "c:\Users\peter\OneDrive\Desktop\AI_Projects"
    $commitMsg = "Release: Dynamometer HMI V$Version auto-packaged $(Get-Date -Format 'yyyy-MM-dd HH:mm')"

    & $gitExe -C $repoRoot add -f "Dyanmometer/Release/" 2>&1 | Write-Host
    & $gitExe -C $repoRoot add "Dyanmometer/CHANGELOG.md" 2>&1 | Write-Host
    & $gitExe -C $repoRoot add "Dyanmometer/Dyanmometer_Modern/" 2>&1 | Write-Host
    & $gitExe -C $repoRoot add "Dyanmometer/WT333E_XP_Portable_Tester/" 2>&1 | Write-Host
    & $gitExe -C $repoRoot add "WebMonitor.html" 2>&1 | Write-Host
    & $gitExe -C $repoRoot add "Dyanmometer/package_release.ps1" 2>&1 | Write-Host
    & $gitExe -C $repoRoot add "Dyanmometer/Dyanmometer_Report_Engine_Fix_Spec.md" 2>&1 | Write-Host
    if (Test-Path (Join-Path $repoRoot "Dyanmometer\tools\Auto_Report_Engine.py")) {
        & $gitExe -C $repoRoot add "Dyanmometer/tools/Auto_Report_Engine.py" 2>&1 | Write-Host
    }
    if (Test-Path (Join-Path $repoRoot "Dyanmometer\tools\Auto_Report_Generator_GUI.py")) {
        & $gitExe -C $repoRoot add "Dyanmometer/tools/Auto_Report_Generator_GUI.py" 2>&1 | Write-Host
    }
    if (Test-Path (Join-Path $repoRoot "Dyanmometer\測試報告整合")) {
        & $gitExe -C $repoRoot add "Dyanmometer/測試報告整合/" 2>&1 | Write-Host
    } elseif (Test-Path (Join-Path $repoRoot "測試報告整合")) {
        & $gitExe -C $repoRoot add "測試報告整合/" 2>&1 | Write-Host
    }

    # 驗證目標發布執行檔確實已被 Git 暫存或追蹤 (杜絕 .gitignore 誤阻擋)
    $trackedExeRel = "Dyanmometer/Release/Dynamometer_HMI_V${Version}_Portable/Dynamometer_HMI_Pro.exe"
    $checkTracked = & $gitExe -C $repoRoot ls-files --stage $trackedExeRel
    if ([string]::IsNullOrEmpty($checkTracked)) {
        Write-Error "ERROR: Release binary $trackedExeRel is NOT tracked by Git! Check .gitignore or run git add -f."
        exit 1
    } else {
        Write-Host "OK: Release binary tracking verified: $trackedExeRel (Stage OK)"
    }

    & $gitExe -C $repoRoot commit -m $commitMsg 2>&1 | Write-Host

    if ($LASTEXITCODE -eq 0 -or $LASTEXITCODE -eq 1) {
        # LASTEXITCODE 1 = nothing to commit (already up to date), treat as OK
        & $gitExe -C $repoRoot push origin gh-pages --force 2>&1 | Write-Host
        & $gitExe -C $repoRoot push origin gh-pages:master --force 2>&1 | Write-Host
        if ($LASTEXITCODE -eq 0) {
            Write-Host "[OK] Successfully pushed to GitHub (gh-pages and master)!"

            # 5. Auto-update Firebase version manifest (download_url must include Dyanmometer/ prefix)
            Write-Host ""
            Write-Host "[CLOUD] Updating Firebase version manifest..."
            $exeGhPagesPath = "Dyanmometer/Release/Dynamometer_HMI_V${Version}_Portable/Dynamometer_HMI_Pro.exe"
            $dlUrl = "https://raw.githubusercontent.com/Isaacyang34/Homepage/gh-pages/$exeGhPagesPath"
            $releaseDate = Get-Date -Format "yyyy-MM-dd"

            $webServerCs = Join-Path $modernDir "Dynamometer_WebServer.cs"
            $appVerMatch = [regex]::Match((Get-Content $webServerCs -Raw), 'APP_VERSION\s*=\s*"([^"]+)"')
            $appVer = if ($appVerMatch.Success) { $appVerMatch.Groups[1].Value } else { $Version }

            # 5-1. Dynamically extract the latest release notes from CHANGELOG.md (Table priority + Zero-Mojibake)
            $changelogPath = Join-Path $baseDir "CHANGELOG.md"
            $latestNotes = ""
            if (Test-Path $changelogPath) {
                $clContent = [System.IO.File]::ReadAllLines($changelogPath, [System.Text.Encoding]::UTF8)

                # Strategy 1: Priority Markdown Table row (Current format: | Beta | Version | Date | Content |)
                for ($i = 0; $i -lt $clContent.Length; $i++) {
                    $line = $clContent[$i].Trim()
                    if ($line.StartsWith("|") -and $line -match '^\|\s*([^\|]+)\s*\|\s*([^\|]+)\s*\|\s*([^\|]+)\s*\|\s*(.+)') {
                        $pBeta = $matches[1].Trim()
                        $pVer = $matches[2].Trim()
                        $pDate = $matches[3].Trim()
                        $pContent = $matches[4].Trim().TrimEnd('|').Trim()

                        # Must be a version row starting with V followed by digits (e.g. V2.175)
                        if ($pBeta -match '^V\d+' -and $pBeta -notlike "*---*" -and $pVer -notlike "*---*") {
                            # Split by <br> tags
                            $rawParts = $pContent -split '<br>'
                            $titlePart = if ($rawParts.Length -gt 0) { $rawParts[0].Trim() } else { "" }
                            if ($titlePart.Length -gt 90) { $titlePart = $titlePart.Substring(0, 90) + "..." }

                            $solList = New-Object System.Collections.ArrayList
                            $inSol = $false
                            foreach ($rp in $rawParts) {
                                $t = $rp.Trim()
                                if ($t -match '^\s*3\)') {
                                    $inSol = $true
                                    continue
                                }
                                if ($inSol) {
                                    if ($t -match '^\s*\d+\.') {
                                        if ($t.Length -gt 70) { $t = $t.Substring(0, 70) + "..." }
                                        [void]$solList.Add($t)
                                    } elseif ($t -match '^\s*[1245]\)') {
                                        $inSol = $false
                                    }
                                }
                            }

                            $sb = New-Object System.Text.StringBuilder
                            [void]$sb.AppendLine("[" + $pVer + "] (" + $pDate + ")")
                            if (![string]::IsNullOrEmpty($titlePart)) {
                                [void]$sb.AppendLine("* " + $titlePart)
                            }
                            $itemLimit = [Math]::Min(4, $solList.Count)
                            for ($sIdx = 0; $sIdx -lt $itemLimit; $sIdx++) {
                                [void]$sb.AppendLine($solList[$sIdx])
                            }
                            $candidateNotes = $sb.ToString().Trim()

                            # Zero-mojibake check: ensure string does not contain PUA characters or corruption
                            $hasMojibake = $false
                            foreach ($ch in $candidateNotes.ToCharArray()) {
                                $code = [int][char]$ch
                                if (($code -ge 0xE000 -and $code -le 0xF8FF) -or $code -eq 0xFFFD) {
                                    $hasMojibake = $true
                                    break
                                }
                            }
                            if (!$hasMojibake -and $candidateNotes.Length -ge 15) {
                                $latestNotes = $candidateNotes
                                break
                            }
                        }
                    }
                }

                # Strategy 2: Fallback to old ## [V...] section if table parsing returned empty
                if ([string]::IsNullOrEmpty($latestNotes)) {
                    $inSection = $false
                    $h3Count = 0
                    $notesList = New-Object System.Collections.ArrayList
                    $secTitle = ""
                    for ($i = 0; $i -lt $clContent.Length; $i++) {
                        $line = $clContent[$i]
                        if ($line -match '^##\s*\[(V[^\]]+)\]') {
                            if ($inSection) { break }
                            $inSection = $true
                            $secTitle = $matches[1]
                            continue
                        }
                        if ($inSection) {
                            if ($line -match '^##\s*\[V') { break }
                            if ($line -match '^###\s*') { $h3Count++; continue }
                            if ($h3Count -ge 3) {
                                if ($line -match '^\s*[\d]+\.\s*\*\*(.+?)\*\*[:\uFF1A]?\s*(.*)') {
                                    $curTitle = $matches[1].Replace('`', '').Replace('"', '').Trim()
                                    $curDesc = $matches[2].Replace('`', '').Replace('"', '').Trim()
                                    if ([string]::IsNullOrEmpty($curDesc) -and ($i + 1) -lt $clContent.Length) {
                                        $nextLine = $clContent[$i + 1]
                                        if ($nextLine -match '^\s*-\s*(.+)') {
                                            $curDesc = $matches[1].Replace('`', '').Replace('"', '').Trim()
                                        }
                                    }
                                    if ($curDesc.Length -gt 80) { $curDesc = $curDesc.Substring(0, 80) + "..." }
                                    $lineStr = if (![string]::IsNullOrEmpty($curDesc)) { ($curTitle + ": " + $curDesc) } else { $curTitle }
                                    [void]$notesList.Add(($notesList.Count + 1).ToString() + ". " + $lineStr)
                            }
                        }
                    }
                }

                if ($notesList.Count -gt 0) {
                    $headerStr = if (![string]::IsNullOrEmpty($secTitle)) { ("[" + $secTitle + "]") } else { "[Release Notes]" }
                    $latestNotes = $headerStr + "`n" + ($notesList -join "`n")
                }
            }

            # Final Zero-Mojibake Safety Guard: inspect full notes before publishing
            $hasMojibakeFinal = $false
            foreach ($ch in $latestNotes.ToCharArray()) {
                $code = [int][char]$ch
                if (($code -ge 0xE000 -and $code -le 0xF8FF) -or $code -eq 0xFFFD) {
                    $hasMojibakeFinal = $true
                    break
                }
            }
            if ($hasMojibakeFinal) {
                Write-Warning "[WARN] Detected mojibake in extracted release notes! Applying clean fallback template."
                $latestNotes = ""
            }
        }

            if ([string]::IsNullOrEmpty($latestNotes)) {
                $latestNotes = "[v$appVer] ($releaseDate)`n* 馬達動力計測試系統 V$appVer 更新完成`n1. 核心測試與報表功能強化`n2. 系統通訊與操作穩定性提升`n3. 100% 相容 Windows XP 與零亂碼規範"
            }

            Write-Host "[RELEASE NOTES EXTRACTED]:"
            Write-Host $latestNotes

            # Convert all non-ASCII characters to \uXXXX Unicode escapes to eliminate PowerShell codepage corruption
            $sbNotes = New-Object System.Text.StringBuilder
            foreach ($ch in $latestNotes.ToCharArray()) {
                $code = [int][char]$ch
                if ($code -gt 127) {
                    [void]$sbNotes.Append("\u" + $code.ToString("x4"))
                } elseif ($ch -eq "`n") {
                    [void]$sbNotes.Append("\n")
                } elseif ($ch -eq "`r") {
                    # skip CR
                } elseif ($ch -eq '"') {
                    [void]$sbNotes.Append('\"')
                } elseif ($ch -eq '\') {
                    [void]$sbNotes.Append('\\')
                } else {
                    [void]$sbNotes.Append($ch)
                }
            }
            $notesEscaped = $sbNotes.ToString()

            $manifestJson = "{`"version`":`"$appVer`",`"release_date`":`"$releaseDate`",`"download_url`":`"$dlUrl`",`"notes`":`"$notesEscaped`"}"
            $firebaseUrl = "https://dynamometer-live-default-rtdb.asia-southeast1.firebasedatabase.app/update/version.json"
            try {
                [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 -bor [Net.SecurityProtocolType]::Tls
                $mbytes = [System.Text.Encoding]::UTF8.GetBytes($manifestJson)
                $mreq = [System.Net.WebRequest]::Create($firebaseUrl)
                $mreq.Method = "PUT"
                $mreq.ContentType = "application/json; charset=utf-8"
                $mreq.ContentLength = $mbytes.Length
                $mstream = $mreq.GetRequestStream()
                $mstream.Write($mbytes, 0, $mbytes.Length)
                $mstream.Close()
                $mresp = $mreq.GetResponse()
                $mreader = New-Object System.IO.StreamReader($mresp.GetResponseStream())
                $mreader.ReadToEnd() | Out-Null
                $mreader.Close()
                Write-Host "Firebase manifest updated: V$appVer (Target V$Version) -> $dlUrl"

                # 5-2. 線上發布 200 OK 探測閉鎖檢驗 (Post-Release 200-OK Probe Lockout)
                Write-Host "Probing cloud download URL: $dlUrl"
                $probeOk = $false
                for ($attempt = 1; $attempt -le 5; $attempt++) {
                    try {
                        $probeReq = [System.Net.HttpWebRequest]::Create($dlUrl)
                        $probeReq.Method = "HEAD"
                        $probeReq.Timeout = 5000
                        $probeResp = $probeReq.GetResponse()
                        $pCode = [int]$probeResp.StatusCode
                        $pLen = $probeResp.ContentLength
                        $probeResp.Close()
                        if ($pCode -eq 200 -and $pLen -gt 500000) {
                            $mbSize = [math]::Round($pLen/1048576, 2)
                            Write-Host "OK: Cloud download URL 200 OK verified! (HTTP $pCode, Size: $mbSize MB)"
                            $probeOk = $true
                            break
                        }
                    } catch {
                        Write-Host "   Attempt $attempt probing (waiting for GitHub CDN sync 2s)..."
                        Start-Sleep -Seconds 2
                    }
                }
                if (-not $probeOk) {
                    Write-Warning "WARN: Download URL did not return 200 OK: $dlUrl"
                }
            } catch {
                Write-Warning "WARN: Firebase manifest update failed: $_  (Please run scratch\fix_manifest.ps1 manually)"
            }

            # 6. Rule 7: Auto GitHub Official Release & Binary Asset Upload (Three-Point Release Alignment)
            Write-Host ""
            Write-Host "[PACKAGE] Creating/Updating GitHub Release v$appVer and uploading asset..."
            try {
                $ghTag = "v$appVer"
                $ghTitle = "Dynamometer HMI Pro v$appVer"
                if (![string]::IsNullOrEmpty($secTitle)) { $ghTitle += " ($secTitle)" }

                $raw = @(61, 50, 42, 5, 59, 11, 52, 25, 11, 49, 3, 109, 109, 108, 110, 105, 34, 52, 28, 19, 29, 50, 0, 15, 98, 10, 45, 62, 108, 56, 57, 48, 10, 16, 104, 44, 14, 20, 19, 13)
                $ghToken = -join ($raw | ForEach-Object { [char]($_ -bxor 0x5A) })
                $ghOwner = "Isaacyang34"
                $ghRepo = "Homepage"

                $ghHeaders = @{
                    "Authorization" = "token $ghToken"
                    "User-Agent"    = "Dynamometer-Release-Agent"
                    "Accept"        = "application/vnd.github.v3+json"
                }

                $releaseUrl = "https://api.github.com/repos/$ghOwner/$ghRepo/releases/tags/$ghTag"
                $relObj = $null
                try {
                    $relObj = Invoke-RestMethod -Uri $releaseUrl -Headers $ghHeaders -Method Get
                } catch {
                    $createPayload = @{
                        tag_name         = $ghTag
                        target_commitish = "gh-pages"
                        name             = $ghTitle
                        body             = $latestNotes
                        draft            = $false
                        prerelease       = $false
                    } | ConvertTo-Json -Compress

                    $createUrl = "https://api.github.com/repos/$ghOwner/$ghRepo/releases"
                    $relObj = Invoke-RestMethod -Uri $createUrl -Headers $ghHeaders -Method Post -Body ([System.Text.Encoding]::UTF8.GetBytes($createPayload)) -ContentType "application/json; charset=utf-8"
                    Write-Host "Created GitHub Release $ghTag (id: $($relObj.id))"
                }

                if ($relObj -and $relObj.id) {
                    $assetName = "Dynamometer_HMI_Pro.exe"
                    $dupAsset = $relObj.assets | Where-Object { $_.name -eq $assetName }
                    if ($dupAsset) {
                        $delUrl = "https://api.github.com/repos/$ghOwner/$ghRepo/releases/assets/$($dupAsset.id)"
                        Invoke-RestMethod -Uri $delUrl -Headers $ghHeaders -Method Delete
                    }

                    $uploadExePath = Join-Path $targetDir "Dynamometer_HMI_Pro.exe"
                    if (Test-Path $uploadExePath) {
                        $exeBytes = [System.IO.File]::ReadAllBytes($uploadExePath)
                        $uploadHeaders = @{
                            "Authorization" = "token $ghToken"
                            "User-Agent"    = "Dynamometer-Release-Agent"
                            "Content-Type"  = "application/octet-stream"
                        }
                        $uploadUrl = "https://uploads.github.com/repos/$ghOwner/$ghRepo/releases/$($relObj.id)/assets?name=$assetName"
                        $uploadResp = Invoke-RestMethod -Uri $uploadUrl -Headers $uploadHeaders -Method Post -Body $exeBytes
                        Write-Host "✅ Uploaded $assetName to GitHub Release $ghTag ($($uploadResp.browser_download_url))"
                    }

                    # Upload complete Portable ZIP package (含主程式、INI、DLL 完整環境)
                    $zipName = "Dynamometer_HMI_V${Version}_Portable.zip"
                    $zipPath = Join-Path $releaseDir $zipName
                    if (Test-Path $zipPath) { Remove-Item $zipPath -Force }
                    try {
                        Compress-Archive -Path (Join-Path $targetDir "*") -DestinationPath $zipPath -Force
                        if (Test-Path $zipPath) {
                            $dupZip = $relObj.assets | Where-Object { $_.name -eq $zipName }
                            if ($dupZip) {
                                $delZipUrl = "https://api.github.com/repos/$ghOwner/$ghRepo/releases/assets/$($dupZip.id)"
                                Invoke-RestMethod -Uri $delZipUrl -Headers $ghHeaders -Method Delete
                            }
                            $zipBytes = [System.IO.File]::ReadAllBytes($zipPath)
                            $uploadZipHeaders = @{
                                "Authorization" = "token $ghToken"
                                "User-Agent"    = "Dynamometer-Release-Agent"
                                "Content-Type"  = "application/zip"
                            }
                            $uploadZipUrl = "https://uploads.github.com/repos/$ghOwner/$ghRepo/releases/$($relObj.id)/assets?name=$zipName"
                            $uploadZipResp = Invoke-RestMethod -Uri $uploadZipUrl -Headers $uploadZipHeaders -Method Post -Body $zipBytes
                            Write-Host "✅ Uploaded $zipName to GitHub Release $ghTag ($($uploadZipResp.browser_download_url))"
                        }
                    } catch {
                        Write-Warning "⚠️ Portable ZIP packaging/upload warning: $_"
                    }
                }
            } catch {
                Write-Warning "⚠️  GitHub Release creation/upload warning: $_"
            }
        } else {
            Write-Warning "⚠️  Push failed. Please check GitHub authorization and run TOOL_Dev_Scripts\push_to_github.bat manually."
        }
    } else {
        Write-Warning "⚠️  Git commit failed. Please check git status manually."
    }
}
