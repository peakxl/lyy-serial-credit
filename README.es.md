# Crédito remoto por puerto serie — máquina de gancho (placa YJSK-XS V2.0)

**Español** · [English](README.md)

Ejemplo para añadir partidas a una máquina de gancho desde un ordenador (y, más adelante, desde un ESP32) a través del puerto serie «Le Yao Yao» (LYY) de la placa base. Incluye un script de pruebas por línea de comandos y una pequeña web con código QR.

> ⚠️ Úsalo solo en máquinas propias. No modifica la configuración de la máquina y no usa ninguna plataforma externa.

**Fecha de la prueba:** 15/12/2026
**Resultado:** ✅ Un ordenador puede añadir créditos a la máquina enviando una trama por el puerto serie «Le Yao Yao» (LYY). No hace falta relé ni soldar.

---

## 1. Qué se ha probado

- Placa base de la máquina: **YJSK-XS V2.0**.
- Puerto: conector blanco de 5 pines (tipo XH, paso 2,54 mm), en la parte inferior central de la placa, con la serigrafía de «Le Yao Yao» (LYY) en caracteres chinos.
- Adaptador USB-TTL **CH340** (AZ-Delivery) con el puente amarillo en **5V**.
- Ordenador: Mac con Python 3 y `pyserial`.

## 2. Conexión

Pines del conector, contados **de arriba abajo**:

| Pin | Función | Conectar a |
|---|---|---|
| 1 | +5 V | **NO conectar** |
| 2 | Señal (RX de la placa) | **TXD** del adaptador |
| 3 | Señal (TX de la placa) | **RXD** del adaptador |
| 4 | GND | **GND** del adaptador |
| 5 | **12 V** | **NO conectar nunca** (quema el adaptador) |

Colores de los cables usados en la prueba: pin 2 **blanco**, pin 3 **morado**, pin 4 **azul** (azul = GND del adaptador, confirmado). Blanco = TXD y morado = RXD (confirmado). Los tres cables van en el mismo orden, sin cruzarse: los pines **TXD, RXD, GND** del adaptador corresponden, por orden, a los pines **2, 3 y 4** de la placa. Se puede usar un cable plano de 3 hilos.

Avisos importantes:
- Los pines **VCC / 5V / 3V3 del adaptador no se conectan**.
- El **puente amarillo** del adaptador tiene que estar puesto en la posición **5V**. Sin el puente, el chip CH340 se queda sin alimentación: el LED se enciende, pero el ordenador no detecta el puerto.
- Hacer las conexiones con la máquina **apagada**.
- Si la placa no responde, intercambiar los cables de los pines 2 y 3. Un cruce equivocado no daña nada a estos niveles.
- Los conectores Dupont hembra quedan algo flojos en el conector XH. Conviene sujetarlos con cinta.

## 3. Protocolo (resumen)

- Serie **38400 baudios, 8 bits, sin paridad, 1 bit de parada**, TTL 5 V.
- Trama: `AA | LEN | INDEX | CMD | DATOS… | CHECK | DD`
  - `LEN` = número de bytes de INDEX + CMD + DATOS + CHECK
  - `INDEX` = `01` el ordenador (maestro), `02` la placa
  - `CHECK` = XOR de LEN, INDEX, CMD y todos los bytes de datos
  - Los valores de 2 bytes van en little-endian.
- El ordenador es el maestro para consultas y créditos. La placa solo envía dos tramas por su cuenta: el informe de contadores `13` y la pregunta de estado de red `19` (ver sección 7).

| Comando | Envío | Respuesta de la placa |
|---|---|---|
| `01` Consulta de enlace | `AA 0B 01 01 00 00 00 00 00 00 00 00 0B DD` | `AA 05 02 01 <id 2 bytes> CHK DD` |
| `03` Añadir crédito (1 moneda) | `AA 08 01 03 <seq> 01 00 01 00 CHK DD` | `AA 04 02 03 01 04 DD` = éxito (`00` = fallo) |

**Número de secuencia (`seq`):** cada crédito nuevo lleva `seq + 1`, empezando en `0x10`. Si un crédito no recibe respuesta y se reenvía, se repite **el mismo** `seq`, para que la placa no lo cuente dos veces.

## 4. Resultados reales (15/12/2026)

