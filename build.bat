@echo off
cd /d "%~dp0"
python -m pip install --upgrade pyinstaller numpy opencv-python bettercam customtkinter psutil pynput comtypes || goto :fail
if exist dist rmdir /s /q dist
if exist build rmdir /s /q build
if exist "Cheating Chuds.spec" del "Cheating Chuds.spec"

python -m PyInstaller --onefile --noconsole --name "Cheating Chuds" ^
  --icon croc.ico ^
  --collect-all customtkinter ^
  --collect-all bettercam ^
  --collect-all cv2 ^
  --collect-all comtypes ^
  --hidden-import=pynput.keyboard ^
  --hidden-import=pynput.mouse ^
  --hidden-import=psutil ^
  loader.py || goto :fail

echo.
echo === Build OK ===
echo Send this file to your friend: %cd%\dist\Cheating Chuds.exe
pause
exit /b 0

:fail
echo.
echo *** Build FAILED ***
pause
exit /b 1
