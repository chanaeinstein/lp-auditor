# PyInstaller one-file build of the desktop API server (agent/api.py)
#   -> dist\lp-auditor-server.exe
#   -> desktop\tauri\src-tauri\binaries\lp-auditor-server-<target triple>.exe (the Tauri sidecar)
# The built React UI (desktop\ui\dist) is bundled too, so the exe alone also works in a browser.
# Usage (from anywhere): powershell -ExecutionPolicy Bypass -File scripts\build_server.ps1 [-SkipUi]
param(
    [switch]$SkipUi
)
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
Push-Location $root
try {
    $python = Join-Path $root ".venv\Scripts\python.exe"
    if (-not (Test-Path $python)) {
        throw "No .venv found - create it and run: pip install -r requirements.txt"
    }

    $ui = Join-Path $root "desktop\ui"
    if (-not $SkipUi) {
        Write-Host "[INFO] Building the UI (desktop\ui)"
        Push-Location $ui
        try {
            if (-not (Test-Path "node_modules")) {
                npm ci --no-fund --no-audit
                if ($LASTEXITCODE -ne 0) { throw "npm ci failed with exit code $LASTEXITCODE" }
            }
            npm run build
            if ($LASTEXITCODE -ne 0) { throw "npm run build failed with exit code $LASTEXITCODE" }
        }
        finally {
            Pop-Location
        }
    }
    $uiArgs = @()
    if (Test-Path (Join-Path $ui "dist\index.html")) {
        $uiArgs = @("--add-data", "desktop/ui/dist;desktop/ui/dist")
    }
    else {
        Write-Host "[WARN] desktop\ui\dist not found - the server exe will not serve the UI"
    }

    & $python -m PyInstaller `
        --noconfirm --clean --onefile --console `
        --name lp-auditor-server `
        --paths $root `
        --add-data "agent/knowledge/rules.md;agent/knowledge" `
        --add-data "agent/models.yaml;agent" `
        --add-data "evals/fixtures/page_a11y.html;samples" `
        @uiArgs `
        --collect-submodules langgraph `
        --collect-submodules langchain_openai `
        --collect-submodules uvicorn `
        --collect-submodules python_multipart `
        --copy-metadata langgraph `
        --copy-metadata langsmith `
        --copy-metadata langchain-core `
        --copy-metadata langchain-openai `
        --exclude-module pytest `
        --exclude-module tkinter `
        agent/api.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE" }

    $exe = Join-Path $root "dist\lp-auditor-server.exe"
    $sizeMb = [math]::Round((Get-Item $exe).Length / 1MB, 1)
    Write-Host "[INFO] Built $exe ($sizeMb MB)"

    # Tauri looks for the sidecar as binaries\<name>-<target triple>.exe.
    $triple = ""
    if (Get-Command rustc -ErrorAction SilentlyContinue) {
        $triple = (& rustc --print host-tuple 2>$null)
        if (-not $triple) {
            $triple = ((& rustc -vV) | Select-String "^host: ").ToString().Substring(6)
        }
    }
    if (-not $triple) {
        $triple = if ($env:PROCESSOR_ARCHITECTURE -eq "ARM64") { "aarch64-pc-windows-msvc" } else { "x86_64-pc-windows-msvc" }
    }
    $binaries = Join-Path $root "desktop\tauri\src-tauri\binaries"
    New-Item -ItemType Directory -Force $binaries | Out-Null
    $sidecar = Join-Path $binaries "lp-auditor-server-$($triple.Trim()).exe"
    Copy-Item $exe $sidecar -Force
    Write-Host "[INFO] Sidecar copied to $sidecar"
}
finally {
    Pop-Location
}
