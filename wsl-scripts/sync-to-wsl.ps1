# Syncs wsl-scripts/*.sh into ~/llm inside WSL Ubuntu with LF line endings and +x permissions.
param(
    [string]$Distro = "Ubuntu"
)

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$WslDir = ($ScriptDir -replace '^([A-Za-z]):', { '/mnt/' + $_.Groups[1].Value.ToLower() }) -replace '\\', '/'

$py = @"
import os, pathlib

src_dir = pathlib.Path('$WslDir')
home = pathlib.Path.home()
llm = home / 'llm'
q4 = llm / 'qwen4-basalt'
q4.mkdir(parents=True, exist_ok=True)

mapping = {
    'basalt-start.sh': q4 / 'start.sh',
    'basalt-stop.sh': q4 / 'stop.sh',
    'basalt-download.sh': q4 / 'download.sh',
    'unified-status.sh': llm / 'unified-status.sh',
    'setup-updates.sh': llm / 'setup-updates.sh',
    'build-basalt-rc3.sh': llm / 'build-basalt-rc3.sh',
}

for name, dst in mapping.items():
    data = (src_dir / name).read_bytes().replace(b'\r\n', b'\n')
    dst.write_bytes(data)
    os.chmod(dst, 0o755)
    print(f'Synced {name} -> {dst}')
"@

wsl -d $Distro -- python3 -c $py
