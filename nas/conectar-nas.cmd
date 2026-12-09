@echo off
rem Conecta Disco1 y Disco2 del NAS (192.168.1.21) como unidades de red, con el usuario dhexen.
rem Uso: doble clic, o "conectar-nas.cmd Y: Z:" para elegir las letras (por defecto N: y M:).
rem No lo ejecutes como administrador: las unidades no se verian en el Explorador normal.
setlocal
set NAS=192.168.1.21
set L1=%~1
set L2=%~2
if "%L1%"=="" set L1=N:
if "%L2%"=="" set L2=M:

rem El NAS no firma (con firma va a 8 MB/s): Windows 11 tiene que dejar de exigirla, si no, no conecta.
for /f %%r in ('powershell -NoProfile -Command "(Get-SmbClientConfiguration).RequireSecuritySignature"') do set FIRMA=%%r
if /i "%FIRMA%"=="True" (
  echo Windows exige la firma SMB y el NAS no firma. Se pide permiso de administrador para quitarla.
  powershell -NoProfile -Command "Start-Process powershell -Verb RunAs -Wait -ArgumentList '-NoProfile','-Command','Set-SmbClientConfiguration -RequireSecuritySignature $false -Force'"
  for /f %%r in ('powershell -NoProfile -Command "(Get-SmbClientConfiguration).RequireSecuritySignature"') do set FIRMA=%%r
)
if /i "%FIRMA%"=="True" (
  echo No se ha podido quitar la firma obligatoria. Mira nas\README.md.
  goto error
)

echo Guardando el usuario dhexen para %NAS% en el Administrador de credenciales.
echo Escribe la contrasena de dhexen en el NAS (no se ve al escribir):
cmdkey /add:%NAS% /user:dhexen /pass
if errorlevel 1 goto error

rem Quita conexiones anteriores al NAS (por ejemplo como invitado), que impedirian entrar con otro usuario.
net use %L1% /delete /y >nul 2>&1
net use %L2% /delete /y >nul 2>&1
net use \\%NAS%\IPC$ /delete /y >nul 2>&1

net use %L1% \\%NAS%\Disco1 /persistent:yes
if errorlevel 1 goto error
net use %L2% \\%NAS%\Disco2 /persistent:yes
if errorlevel 1 goto error

echo.
echo Hecho: %L1% = Disco1 (1 TB) y %L2% = Disco2 (4 TB). Se reconectan solas al iniciar sesion.
pause
exit /b 0

:error
echo.
echo No se ha podido conectar. Mira "Si algo falla" en nas\README.md.
pause
exit /b 1
