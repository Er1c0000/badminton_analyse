@echo off
rem Usage (PowerShell needs the .\ prefix):
rem   .\run.bat review doubles01     open the review page
rem   .\run.bat segment doubles01    re-run rally segmentation
rem   .\run.bat export doubles01     export condensed video + subtitles
cd /d "%~dp0"
set PYTHONPATH=src
set YOLO_CONFIG_DIR=%~dp0working\ultralytics
"%~dp0validation\Badminton-Tracker\.venv\Scripts\python.exe" -m badminton_review %*
