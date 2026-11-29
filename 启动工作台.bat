@echo off
rem Double-click to open the badminton review workbench.
rem Keep this window open while using the workbench; close it to stop.
chcp 65001 >nul
title Badminton review workbench
cd /d "%~dp0"
set PYTHONPATH=src
set YOLO_CONFIG_DIR=%~dp0working\ultralytics
"%~dp0validation\Badminton-Tracker\.venv\Scripts\python.exe" -m badminton_review launch %*
