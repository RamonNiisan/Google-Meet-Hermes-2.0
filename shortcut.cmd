@echo off
setlocal DisableDelayedExpansion
title Google Meet 2.0
chcp 65001 >nul
if not defined MEET_SSH_HOST (
  echo Configure MEET_SSH_HOST com o alias SSH confiavel do seu servidor.
  pause
  exit /b 1
)
set "DRY="
if /I "%~1"=="--test" set "DRY= --dry-run"
echo Conectando ao assistente...
"%SystemRoot%\System32\OpenSSH\ssh.exe" -T -o StrictHostKeyChecking=yes -o BatchMode=yes -o ConnectTimeout=8 "%MEET_SSH_HOST%" "~/.local/bin/hermes meet shortcut%DRY%"
set "RC=%errorlevel%"
if defined DRY exit /b %RC%
if "%RC%"=="255" echo Falha de conexao SSH. Confira a rede e o servidor.
if "%RC%"=="0" (echo Pedido enviado. A entrada depende da admissao no Meet.) else (echo Reuniao nao iniciada. Veja o motivo acima.)
pause
exit /b %RC%