```
Consulta   TX  AA 0B 01 01 00 00 00 00 00 00 00 00 0B DD
           RX  AA 05 02 01 EB 18 F5 DD        -> respuesta válida, id 6379
Crédito    TX  AA 08 01 03 10 01 00 01 00 1A DD   (seq 0x10)
           RX  AA 04 02 03 01 04 DD           -> ÉXITO, la máquina mostró +1
Crédito    TX  AA 08 01 03 11 01 00 01 00 1B DD   (seq 0x11)
           RX  AA 04 02 03 01 04 DD           -> ÉXITO
Crédito    TX  AA 08 01 03 12 01 00 01 00 18 DD   (seq 0x12)
           RX  (sin respuesta)                -> pendiente de revisar
```

Observaciones:
- Al conectar y desconectar cables llegaron algunos bytes sueltos `00` (ruido de contacto). No afectan.
- El tercer crédito (`seq 0x12`), enviado 5 s después del segundo, no recibió respuesta. **Pendiente:** confirmar si la máquina lo sumó, y en caso contrario reenviarlo con el mismo `seq`. Probablemente fue un mal contacto. Una aplicación real debe reintentar con el mismo `seq` cuando no hay respuesta.
- **Página QR** (`qr_credit_server.py`) probada con la máquina real el 15/12/2026: el móvil escanea el QR, pulsa el botón y la máquina suma +1.
- **Pendiente:** comprobar que el monedero físico sigue funcionando con normalidad.

## 5. Cómo usar el script

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python lyy_test.py selftest                       # comprobación sin hardware
.venv/bin/python lyy_test.py ports                          # buscar el puerto (/dev/cu.usbserial-XXXX)
.venv/bin/python lyy_test.py query  /dev/cu.usbserial-XXXX  # ¿responde la placa?
.venv/bin/python lyy_test.py credit /dev/cu.usbserial-XXXX 0x11   # 1 crédito, seq 0x11
.venv/bin/python lyy_test.py watch  /dev/cu.usbserial-XXXX 600    # consulta cada 0,5 s y, en cuanto
                                                                  # la placa responda, envía 1 crédito
```

Prueba de bucle del adaptador (sin la máquina): unir TXD y RXD con un cable y ejecutar `query`. Se tiene que recibir exactamente lo enviado.

En Windows el puerto se llama `COM3`, `COM4`, … en lugar de `/dev/cu.usbserial-XXXX`.

## 6. Página web con código QR

`qr_credit_server.py` monta una pequeña web en el ordenador conectado a la máquina. El invitado escanea un código QR con el móvil, se abre una página con el botón **«Añadir 1 partida»** y, al pulsarlo, el ordenador envía 1 crédito a la máquina.

```bash
.venv/bin/python qr_credit_server.py                 # detecta el adaptador solo
.venv/bin/python qr_credit_server.py --dry-run       # prueba sin máquina
```

- Al arrancar, el servidor consulta la placa y muestra si responde. También muestra la dirección de la página para invitados.
- Para ver e imprimir el QR, abrir **http://localhost:8080/qr** en el mismo ordenador.
- El móvil tiene que estar en la **misma red Wi-Fi** que el ordenador.
- El enlace del QR lleva un código secreto (`?t=...`). Sin ese código, la página no funciona. Por defecto se genera uno nuevo en cada arranque, así que hay que reimprimir el QR. Para que sea fijo, usar `--token MICODIGO`.
- Entre dos créditos tiene que pasar un tiempo mínimo, para todos los usuarios: `--cooldown 5` (segundos, valor por defecto).
- Cada pulsación envía 1 moneda. Si la placa no responde, se reenvía hasta 2 veces con el mismo `seq`. El último `seq` se guarda en `.lyy_seq` para seguir la numeración después de reiniciar.

## 7. Leer los contadores (monedas y muñecos que salen)

El protocolo (V1.0.2.2, sección 3.6) tiene una trama que la **placa envía por su cuenta**, el comando `13`. Informa de lo ocurrido desde su informe anterior:

| Byte | Campo |
|---|---|
| `Data[0]` | número de secuencia (el mismo número otra vez = trama reenviada) |
| `Data[1]` | código de avería (0 = sin avería) |
| `Data[2]` | monedas introducidas (incremento) |
| `Data[3]` | **premios entregados (muñecos)** (incremento) |
| `Data[4]` | recaudación (incremento) |
| `Data[5-6]` | reservado |

Ejemplo: `AA 0A 02 13 10 00 03 01 03 00 00 0A DD` = seq 0x10, sin avería, +3 monedas, +1 premio, +3 de recaudación.

El ordenador tiene que responder `AA 03 01 13 11 DD`. Mientras no lo haga, la placa reenvía la misma trama con el mismo número de secuencia. Los scripts responden a cada informe, suman cada número de secuencia una sola vez y guardan los totales en `.lyy_counters.json`. Además, cada informe se apunta como una línea en `lyy_counters.csv`.

La placa también puede preguntar por el estado de red de la caja (`AA 03 02 19 18 DD`). Los scripts responden «señal 31, en línea» (`AA 05 01 19 1F 00 02 DD`). En el PDF, la tabla de esta respuesta pone `LEN 03`, pero lista 2 bytes de datos, así que la longitud correcta es `05`.

```bash
.venv/bin/python lyy_test.py counters /dev/cu.usbserial-XXXX   # escuchar y sumar (Ctrl+C para parar)
.venv/bin/python lyy_test.py totals                            # totales y resumen por día
```

`qr_credit_server.py` hace lo mismo en segundo plano mientras sirve la página QR. Los totales se ven en **http://localhost:8080/stats** en el mismo ordenador. Los dos comandos envían también la consulta de enlace cada pocos segundos (`--poll`, 10 s por defecto), como hace una caja de pago real, por si la placa solo informa a una caja que cree conectada.

**Probado con una máquina de gancho real el 17/12/2026** (placa con id 5194, no la YJSK-XS del 15/12). Funciona:

```
13:57:13  RX AA 0A 02 13 1B 00 02 02 00 00 00 00 DD  -> +2 monedas, +2 premios (guardados desde el encendido; los envió en cuanto respondió una caja)
14:01:13  RX AA 0A 02 13 1C 00 00 01 00 00 00 06 DD  -> +1 premio, ~10 s después de la partida
14:03:40  informe seq 0x1F                            -> +1 moneda (moneda física)
          TX AA 03 01 13 11 DD tras cada informe; la placa no los reenvió
