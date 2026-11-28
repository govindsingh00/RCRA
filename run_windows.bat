@echo off
REM One-click setup and start for Windows. Safe to run repeatedly.
cd /d "%~dp0"
if not exist myenv1\Scripts\python.exe (
  echo Creating virtual environment myenv1 ...
  python -m venv myenv1 || goto :error
)
call myenv1\Scripts\activate.bat
python -m pip install --disable-pip-version-check -q -r impact_analyzer\requirements.txt || goto :error
cd impact_analyzer
python manage.py migrate --noinput || goto :error
echo.
echo Open http://127.0.0.1:8000/ in your browser. Press CTRL+C to stop.
python manage.py runserver 127.0.0.1:8000
goto :eof
:error
echo Setup failed. See the message above.
pause
