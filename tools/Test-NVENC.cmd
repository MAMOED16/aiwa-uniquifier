@echo off
setlocal
pushd "%~dp0"
"runtime\python.exe" -B -m unicalisator.nvenc_test
popd
pause
