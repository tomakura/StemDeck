@echo off
rem StemDeck launcher: builds the UI if needed, then opens the app window.
cd /d "%~dp0"
if not exist "frontend\dist\index.html" (
  echo Building UI...
  call npm --prefix frontend run build || exit /b 1
)
uv run python -m backend.app %*
