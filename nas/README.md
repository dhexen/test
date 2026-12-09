# Discos del NAS por la red (T-008)

El NAS (D-Link DNS-320L con Alt-F 1.0, **192.168.1.21**, siempre encendido) comparte sus dos discos enteros por
Samba (SMB), con usuario y contraseña:

| Recurso | Ruta en la red            | Disco del NAS              | Contenido                         |
|---------|---------------------------|----------------------------|-----------------------------------|
| Disco1  | `\\192.168.1.21\Disco1`   | `/mnt/sda2`, 1 TB          | Docs, Fotos, Programas, Sandra…   |
| Disco2  | `\\192.168.1.21\Disco2`   | `/mnt/sdb2`, 4 TB          | Musica, Peliculas HD, Series…     |

- Usuario: **dhexen**. Contraseña: la que se le puso al crearlo (no está guardada en el repo).
- Lectura y escritura. Lo que se crea desde la red queda con permisos abiertos (`create mask 0666`,
  `directory mask 0777`), igual que lo que ya había.
- No se ven, ni desde la red se pueden tocar, `credenciales-casa`, `tablero-despertar` (el despertador del mini PC),
  `.systemfile`, `lost+found` ni `.!@$mmc` (`veto files`).
- Solo se entra desde la red de casa (`hosts allow = 192.168.1.0/24`). Sin invitado (`map to guest = Never`).
- Protocolo: **solo SMB2** (2.0.2, el máximo que tiene el Samba 3.6 de Alt-F). SMB1 está desactivado desde el 08/12.
- **Sin firma** (`server signing = disabled`, desde el 09/12). Con firma, la CPU del NAS (ARM a 800 MHz) se queda
  al 100 % y va a ~8 MB/s; sin ella, desde el PC por cable, 31 MB/s escribiendo y 44 MB/s leyendo. A cambio,
  **cada PC con Windows 11 tiene que dejar de exigir la firma** (Windows 11 24H2 la exige por defecto y, si no,
  no conecta). Una vez por PC, en PowerShell **como administrador**:

  ```powershell
  Set-SmbClientConfiguration -RequireSecuritySignature $false -Force
  ```

  `conectar-nas.cmd` lo comprueba y, si hace falta, lo pide él (sale el aviso de Control de cuentas). Afecta a todas
  las carpetas compartidas que use ese PC, no solo al NAS; en la red de casa es un riesgo bajo.

La configuración está en `/etc/samba/smb.conf` del NAS, guardada en la flash (`loadsave_settings -sf`). La copia de
`smb.conf` de esta carpeta es solo de referencia (no tiene secretos).

## PC Windows (el sobremesa)

Ya está hecho: `desktop-qm7q0mm` (192.168.1.130) tiene Disco1 como `N:` y Disco2 como `M:`, con la firma
obligatoria quitada.

## ROG Ally (Windows 11)

Igual que cualquier PC con Windows. Con el Ally conectado a la wifi de casa:

**Con el script (lo más rápido).** Copia `conectar-nas.cmd` al Ally (o ábrelo desde una memoria USB) y haz doble clic,
**sin** «Ejecutar como administrador». Si Windows exige la firma, pide permiso de administrador para quitarla
(aviso de Control de cuentas: acéptalo). Después pide la contraseña de dhexen una vez y conecta Disco1 como `N:` y
Disco2 como `M:`, como en el sobremesa. Para otras letras: `conectar-nas.cmd Y: Z:` desde una consola.

**A mano**, desde el Explorador de archivos:

0. Antes, quita la firma obligatoria (el comando de PowerShell de arriba, como administrador).
1. Clic derecho en **Este equipo** → **Conectar a unidad de red** (en Windows 11 está en «Mostrar más opciones» o en
   el menú «…» de la barra).
2. Unidad: la letra que quieras. Carpeta: `\\192.168.1.21\Disco1`.
3. Marca **Conectar de nuevo al iniciar sesión** y **Conectar con otras credenciales**. Finalizar.
4. Usuario `dhexen` (si lo rechaza, escribe `192.168.1.21\dhexen`), su contraseña y marca **Recordar mis
   credenciales**.
5. Repite con `\\192.168.1.21\Disco2`.

Ojo con instalar juegos en el NAS: va por wifi y a SMB2 en un NAS lento, así que sirve para
guardar cosas o ver vídeos, no para cargar juegos.

## El otro PC

