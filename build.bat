@echo off
rem Builds dist\asset_toolset-<version>.zip.
rem Suggests the newest Blender in Program Files and lets you enter another one.
setlocal
cd /d "%~dp0"

set "DEFAULT="
for /d %%D in ("%ProgramFiles%\Blender Foundation\Blender *") do (
    if exist "%%D\blender.exe" set "DEFAULT=%%D\blender.exe"
)

:ask
if defined DEFAULT (
    echo Default Blender: "%DEFAULT%"
    echo Press Enter to use it, or enter the path of another blender.exe.
) else (
    echo Blender was not found in Program Files. Enter the path of blender.exe.
)
set "BLENDER="
set /p "BLENDER=Override Blender path (ENTER to use default): "
echo.
if defined BLENDER set BLENDER=%BLENDER:"=%
if not defined BLENDER set "BLENDER=%DEFAULT%"
if not defined BLENDER (
    echo No Blender path given.
    set "RESULT=1"
    goto end
)
rem The folder that contains blender.exe is fine too.
if exist "%BLENDER%\blender.exe" set "BLENDER=%BLENDER%\blender.exe"
if exist "%BLENDER%\" goto invalid
if not exist "%BLENDER%" goto invalid

echo Using "%BLENDER%"
if not exist dist mkdir dist
"%BLENDER%" --factory-startup --command extension build --source-dir asset_toolset --output-dir dist
set "RESULT=%ERRORLEVEL%"

echo.
if "%RESULT%"=="0" (echo Build finished. The zip is in "%~dp0dist") else (echo BUILD FAILED)
goto end

:invalid
echo Not found: "%BLENDER%"
echo.
goto ask

:end
pause
exit /b %RESULT%
