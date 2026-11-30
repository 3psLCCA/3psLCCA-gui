@echo off
setlocal

rem Always exit 0: a non-zero code makes constructor stop the uninstall
rem ("Failed to run pre-uninstall scripts"), and a silent uninstall aborts.
rem Leftover shortcuts are better than an app that cannot be uninstalled.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%PREFIX%\remove_shortcuts.ps1" -InstallDir "%PREFIX%"

endlocal
exit /b 0
