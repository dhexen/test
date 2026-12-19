# Impresora HP LaserJet MFP M140w en la red (T-007)

**Problema:** el PC de sobremesa no tiene wifi ni la impresora enchufada por USB, así que no puede imprimir.

> **Decidido (08/12/2026): unir la impresora a la wifi de casa** y no tocar el mini PC; **sin IP fija** (se
> añade en Windows desde la lista de dispositivos encontrados). Los planes B y C se quedan aquí solo por si la
> wifi no funcionara.

## Lo primero: probablemente no haga falta el mini PC

En casa, la wifi y los cables son **la misma red** (192.168.1.0/24): el router hace de puente entre las dos. Si
la impresora se conecta **a la wifi de casa** (no en modo «Wi-Fi Direct», que es una red aparte que crea ella
misma), cualquier PC con cable la ve como una impresora de red más, sin intermediarios.

Al principio la impresora no aparecía en la red porque estaba apagada. **El 08/12/2026, tras encenderla y
pulsar WPS, ya está en la wifi de casa**, comprobado desde el mini PC (por cable):

| Dato | Valor |
|---|---|
| IP (por DHCP) | **192.168.1.131** |
| MAC | `48:ea:62:08:7d:3d` |
| Nombre en la red (mDNS) | `HP LaserJet MFP M140w (087D3D)` |
| Protocolos | IPP en el 631 (`ipp://192.168.1.131/ipp/print`) y RAW en el 9100 |
| Sin driver | Mopria 2.2 y AirPrint (PCLm, PWG raster, URF) |
| Avisos que daba | tóner bajo, bandeja sin papel |

Cómo unirla a la wifi de casa (cualquiera de las tres):

1. **WPS**: pulsa WPS en el router y, en menos de 2 minutos, mantén pulsado el botón de wifi de la impresora
   hasta que su luz parpadee. Cuando la luz queda fija, está conectada.
2. **App HP Smart** (móvil o un PC con wifi): «Añadir impresora» y sigue el asistente.
3. **Página web de la impresora** (con un PC conectado por USB o por Wi-Fi Direct): Red → Inalámbrico → elegir
   la red de casa y poner la contraseña.

Para comprobarlo: mantén pulsado el botón de información (ⓘ) de la impresora y saldrá una hoja con su IP. O,
desde cualquier PC de la red (también el sobremesa con Windows):

```bash
python buscar-impresora.py      # busca equipos con IPP (631) o 9100 abiertos y dice su IP
```

Conviene reservar esa IP en el router (DHCP estático) para que no cambie.

En el PC de sobremesa (Windows): Configuración → Bluetooth y dispositivos → Impresoras → **Agregar
dispositivo**. Si no aparece sola: «La impresora que deseo no está en la lista» → «Agregar una impresora por su
dirección TCP/IP» → la IP de la hoja. Windows 11 la instala sin driver (Mopria); si no, el driver de HP.

**Ventajas:** no depende de que haya otro equipo encendido, se escanea igual que ahora, cero mantenimiento.

## Plan B: por USB al mini PC (descartado; solo si falla la wifi)

Si la wifi de la impresora no va bien donde está (o se prefiere el cable), se puede enchufar por USB al mini PC
y que este la publique en la red. Está preparado en [`instalar-en-minipc.sh`](instalar-en-minipc.sh):

```bash
# en el mini PC, con la impresora ya enchufada por USB
cd ~/tablero-agente/repos/dhexen__test/impresora   # o donde esté el repo
./instalar-en-minipc.sh comprobar    # sin sudo: ¿la ve por USB? ¿habla IPP-over-USB?
sudo ./instalar-en-minipc.sh         # instala ipp-usb y la publica en la LAN
```

Cómo funciona: la M140w (como casi todas las HP recientes) habla **IPP por USB**. `ipp-usb` la expone en la red
**tal cual**, como si fuera una impresora de red con AirPrint/Mopria, en `ipp://agente-minipc.local:60000/ipp/print`,
y la anuncia por mDNS. Imprimir y escanear (eSCL) funcionan igual que si estuviera en red. No hace falta CUPS ni
driver en Linux, que es lo bueno: Ubuntu **no trae driver** (hpcups) para este modelo, solo funciona «driverless».

Lo que hay que comprobar al enchufarla: `comprobar` mira que la impresora ofrezca la interfaz IPP-over-USB
(clase USB 7/1/4). Si no la ofreciera, habría que montar CUPS con el driver de Windows en el PC (cola «raw»),
más frágil; en ese caso, mejor la wifi.

En Windows: Agregar impresora → «Seleccionar una impresora compartida por nombre» →
`http://agente-minipc.local:60000/ipp/print` (o con la IP del portátil, 192.168.1.22).

### La pega: el mini PC se apaga solo

El mini PC está pensado para **apagarse cuando el agente no tiene trabajo** (`minipc-apagado-inactivo`) y
encenderse por WoL. Con la impresora colgada de él, solo se podrá imprimir **con el mini PC encendido**. Opciones:

