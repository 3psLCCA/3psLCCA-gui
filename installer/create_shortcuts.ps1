param(
    [string]$InstallDir
)

# Any error stops the script with exit code 1, so the installer shows
# "Failed to run post-install script" instead of finishing without shortcuts.
$ErrorActionPreference = 'Stop'

$AppName = "3psLCCA"   # shortcut name; the conda package and exe stay "threePSLCCA"
$PythonW = Join-Path $InstallDir "pythonw.exe"
$LauncherArgs = "-m three_ps_lcca_gui.launcher"
$IconFile = Join-Path $InstallDir "logo-3psLCCA.ico"

# The installer writes .nonadmin for a "Just Me" install. Use it, not
# elevation: "Run as administrator" + Just Me is still a per-user install.
if (Test-Path (Join-Path $InstallDir ".nonadmin")) {
    $StartMenuDir = Join-Path $env:AppData "Microsoft\Windows\Start Menu\Programs\$AppName"
    $DesktopPath = [Environment]::GetFolderPath("Desktop")
} else {
    $StartMenuDir = Join-Path $env:ProgramData "Microsoft\Windows\Start Menu\Programs\$AppName"
    $DesktopPath = Join-Path $env:Public "Desktop"
}


if (!(Test-Path $StartMenuDir)) {
    New-Item -ItemType Directory -Path $StartMenuDir | Out-Null
}
if (!(Test-Path $DesktopPath)) {
    New-Item -ItemType Directory -Path $DesktopPath | Out-Null
}

$Shell = New-Object -ComObject WScript.Shell

# ---- Desktop Shortcut ----
$Shortcut = $Shell.CreateShortcut("$DesktopPath\$AppName.lnk")
$Shortcut.TargetPath = $PythonW
$Shortcut.Arguments = $LauncherArgs
$Shortcut.WorkingDirectory = $InstallDir
$Shortcut.IconLocation = "$IconFile,0"
$Shortcut.Save()

# ---- App Shortcut (Start Menu) ----
$Shortcut = $Shell.CreateShortcut("$StartMenuDir\$AppName.lnk")
$Shortcut.TargetPath = $PythonW
$Shortcut.Arguments = $LauncherArgs
$Shortcut.WorkingDirectory = $InstallDir
$Shortcut.IconLocation = "$IconFile,0"
$Shortcut.Save()

# The Apps (uninstall) entry is written by the installer itself.
