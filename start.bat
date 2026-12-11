@echo off
SETLOCAL EnableDelayedExpansion
TITLE AI Video Studio

echo.
echo ============================================================
echo   AI Video Studio
echo ============================================================
echo.

:: ── Locate project root ────────────────────────────────────────────────────────
SET "ROOT=%~dp0"
IF "%ROOT:~-1%"=="\" SET "ROOT=%ROOT:~0,-1%"

:: ── Check Python ───────────────────────────────────────────────────────────────
python --version >nul 2>&1
IF %ERRORLEVEL% NEQ 0 (
    echo [ERROR] Python 3.10+ is required but was not found on PATH.
    echo.
    echo         Download it from: https://python.org/downloads
    echo         Make sure to check "Add Python to PATH" during install.
    echo.
    pause
    exit /b 1
)

:: ── Check Node.js ──────────────────────────────────────────────────────────────
node --version >nul 2>&1
IF %ERRORLEVEL% NEQ 0 (
    echo [WARNING] Node.js not found. The GUI requires Node.js 18+.
    echo           Download from: https://nodejs.org
    echo           The backend API will still work at http://localhost:7860
    echo.
)

:: ── Find a Python the engine can run on ─────────────────────────────────────────
:: Tried, not just looked for: a setup that was interrupted leaves one behind with no
:: packages in it, and the engine then dies without a word.
SET "ENGINE_PY="
FOR %%P IN ("%ROOT%\app\runtime\python\Scripts\python.exe" "%ROOT%\venv311\Scripts\python.exe") DO (
    IF NOT DEFINED ENGINE_PY IF EXIST %%P (
        %%P -c "import fastapi, uvicorn" >nul 2>&1 && SET "ENGINE_PY=%%~P"
    )
)
SET "SETUP_NEEDED=0"
IF NOT DEFINED ENGINE_PY SET "SETUP_NEEDED=1"
:: The app runs the engine on this too.
IF DEFINED ENGINE_PY SET "AIVS_PYTHON=%ENGINE_PY%"

:: ── First run: run bootstrap INSIDE the Electron window ───────────────────────
:: The Electron app detects needsSetup() and shows SetupScreen, which communicates
:: with bootstrap.py via IPC. We just need to launch the app.
::
:: If Node/Electron is not available, fall back to console bootstrap.
node --version >nul 2>&1
SET "HAS_NODE=%ERRORLEVEL%"

IF %SETUP_NEEDED%==1 (
    IF %HAS_NODE% NEQ 0 (
        echo [SETUP] Running headless bootstrap, as there is no Node.js for the GUI...
        echo         This may take 10-20 minutes on first run.
        echo.
        python "%ROOT%\installer\bootstrap.py"
        IF !ERRORLEVEL! NEQ 0 (
            echo.
            echo [ERROR] Setup failed. Check the output above.
            pause
            exit /b 1
        )
    )
)

:: ── Launch Electron / Vite dev ────────────────────────────────────────────────
SET "FRONTEND=%ROOT%\app\frontend"

:: Production: packaged Electron
IF EXIST "%FRONTEND%\release\win-unpacked\AI Video Studio.exe" (
    SET "AIVS_ROOT=%ROOT%"
    START "" "%FRONTEND%\release\win-unpacked\AI Video Studio.exe"
    goto :end
)

:: The packaged app above runs its own engine and stops it on exit. The rest do not.
IF DEFINED ENGINE_PY (
    echo [DAEMON] Starting backend on http://localhost:7860 ^(log: daemon.log^)
    START "" /D "%ROOT%" /B "%ENGINE_PY%" -m uvicorn app.backend.main:app --host 127.0.0.1 --port 7860 >"%ROOT%\daemon.log" 2>&1
    timeout /t 3 /nobreak >nul
) ELSE (
    echo [WARNING] No Python with the engine's packages was found. Run installer\bootstrap.py first.
)

:: Dev: npm run dev (Vite + Electron)
IF EXIST "%FRONTEND%\node_modules\.bin\electron.cmd" (
    echo [FRONTEND] Launching Electron dev mode...
    cd /d "%FRONTEND%"
    SET "NODE_ENV=development"
    START "" cmd /c "npx electron . 2>nul"
    cd /d "%ROOT%"
    goto :end
)

:: Fallback: just Vite (browser)
IF EXIST "%FRONTEND%\node_modules\.bin\vite.cmd" (
    echo [FRONTEND] Starting browser dev server at http://localhost:5173 ...
    cd /d "%FRONTEND%"
    START "" cmd /c "npx vite 2>nul"
    cd /d "%ROOT%"
    timeout /t 3 /nobreak >nul
    start http://localhost:5173
    goto :end
)

:: No frontend built at all
echo [INFO] Frontend not built. Installing dependencies...
cd /d "%FRONTEND%"
call npm install
echo [INFO] Starting dev server...
START "" cmd /c "npx vite 2>nul"
cd /d "%ROOT%"
timeout /t 3 /nobreak >nul
start http://localhost:5173

:end
echo.
echo [OK] AI Video Studio is running.
echo      Backend API: http://localhost:7860
echo      API docs:    http://localhost:7860/docs
echo.
ENDLOCAL
