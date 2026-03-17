# Astra Player - FFmpeg Installer for Windows
# Run as Administrator: powershell -ExecutionPolicy Bypass -File install_ffmpeg_windows.ps1

Write-Host "=== Astra Player: FFmpeg Installer ===" -ForegroundColor Cyan

# Check if FFmpeg is already installed
$ffmpeg = Get-Command ffmpeg -ErrorAction SilentlyContinue
if ($ffmpeg) {
    Write-Host "FFmpeg is already installed at: $($ffmpeg.Source)" -ForegroundColor Green
    ffmpeg -version | Select-Object -First 1
    exit 0
}

Write-Host "FFmpeg not found. Installing..." -ForegroundColor Yellow

# Method 1: Try winget
$winget = Get-Command winget -ErrorAction SilentlyContinue
if ($winget) {
    Write-Host "Installing via winget..." -ForegroundColor Cyan
    winget install Gyan.FFmpeg --accept-source-agreements --accept-package-agreements
    
    # Refresh PATH
    $env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")
    
    $ffmpeg = Get-Command ffmpeg -ErrorAction SilentlyContinue
    if ($ffmpeg) {
        Write-Host "FFmpeg installed successfully!" -ForegroundColor Green
        ffmpeg -version | Select-Object -First 1
        exit 0
    }
}

# Method 2: Try choco
$choco = Get-Command choco -ErrorAction SilentlyContinue
if ($choco) {
    Write-Host "Installing via Chocolatey..." -ForegroundColor Cyan
    choco install ffmpeg -y
    
    $env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")
    
    $ffmpeg = Get-Command ffmpeg -ErrorAction SilentlyContinue
    if ($ffmpeg) {
        Write-Host "FFmpeg installed successfully!" -ForegroundColor Green
        ffmpeg -version | Select-Object -First 1
        exit 0
    }
}

# Method 3: Manual download
Write-Host "Automatic install failed. Downloading manually..." -ForegroundColor Yellow

$downloadUrl = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
$downloadPath = "$env:TEMP\ffmpeg.zip"
$extractPath = "C:\ffmpeg"

Write-Host "Downloading from $downloadUrl ..."
Invoke-WebRequest -Uri $downloadUrl -OutFile $downloadPath

Write-Host "Extracting to $extractPath ..."
Expand-Archive -Path $downloadPath -DestinationPath $extractPath -Force

# Find the bin folder
$binPath = Get-ChildItem -Path $extractPath -Recurse -Directory -Filter "bin" | Select-Object -First 1

if ($binPath) {
    # Add to system PATH
    $currentPath = [System.Environment]::GetEnvironmentVariable("Path", "Machine")
    if ($currentPath -notlike "*$($binPath.FullName)*") {
        [System.Environment]::SetEnvironmentVariable("Path", "$currentPath;$($binPath.FullName)", "Machine")
        Write-Host "Added $($binPath.FullName) to system PATH" -ForegroundColor Green
    }
    
    $env:Path = "$env:Path;$($binPath.FullName)"
    
    Write-Host "FFmpeg installed successfully!" -ForegroundColor Green
    Write-Host "IMPORTANT: Close and reopen your terminal for PATH changes to take effect." -ForegroundColor Yellow
    & "$($binPath.FullName)\ffmpeg.exe" -version | Select-Object -First 1
} else {
    Write-Host "ERROR: Could not find ffmpeg bin folder. Install manually from https://ffmpeg.org/download.html" -ForegroundColor Red
    exit 1
}

# Cleanup
Remove-Item $downloadPath -ErrorAction SilentlyContinue
