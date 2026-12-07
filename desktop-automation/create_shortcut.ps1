$ErrorActionPreference = "Stop"

$AppDir = $PSScriptRoot
$AppScript = Join-Path $AppDir "app.py"
$IconPath = Join-Path $AppDir "assets\app.ico"

$PythonCmd = Get-Command python.exe -ErrorAction SilentlyContinue
$PythonWCmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue

if (-not $PythonWCmd -and $PythonCmd) {
    $Candidate = Join-Path (Split-Path $PythonCmd.Source) "pythonw.exe"
    if (Test-Path $Candidate) {
        $PythonWPath = $Candidate
    }
} elseif ($PythonWCmd) {
    $PythonWPath = $PythonWCmd.Source
}

if (-not $PythonWPath) {
    throw "Khong tim thay pythonw.exe trong PATH."
}

if (-not (Test-Path $IconPath)) {
    if (-not $PythonCmd) {
        throw "Khong tim thay python.exe de tao icon."
    }
    & $PythonCmd.Source (Join-Path $AppDir "core\icon_gen.py") | Out-Null
}

$DesktopDir = [Environment]::GetFolderPath("Desktop")
if ([string]::IsNullOrWhiteSpace($DesktopDir) -and $env:USERPROFILE) {
    $OneDriveDesktop = Join-Path $env:USERPROFILE "OneDrive\Desktop"
    $LocalDesktop = Join-Path $env:USERPROFILE "Desktop"
    if (Test-Path $LocalDesktop) {
        $DesktopDir = $LocalDesktop
    } elseif (Test-Path $OneDriveDesktop) {
        $DesktopDir = $OneDriveDesktop
    }
}
if ([string]::IsNullOrWhiteSpace($DesktopDir)) {
    throw "Khong xac dinh duoc thu muc Desktop."
}
$ShortcutPath = Join-Path $DesktopDir "taolatrieu1234 Studio.lnk"

$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = $PythonWPath
$Shortcut.Arguments = "`"$AppScript`""
$Shortcut.WorkingDirectory = $AppDir
$Shortcut.IconLocation = "$IconPath,0"
$Shortcut.Description = "taolatrieu1234 — Multi-Agent Desktop Paint Studio"
$Shortcut.Save()

Write-Output "Created Desktop shortcut: $ShortcutPath"
