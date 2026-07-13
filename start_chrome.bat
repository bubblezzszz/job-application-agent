@echo off
echo Starting Chrome with automation port open...
echo.
echo Two tabs will open: Indeed and Glassdoor.
echo Log into each site you plan to use, then LEAVE THIS WINDOW OPEN.
echo Then click "Start Applying" in the dashboard (http://localhost:5000).
echo.
"C:\Program Files\Google\Chrome\Application\chrome.exe" --remote-debugging-port=9222 --user-data-dir="%~dp0chrome_debug_profile" https://www.indeed.com https://www.glassdoor.com/Job/index.htm
