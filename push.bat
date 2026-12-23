@echo off
cd /d "%~dp0"
python -m py_compile click_bot.py || goto :fail
git add click_bot.py loader.py build.bat run.bat push.bat .gitignore
git diff --cached --quiet && echo Nothing new to push. && pause && exit /b 0
git commit -m "Update ClickBot" || goto :fail
git push || goto :fail
echo Pushed. Your friend gets it next time they open the app.
pause
exit /b 0
:fail
echo *** Not pushed, see the error above ***
pause
exit /b 1
