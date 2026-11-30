param(
    [string]$InstallDir
)

$AppName = "3psLCCA"   # shortcut name; must match create_shortcuts.ps1

# Same rule as create_shortcuts.ps1: .nonadmin marks a "Just Me" install.
if (Test-Path (Join-Path $InstallDir ".nonadmin")) {
    $StartMenuDir = Join-Path $env:AppData "Microsoft\Windows\Start Menu\Programs\$AppName"
    $DesktopPath = [Environment]::GetFolderPath("Desktop")
} else {
    $StartMenuDir = Join-Path $env:ProgramData "Microsoft\Windows\Start Menu\Programs\$AppName"
    $DesktopPath = Join-Path $env:Public "Desktop"
}

# Missing shortcuts are fine; they may have been deleted by the user.
Remove-Item "$StartMenuDir" -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item "$DesktopPath\$AppName.lnk" -Force -ErrorAction SilentlyContinue