| Opción | Cómo | Pega |
|---|---|---|
| Despertarlo antes de imprimir | `python despertar.py` (repo `tablero`, carpeta `despertador-nas`) desde el sobremesa, esperar ~1 min, imprimir | un paso más cada vez; se vuelve a apagar a los ~6-12 min |
| Dejarlo siempre encendido | `sudo touch /etc/minipc/no-apagar` | consume todo el día (pocos W, pero se pierde el ahorro) |
| Encendido en horario | timer que crea/borra `/run/minipc/no-apagar` (p. ej. 8-23 h) | hay que hacerlo; fuera de horario, despertarlo |

### Plan C: el NAS (siempre encendido)

El NAS (D-Link DNS-323 con Alt-F, 192.168.1.21) está siempre encendido y tiene USB. Alt-F puede compartir
impresoras USB, pero es un equipo muy limitado y la M140w no tiene driver en Linux: habría que mandarle los
trabajos «en crudo» desde el driver de Windows (p910nd / puerto 9100), sin escáner y sin garantía de que
funcione. Solo si fallan las dos anteriores.

## Pasos que quedan (los tuyos)

1. ~~WPS en el router + botón de wifi de la impresora~~ Hecho: está en 192.168.1.131.
2. ~~Fijar la IP~~ **Decidido: no se fija** (con la cuenta 1234 el router no guarda la reserva; ver abajo).
   La impresora sigue por DHCP y Windows la sigue por su nombre, no por la IP.
3. En el sobremesa (Windows 10/11): Configuración → Bluetooth y dispositivos → Impresoras y escáneres →
   **Agregar dispositivo** y elegir **«HP LaserJet MFP M140w (087D3D)»** de la lista que aparece. **No** usar
   «Agregar por dirección TCP/IP»: así Windows la busca por su nombre en la red (WSD/mDNS) y la vuelve a
   encontrar aunque el router le cambie la IP. Poner papel e imprimir una página de prueba.
4. Si algún día deja de imprimir: `python buscar-impresora.py` dice su IP actual. Si ha cambiado y Windows no
   la encuentra sola, quitarla y volver a añadirla desde la lista.

Si la wifi no llega bien donde está la impresora, volver al plan B.

## Fijar la IP: lo que se probó en el router (08/12/2026)

- Router: **GRG-4280us** (ONT de fibra, web Realtek/Boa en http://192.168.1.1). DHCP con rango
  **192.168.1.128-253**; lo que esté por debajo de .128 no lo reparte el router.
- La reserva se hace en LAN → LAN Interface Settings → botón «MAC-Based Assignment» (`/admin/macIptbl.asp`),
  que sí aparece con la cuenta 1234. Pero **el router acepta el formulario y no guarda nada**: responde como si
  todo fuera bien (301 a la misma página) y la tabla sigue vacía.
- Comprobado de tres formas, siempre con 1234/1234: con un cliente propio en Python, con un **navegador real**
  (Chromium headless con Playwright, en Docker: envía exactamente el mismo formulario) y con una MAC inventada
  (`02-00-00-00-00-01` → .250) para descartar que sea cosa de la impresora. En ningún caso se guarda, y la
  impresora sigue renovando su IP con una concesión normal (no fija). Si la suma de comprobación del formulario
  está mal, el router responde 400, así que el envío llega bien: lo que falta es permiso para guardar.
- Conclusión: con esta cuenta no se puede. Hace falta la de administrador, que suele tener solo el operador.
- Alternativas:
  - **IP fija en la propia impresora**, fuera del rango del router (p. ej. 192.168.1.50; máscara 255.255.255.0,
    puerta de enlace y DNS 192.168.1.1), desde su web (http://192.168.1.131 → Red → IPv4). Si la IP queda mal,
    se arregla por USB o restaurando la red de la impresora.
  - **No fijarla**: Windows la encuentra por su nombre en la red (mDNS/WSD), así que aunque cambie la IP suele
    seguir funcionando si se añade «por nombre» y no por IP.

### ¿Es por ser wifi? No

La reserva va por MAC y vale igual para wifi que para cable: el DHCP del router es el mismo. La impresora pide su
IP al router como cualquier otro equipo; en su tabla de clientes DHCP sale como `NPI087D3D`, 192.168.1.131,
MAC `48:ea:62:08:7d:3d`. Lo que impide la reserva es que la cuenta 1234 no tiene permiso para guardar.

### El «Print Server» del router

En la cuenta 1234 sí sale Advance → Print Server (`/admin/printServer.asp`), pero solo enseña las URL de las
impresoras **enchufadas por USB al router**. Ahora la lista está vacía. Usarlo sería otra forma de conectar la
impresora (USB al router en lugar de wifi):

- **A favor:** la dirección sería la del router (192.168.1.1), que no cambia nunca.
- **En contra:** hay que llevar la impresora junto al router y cablearla. El escáner por red deja de funcionar
  (estos print servers solo pasan trabajos de impresión). En el PC hay que instalar el driver de HP y añadirla
  por la URL que dé el router. Con la wifi, que ya funciona, no aporta nada más.
