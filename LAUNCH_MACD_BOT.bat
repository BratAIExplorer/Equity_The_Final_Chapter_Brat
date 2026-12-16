@echo off
cd /d "%~dp0"
title MACD Nifty 500 Scanner Bot
color 0A


echo ==========================================================
echo           MACD CROSSOVER NIFTY 500 SCANNER BOT
echo ==========================================================
echo.
echo  This bot will automatically scan 500 Nifty stocks
echo  every 5 minutes during market hours (9:15 AM - 3:30 PM IST).
echo.
echo  * Capture data in Excel: MACD_Signals.xlsx
echo  * Alert via Telegram: ONCE per fresh crossover
echo.
echo  Starting python script...
echo.

python macd_excel_bot.py

echo.
echo  Bot has stopped.
pause
