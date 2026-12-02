@echo off
setlocal
:: Check for Administrator privileges and auto-elevate via UAC if needed
net session >nul 2>&1
if %errorLevel% neq 0 (
    echo Requesting Administrator privileges to restore DHCP on Wi-Fi...
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)

echo Restoring automatic DHCP on interface "Wi-Fi"...
netsh interface ip set address name="Wi-Fi" dhcp
netsh interface ip set dns name="Wi-Fi" dhcp

echo.
echo Done! Wi-Fi is back on automatic DHCP. (Fixed mDNS http://aaradhya-pharma.local:8501 still works.)
pause