**Si es Windows 10 u 11:** exactamente lo mismo que en el Ally (script o a mano).

**Si es Linux:**

- En el gestor de archivos (GNOME Archivos, Dolphin…): «Conectar con el servidor» → `smb://192.168.1.21/Disco1`,
  usuario `dhexen`, dominio `WORKGROUP`, y guardar la contraseña.
- Montado fijo (necesita `cifs-utils`). **Hay que poner `vers=2.0`**: el kernel, por defecto, pide SMB 2.1 o
  superior y el NAS solo llega a 2.0.2, así que sin esa opción falla con «Operation not supported» o error 95.

  ```sh
  sudo apt install cifs-utils
  sudo mkdir -p /mnt/disco1 /mnt/disco2
  printf 'username=dhexen\npassword=LA_CONTRASEÑA\n' | sudo tee /root/.smb-nas >/dev/null
  sudo chmod 600 /root/.smb-nas
  # en /etc/fstab:
  //192.168.1.21/Disco1 /mnt/disco1 cifs vers=2.0,credentials=/root/.smb-nas,uid=1000,gid=1000,_netdev,nofail,x-systemd.automount 0 0
  //192.168.1.21/Disco2 /mnt/disco2 cifs vers=2.0,credentials=/root/.smb-nas,uid=1000,gid=1000,_netdev,nofail,x-systemd.automount 0 0
  ```

  Después `sudo systemctl daemon-reload` y `ls /mnt/disco1`.

**Si es un Mac:** Finder → Ir → Conectarse al servidor → `smb://192.168.1.21/Disco1`, usuario `dhexen`.

## Si algo falla

- **«Varias conexiones a un servidor por parte del mismo usuario con más de un nombre de usuario no están
  permitidas» (error 1219):** Windows tiene otra conexión abierta al NAS (por ejemplo, como invitado de antes). Abre
  una consola y ejecuta `net use * /delete /y`, y vuelve a conectar (el script ya lo hace con sus dos letras).
- **No conecta aunque la contraseña es buena** (error 1240, «no autorizada para iniciar sesión desde este equipo», o
  acceso denegado): ese PC sigue exigiendo la firma. Ejecuta el comando de PowerShell del principio como
  administrador y vuelve a conectar.
- **Contraseña rechazada:** prueba con el usuario `192.168.1.21\dhexen`. Si la contraseña se ha perdido, se cambia en
  el NAS: `ssh root@192.168.1.21`, `smbpasswd dhexen` y guárdalo en la flash con `/usr/sbin/loadsave_settings -sf`.
  Después hay que cambiarla en cada PC (Administrador de credenciales de Windows → Credenciales de Windows →
  192.168.1.21).
- **No encuentra la ruta (error 53/67):** comprueba que el NAS responde (`ping 192.168.1.21`). Usa siempre la IP: el
  nombre del NAS (`DNS-320L-81F857`) no se anuncia de forma que Windows 11 lo encuentre siempre.
- **Comprobar el NAS sin contraseña:** `python3 nas/sondear-smb.py` debe decir «SMB1 rechazado» y «SMB2 … firma
  disponible» (en SMB2 siempre se anuncia como disponible; lo que importa es que no salga «obligatoria», y con
  `server signing = disabled` el NAS no firma si el PC no lo exige). En el NAS, `smbstatus -b` lista qué PCs están conectados.

## Mantenimiento

- **No guardes la configuración de Samba desde la web de Alt-F** (Services → Network → smb) sin revisar después
  `smb.conf`: esa página reescribe los recursos desde cero y quita los `veto files` (volverían a verse
  `credenciales-casa` y `tablero-despertar`). La casilla de SMB1 de esa página activa o desactiva la línea
  `min protocol = SMB2`.
- Tras editar `smb.conf` a mano: `PATH=/sbin:/usr/sbin:/bin:/usr/bin /etc/init.d/S61smb reload` (no corta las
  conexiones abiertas) y `/usr/sbin/loadsave_settings -sf` para guardarlo en la flash. Por SSH sin terminal el `PATH`
  no incluye `/sbin` ni `/usr/sbin`: `rcsmb`, `loadsave_settings` o el propio `S61smb reload` fallan con «not found».
- Volver a permitir SMB1 (solo si algún aparato viejo lo necesita): cambiar `min protocol = SMB2` por
  `#min protocol = SMB2`, recargar y guardar en la flash.
