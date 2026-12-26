@echo off
setlocal
pushd "%~dp0" || exit /b 1
py -3 -I -c "import sys;sys.exit(sys.version_info<(3,11))" >nul 2>nul
if not errorlevel 1 (
  py -3 -E -s -B soundbench_client.py install %*
) else (
  python -I -c "import sys;sys.exit(sys.version_info<(3,11))" >nul 2>nul
  if errorlevel 1 (
    echo Install Python 3.11 or later and try again.
    popd
    pause
    exit /b 1
  )
  python -E -s -B soundbench_client.py install %*
)
set "rc=%errorlevel%"
popd
pause
exit /b %rc%
