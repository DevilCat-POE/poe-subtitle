@echo off
chcp 65001 >nul
title 流亡黯道 字幕工坊 — 回歸測試
cd /d "%~dp0"
rem 用所有學習包檢查詞庫更新後舊影片有沒有變差：雙擊執行，或是把放學習包的資料夾拖到這個檔案上
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" "開發工具\regression_test.py" --ask "%~1"
) else (
  python "開發工具\regression_test.py" --ask "%~1"
)
echo.
pause
