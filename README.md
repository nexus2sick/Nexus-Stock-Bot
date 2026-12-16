# Nexus-Stock-Bot
Discord bot for Nexus Stock

## Persistencia del ranking

En Render, configura `DATABASE_URL` con la URL de una base PostgreSQL gratuita.
El bot crea la tabla de reputación al iniciar y guarda ahí el ranking y las ventas,
para que sobrevivan a reinicios y despliegues. Si Render no encuentra `DATABASE_URL`,
no inicia en Render para evitar continuar usando almacenamiento temporal.

En ejecución local se usa `reputation.json`. Si la tabla de la base de datos aún está
vacía y ese archivo existe al iniciar, el bot lo importa automáticamente. No subas un
respaldo con datos de usuarios al repositorio; consérvalo fuera del código.

Para recuperar compras guardadas en Discord, configura la base de datos y despliega
el bot. Luego, como dueño del servidor, ejecuta `/recuperar_reputacion`. El bot lee
los mensajes del canal de reputación en orden; necesita permiso para ver el canal y
leer su historial. Los mensajes de compra deben seguir existiendo. Si no encuentra
registros, no modifica los datos.

## Rol Admin limitado

El rol indicado por `CO_ADMIN_ROLE_NAME` puede usar los comandos slash y comandos
administrativos de prefijo del bot desde cualquier canal, incluido `/vouch`.
`/drop` sigue limitado a `#drops` y `/cerrar` solo funciona en tickets. `/clear`
incluye los mensajes del dueño; `/fullclear` los conserva. Los comandos de canal
solo crean canales de texto o editan nombre/tema; no borran canales ni cambian sus
permisos. Las restricciones propias de cada comando (por ejemplo, jerarquía de
roles al moderar) se mantienen.

`/clear` borra la cantidad indicada (de 0 a 10,000) del historial del canal actual.
`/fullclear` solicita confirmación antes de borrar todo el historial borrable de ese
canal, incluidos mensajes antiguos. Ambos preservan mensajes fijados; `/clear`
incluye los mensajes del dueño, mientras que `/fullclear` los conserva. El bot
necesita `Manage Messages` y `Read Message History` en el canal.

No concedas a ese rol `Administrator`, `Manage Messages`, `Manage Channels`,
`Manage Server` ni `Manage Roles`: esos permisos de Discord permitirían saltarse las
protecciones del bot. El bot necesita `Manage Messages`, `Manage Channels`,
`Ban Members` y `Moderate Members`, y su rol debe estar por encima del rol Admin y
de los miembros a los que moderará. El bot agrega el rol Admin a los tickets
existentes y nuevos al conectarse.

## Moderación automática de mensajes

La lista `PROHIBITED_WORDS` de `config.py` incluye insultos y términos explícitos de
contenido sexual, drogas y prostitución. Las coincidencias no distinguen mayúsculas,
ignoran las URLs, eliminan el mensaje y aplican un timeout de 10 minutos; no es un
baneo permanente. La palabra `trans` también está en la lista y se bloquea incluso
cuando se usa en un contexto neutral.

## Registro de nuevos miembros

Cuando alguien se une, el bot publica en el canal configurado por
`MOD_LOG_CHANNEL_ID` o `MOD_LOG_CHANNEL_NAME` su usuario, ID, fecha de creación de
la cuenta, fecha de entrada al servidor, si es un bot y sus roles. Configura ese
canal para que solo el equipo autorizado pueda verlo. El comando
`/info_miembro usuario:` permite al dueño o al rol Admin consultar los mismos datos
de un miembro; la respuesta es privada. Discord no proporciona a los bots las
direcciones IP, correos electrónicos, ubicación, estado de 2FA ni datos del
dispositivo de los miembros.

## Nexus Drop

El comando `/drop` pide premio, descripción, imagen adjunta opcional, duración y
cantidad de ganadores. La imagen se adjunta directamente desde Discord, igual que
en `/vouch`; el bot la vuelve a adjuntar al mensaje del Drop. Solo el dueño o Staff
autorizado puede crear o finalizar Drops. La participación está abierta a los
miembros del servidor. El botón `PARTICIPANTES` muestra la lista de inscritos de
forma privada solo al creador del Drop o al Staff autorizado. Discord muestra los
botones en el mensaje público; el bot rechaza los clics de usuarios no autorizados.

