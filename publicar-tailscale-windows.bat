@echo off
rem Publica o painel so para os aparelhos da sua conta Tailscale (nao usa o Funnel).
setlocal
title Beach Referee AI - Tailscale
cd /d "%~dp0"
set "TS=%ProgramFiles%\Tailscale\tailscale.exe"

if not exist "data\auth.json" (
  echo O painel ainda nao tem senha. Rode primeiro o iniciar-windows.bat.
  goto :falha
)
if exist "%TS%" goto :entrar
echo O Tailscale nao esta instalado neste computador.
choice /c SN /m "Instalar o Tailscale agora"
if errorlevel 2 goto :falha
winget install --id Tailscale.Tailscale -e
if not exist "%TS%" (
  echo Instale por https://tailscale.com/download e tente de novo.
  goto :falha
)

:entrar
"%TS%" status >nul 2>&1
if not errorlevel 1 goto :publicar
echo Entre na sua conta do Tailscale na pagina que vai abrir...
"%TS%" login
if errorlevel 1 goto :falha

:publicar
echo Se aparecer um link para ativar o HTTPS, abra e aceite.
"%TS%" serve --bg 8000
if errorlevel 1 goto :falha
echo.
echo Pronto. Abra o endereco https://...ts.net acima no celular, com o Tailscale conectado.
echo O iniciar-windows.bat precisa estar aberto para o painel responder.
if not defined BR_SEM_NAVEGADOR pause
exit /b 0

:falha
echo.
echo Nao publicado.
if not defined BR_SEM_NAVEGADOR pause
exit /b 1
