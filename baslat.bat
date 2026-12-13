@echo off
chcp 65001 >nul
title AgDrop - Yerel Ag Paylasim Sunucusu
cd /d "%~dp0"

set "PORT_ARG="
if not "%~1"=="" if /I not "%~1"=="--no-elevate" set "PORT_ARG=%~1"

:: Gecici guvenlik duvari kurallari icin yonetici izni kontrolu
net session >nul 2>&1
if %errorlevel% neq 0 (
  if /I not "%~1"=="--no-elevate" (
    echo Gecici yerel ag guvenlik duvari izni icin yonetici onayi isteniyor...
    echo ^(Kapatildiginda portlar otomatik olarak eski haline donecektir.^)
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -ArgumentList '%PORT_ARG%' -Verb RunAs" 2>nul
    if %errorlevel% equ 0 exit /b 0
    echo Yonetici onayi verilmedi; guvenlik duvari degistirilmeden baslatiliyor...
  )
  python server.py %PORT_ARG%
  pause
  exit /b
)

:: Yonetici olarak calisiyor: gecici guvenlik duvari izniyle baslat
python server.py --temp-firewall %PORT_ARG%

:: Ek guvence: cikista kural kaldiysa mutlaka temizle
netsh advfirewall firewall delete rule name="AgDrop-Temp-HTTP" >nul 2>&1
netsh advfirewall firewall delete rule name="AgDrop-Temp-UDP" >nul 2>&1
echo.
pause