Configura `DROP_CHANNEL_NAME = "drops"` o indica el ID en `DROP_CHANNEL_ID`. El
comando y el envío del formulario se validan en ese canal; fuera de él, `/drop`
responde con un aviso y no publica nada.
La duración permitida es de 1 minuto a 30 días y acepta formatos como `10m`, `1h`
o `2d`; se permiten de 1 a 20 ganadores.
Al ganar, se anuncia al usuario y se le indica que abra un ticket en
`TICKET_OPEN_CHANNEL_ID` para reclamar el premio.

Los Drops, participantes y resultados se guardan en la tabla PostgreSQL
`nexus_drops` cuando `DATABASE_URL` está configurada, y sus botones siguen
funcionando después de reiniciar el bot. En ejecución local sin base de datos se
usa `drops.json`.

## Sorteos

`/sorteo_iniciar` acepta una imagen opcional JPG, PNG, GIF o WEBP junto con el
premio, duración y cantidad de ganadores. El botón `PARTICIPANTES` muestra la
lista de forma privada al creador o al Staff autorizado. Al terminar el sorteo o
hacer un reroll, el bot menciona a los ganadores y les indica que abran un ticket
en el canal configurado por `TICKET_OPEN_CHANNEL_ID` para reclamar el premio.

## Encuestas Nexus Stock

`/encuesta` abre un formulario para Staff con pregunta, opciones (una por línea,
de 2 a 25), duración e imagen opcional. El embed muestra el conteo y el porcentaje
por opción con un gráfico GIF de barras redondeadas, en gris oscuro y rojo; las
barras se animan suavemente al cambiar los votos. Conserva la barra lateral roja,
pero las opciones usan botones grises. Discord no permite que el estado de selección
de un botón público sea distinto para cada usuario, por lo que la selección se
confirma en privado. Un voto nuevo reemplaza el anterior. Tras votar, el usuario
recibe una confirmación privada con `Eliminar mi voto`; así puede retirar solo su
voto. El control de Staff incluye una acción confirmada para borrar todos los votos
de una encuesta activa. Los resultados y cambios de voto se guardan en
`surveys.sqlite3` (o en la ruta indicada por `SURVEYS_DB_PATH`) y las encuestas
activas continúan después de reiniciar el proceso.

El botón `FINALIZAR ENCUESTA` se publica en `#chat-admins`, que debe estar oculto
a `@everyone` y accesible al Staff. El bot verifica además que quien lo use sea
Staff autorizado. Este control va aparte para conservar las 25 opciones en el
mensaje principal. En ese mismo control, `VOTANTES` muestra de forma privada los
nombres de quienes votaron, agrupados por opción; si la lista es larga, aparece
paginada. La encuesta también finaliza automáticamente y publica
porcentajes, conteos y ganadores o empate. El formulario de imagen requiere
`discord.py` 2.7 o superior. Las gráficas animadas se generan con Pillow, incluido
en `requirements.txt`.

En Render, SQLite solo persiste entre despliegues si `SURVEYS_DB_PATH` apunta a un
disco persistente montado en el servicio. El sistema actual usa un worker gratuito;
su sistema de archivos local no es una garantía de almacenamiento persistente.

## Menciones repetidas al dueño

El bot cuenta las menciones de cada usuario al dueño del servidor en una ventana
móvil de 48 horas: la segunda genera un aviso; la tercera aplica 5 minutos de
timeout, la cuarta 10, la quinta 30 y la sexta o posteriores 1 hora. Los eventos
se guardan en `owner_mentions.sqlite3` (o en `OWNER_MENTION_DB_PATH`) para que
reiniciar el bot no reinicie el contador. En Render, configura esa ruta en un disco
persistente para conservar el historial entre despliegues.

## ATH Móvil

`/ath` permite seleccionar el ATH de NEXUS o NOXY. Los números y nombres se
configuran por separado en `config.py` mediante `ATH_NEXUS_PHONE`,
`ATH_NEXUS_NAME`, `ATH_NOXY_PHONE` y `ATH_NOXY_NAME`.

## Publicar cuentas

`/publicar_cuenta` permite al dueño o al rol configurado en `CO_ADMIN_ROLE_NAME`
publicar una cuenta con título, precio, descripción y hasta cuatro fotos PNG, JPG,
GIF o WEBP. Los botones de flecha permiten recorrer las fotos y `Comprar cuenta`
abre un ticket de compra. Los controles del anuncio continúan funcionando después
de reiniciar el bot.
