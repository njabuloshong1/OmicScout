# Adds OmicScout shortcuts (with its icon) to the Desktop and the Start menu.
# Run by start-windows.bat on first use; safe to run again.
$dir = Split-Path -Parent $PSScriptRoot
$target = Join-Path $dir ".venv\Scripts\pythonw.exe"
$icon = Join-Path $dir "packaging\icon.ico"
$shell = New-Object -ComObject WScript.Shell
$places = @([Environment]::GetFolderPath("Desktop"), (Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"))
foreach ($place in $places) {
    $link = $shell.CreateShortcut((Join-Path $place "OmicScout.lnk"))
    $link.TargetPath = $target
    $link.Arguments = "-m omicscout.desktop"
    $link.WorkingDirectory = $dir
    $link.IconLocation = $icon
    $link.Description = "OmicScout: find and check public omics data"
    $link.Save()
}
Write-Host "Shortcuts added. Open OmicScout from the Desktop or the Start menu."
