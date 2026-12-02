@echo off
setlocal
:: Check for Administrator privileges and auto-elevate via UAC if needed
net session >nul 2>&1
if %errorLevel% neq 0 (
    echo Requesting Administrator privileges to configure static Wi-Fi IP and firewall...
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)

echo Configuring static IP 192.168.1.3 on interface "Wi-Fi"...
netsh interface ip set address name="Wi-Fi" static 192.168.1.3 255.255.255.0 192.168.1.1
netsh interface ip set dns name="Wi-Fi" static 192.168.1.1 primary
netsh interface ip add dns name="Wi-Fi" 8.8.8.8 index=2

echo Opening Windows Firewall TCP 8501 and UDP 8502 for Aaradhya BI Server...
netsh advfirewall firewall delete rule name="Aaradhya BI Port 8501" >nul 2>&1
netsh advfirewall firewall add rule name="Aaradhya BI Port 8501" dir=in action=allow protocol=TCP localport=8501
netsh advfirewall firewall delete rule name="Aaradhya BI Discovery UDP 8502" >nul 2>&1
netsh advfirewall firewall add rule name="Aaradhya BI Discovery UDP 8502" dir=in action=allow protocol=UDP localport=8502

echo.
echo Done! Fixed LAN IP is now 192.168.1.3 and mDNS hostname is http://aaradhya-pharma.local:8501
ipconfig | findstr /i "IPv4 Gateway"
pause
