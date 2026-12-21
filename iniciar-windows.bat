@echo off
rem Instala (so na primeira vez) e inicia o painel. Basta dar dois cliques.
setlocal
title Beach Referee AI
cd /d "%~dp0"
set "VPY=.venv\Scripts\python.exe"

if exist "%VPY%" goto :instalar
call :achar_python
if defined PYEXE goto :criar
echo O Python 3.10 ou mais novo nao foi encontrado neste computador.
choice /c SN /m "Instalar o Python 3.12 agora"
if errorlevel 2 goto :falha
winget install --id Python.Python.3.12 -e --scope user
call :achar_python
if not defined PYEXE (
  echo Nao consegui achar o Python. Instale por https://www.python.org/downloads/ e tente de novo.
  goto :falha
)

:criar
echo Preparando o ambiente...
"%PYEXE%" %PYARG% -m venv .venv
if errorlevel 1 goto :falha

:instalar
"%VPY%" -c "import beach_referee, cv2, fastapi, uvicorn" >nul 2>&1
if not errorlevel 1 goto :senha
echo Instalando o projeto. Pode levar alguns minutos...
"%VPY%" -m pip install --disable-pip-version-check -e .
if errorlevel 1 goto :falha

:senha
if exist "data\auth.json" goto :iniciar
echo.
echo Crie a senha do painel, com 6 caracteres ou mais. Ela nao aparece enquanto voce digita.
"%VPY%" -m beach_referee --set-password
if errorlevel 1 goto :senha

:iniciar
echo.
echo Deixe esta janela aberta enquanto usar o painel. Para parar: Ctrl+C.
if not defined BR_SEM_NAVEGADOR start "" /min cmd /c "ping -n 7 127.0.0.1 >nul & start http://localhost:8000"
"%VPY%" -m beach_referee --port 8000
if errorlevel 1 goto :falha
exit /b 0

:falha
echo.
echo Nao foi possivel continuar. Copie as mensagens acima para pedir ajuda.
if not defined BR_SEM_NAVEGADOR pause
exit /b 1

:achar_python
set "PYEXE="
set "PYARG="
py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 (
  set "PYEXE=py"
  set "PYARG=-3"
  exit /b 0
)
python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 (
  set "PYEXE=python"
  exit /b 0
)
if exist "%LocalAppData%\Programs\Python\Python312\python.exe" set "PYEXE=%LocalAppData%\Programs\Python\Python312\python.exe"
exit /b 0
