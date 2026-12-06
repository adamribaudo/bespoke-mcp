# Installs the bridge loader as <Bespoke user data>\scripts\mcp_bridge.py, pointing at this folder.
# Run again only if this repo moves; edits to bespoke_mcp_bridge.py need no reinstall.
param([string]$UserData = (Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'BespokeSynth'))

$mcpDir = $PSScriptRoot
$scripts = Join-Path $UserData 'scripts'
if (-not (Test-Path $scripts)) { throw "No Bespoke scripts folder at $scripts (start Bespoke once, or pass -UserData)" }

$stub = [IO.File]::ReadAllText((Join-Path $mcpDir 'bridge_stub.py')).Replace('__MCP_DIR__', $mcpDir)
$target = Join-Path $scripts 'mcp_bridge.py'
[IO.File]::WriteAllText($target, $stub, (New-Object Text.UTF8Encoding $false))
"Installed $target (bridge code: $mcpDir\bespoke_mcp_bridge.py)"
