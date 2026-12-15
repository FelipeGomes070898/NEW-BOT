@echo off
cd /d "%~dp0factory"
echo Abrindo a fabrica em http://localhost:8765  (Ctrl+C para parar)
start "" http://localhost:8765
python -W ignore server.py 8765 --cores auto
pause
