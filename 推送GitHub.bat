@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Push SE-QA to GitHub
echo ============================================================
echo   Push SE-QA project to your GitHub repository
echo ============================================================
echo.
echo   Step 1: on github.com click New repository,
echo           name it e.g. SE-QA, tick PRIVATE, and do NOT
echo           add README / .gitignore / license (keep it empty).
echo   Step 2: copy the repo URL and paste it below.
echo.
set /p REPO=Repo URL (https://github.com/USER/SE-QA.git): 
if "%REPO%"=="" goto :end
echo.
git remote remove origin 2>nul
git remote add origin "%REPO%"
echo Pushing branch main ...
git push -u origin main
if errorlevel 1 goto :fail
echo Pushing tags ...
git push origin --tags
echo.
echo DONE. Open %REPO% in your browser.
goto :end
:fail
echo.
echo Push failed. Most likely you need credentials:
echo   username = your GitHub account
echo   password = a Personal Access Token (classic, scope: repo)
echo Create token at: https://github.com/settings/tokens
:end
echo.
pause
