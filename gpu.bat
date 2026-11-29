@echo off
rem GPU (DirectML) commands. PowerShell needs the .\ prefix:
rem   .\gpu.bat detect doubles05      person detection
rem   .\gpu.bat track  doubles05      shuttle tracking (TrackNet)
cd /d "%~dp0"
set PYTHONPATH=src
"%~dp0.venv-dml\Scripts\python.exe" -m badminton_review.gpu %*