```

- La placa informa de **cada premio y cada moneda física en pocos segundos**, con un informe para cada uno.
- **Los créditos QR (`03`) no cuentan como monedas** en este informe. Las partidas pagadas hay que contarlas por nuestra parte (`credits_sent` en `/stats`).
- La recaudación siempre salió 0 en esta placa.
- Los totales cuentan **desde que se conecta el ordenador**. Los totales históricos de la máquina no se pueden leer con este protocolo.
- La primera vez, la placa no respondió hasta que se intercambiaron TX y RX.
- Esta placa envía además `AA 04 02 D4 01 D3 DD` cada segundo. El comando `D4` no está en el PDF. No se responde, y no parece que falle nada. Idea sin probar: responder `AA 03 01 D4 D6 DD`.
- Pendiente: comparar con los contadores del menú de la máquina.

Vista en directo: `python3 monitor.py` (con `qr_credit_server.py` en marcha) muestra los muñecos entregados, las monedas y los últimos informes, y pita cuando sale un muñeco.

## 8. Normas de seguridad

- Como máximo **1 crédito por comando** (el script lo impone).
- Enviar solo los comandos `01`, `03` y `05`, además de las respuestas a `13` y `19`. **No** usar el comando `06` (configurar parámetros) ni otros, porque pueden cambiar la configuración de la máquina.
- No conectar nunca los pines de alimentación (1 = 5 V, 5 = 12 V).

## 9. Siguiente paso: ESP32 + NFC

El mismo protocolo puede salir de un ESP32 por una UART a 38400 8N1. El microcontrolador solo tiene que:
1. Enviar la consulta `01` al arrancar y comprobar la respuesta.
2. Al leer una etiqueta NFC válida, enviar la trama `03` con 1 moneda y un `seq` nuevo.
3. Esperar `AA 04 02 03 01 04 DD`. Si no llega en ~1 s, reenviar con el mismo `seq`.

⚠️ La placa trabaja con señales TTL de **5 V** y el ESP32 con **3,3 V**. Antes de conectarlo hay que adaptar los niveles (convertidor de nivel o divisor en la línea TX de la placa → RX del ESP32) y unir las masas (GND). Esta parte todavía **no** se ha probado.

## Archivos

| Archivo | Qué hace |
|---|---|
| `lyy_test.py` | Construye y analiza las tramas del protocolo; comandos `selftest`, `ports`, `listen`, `query`, `params`, `credit`, `watch`, `counters` y `totals` |
| `qr_credit_server.py` | Servidor web: QR → página con botón → 1 crédito; también lee los contadores (`/stats`) |
| `monitor.py` | Vista en directo en la terminal de los muñecos entregados y las monedas (lee `/stats`) |
| `requirements.txt` | Dependencias de Python (`pyserial`, `qrcode`) |

## Licencia

MIT. Ver `LICENSE`.
