# Manual del administrador — Matriabot

Este manual explica cómo usar el **dashboard** de Matriabot para crear y configurar chatbots,
cargar documentos, controlar accesos y gasto, y atender las consultas de las personas.
Está pensado para administradores y operadores del sistema; no requiere conocimientos de
programación.

> Para los aspectos técnicos del despliegue (servidor, base de datos, SMTP, Apache), ver el
> `README` y los archivos de `docs/`.

---

## 1. Conceptos básicos

- **Chatbot (bot):** un asistente con su propia personalidad, sus documentos, su API key de
  IA, su límite de gasto y sus contactos. Cada bot es independiente de los demás.
- **Documentos (base de conocimiento):** PDF, TXT o DOCX que el bot usa para responder. El
  sistema los procesa (los divide en fragmentos y los indexa) en segundo plano.
- **Archivos descargables:** PDFs que el bot ofrece como link cuando el usuario los pide
  (formularios, guías). **No** se usan para responder preguntas; ver sección 6.
- **Consultas ("Hablar con una persona"):** pedidos de contacto humano que deja el usuario
  final desde el chat.
- **Dashboard:** la aplicación web de administración. El usuario final **no** la usa; solo
  interactúa con el chat.

---

## 2. Ingreso y roles

Se ingresa con usuario y contraseña. Las pantallas y acciones que ve cada persona dependen de
su **rol**:

| Rol | Qué puede hacer |
|---|---|
| **Viewer** (visualizador) | Ver los bots a los que tiene acceso, sus conversaciones, estadísticas y consultas. No modifica nada. |
| **Operator** (operador) | Todo lo de viewer, más: editar la personalidad del bot (nombre, descripción, bienvenida, system prompt, contacto, preguntas de ejemplo), subir y borrar documentos y archivos descargables, y marcar consultas como resueltas. |
| **Admin** | Todo lo de operador, más: crear y borrar bots, configurar el modelo de IA y la API key del bot, el límite de gasto, el RAG (Top K y umbral), la publicación del bot, asignar accesos a otros usuarios y crear API keys de acceso al chat. Igual que el resto, ve **solo** los bots de los que es dueño o que tiene asignados. |
| **Superadmin** | Todo lo anterior sobre **todos** los bots, más: crear y editar usuarios, administrar los proveedores de IA globales, subir los logos institucionales (Gobierno y Modernización) y ver el listado global de consultas de todos los bots. |

**Alcance por bot:** un operador o viewer solo ve y edita los bots que **creó** o a los que
fue **asignado** (ver sección 12). Dentro de un bot asignado, un operador puede editar los
textos de personalidad y contacto, pero **no** el modelo, el gasto ni la publicación.

---

## 3. Pantalla principal (Dashboard)

Muestra los totales de la cuenta: cantidad de bots, documentos listos, conversaciones y
tokens usados, más la lista de los bots recientes. Los totales se limitan a los bots que la
persona puede ver.

---

## 4. Crear y configurar un chatbot

### 4.1 Crear el bot (admin)
En **Chatbots → Nuevo chatbot** se completa el nombre, la descripción, el proveedor y modelo
de IA y el system prompt inicial. Luego se entra al bot para completar el resto.

### 4.2 Pestaña Configuración

**Personalidad (admin, operador y dueño):**
- **Nombre del bot** y **descripción**.
- **Avatar:** imagen del bot (PNG, JPG, GIF, WEBP o SVG; máx. 2 MB).
- **Logo del organismo:** logo institucional del área dueña del bot (aparece junto al logo de
  Gobierno en el encabezado del chat).
- **Mensaje de bienvenida:** lo primero que ve el usuario al abrir el chat.
- **System prompt (personalidad):** la forma de hablar del bot. Describí el tono, el personaje
  o rol y las restricciones. Ver la sección 13 sobre cómo se comporta el bot.
- **Preguntas de ejemplo (hasta 4):** botones que aparecen al inicio del chat para guiar al
  usuario. Al tocar una, el texto se copia al campo de escritura para que el usuario lo edite
  o lo complete antes de enviarlo. Dejarlas vacías oculta la sección.
- **Contacto para intervención humana:** email y/o WhatsApp (con código de país, sin `+`).
  Si se carga al menos uno, aparece el botón 🆘 en el chat y las consultas se pueden enviar
  por el formulario (sección 8).

**Modelo de IA (solo admin):**
- **Proveedor y modelo:** OpenAI, Anthropic, Google u Ollama (local) y el modelo específico.
- **Temperatura:** qué tan creativas son las respuestas (más alta = más variación).
- **Max tokens:** largo máximo de cada respuesta.

**RAG — búsqueda en documentos (solo admin):**
- **Top K:** cuántos fragmentos de documentos se le pasan al modelo en cada pregunta. Más
  fragmentos dan más información pero también más contexto (más costo y, con algunos modelos,
  menos fidelidad a la personalidad). Un valor de 3 a 5 suele alcanzar.
- **Umbral de similitud:** qué tan parecido tiene que ser un fragmento a la pregunta para
  usarse. Más alto = respuestas más estrictas.

**API key y consumo (solo admin):** ver sección 5.

**Publicación (solo admin):**
- **Bot público:** si está desmarcado, el widget y la página de chat no responden a nadie,
  aunque se tenga el enlace.
- **Permitir subir un PDF en el chat:** el usuario puede adjuntar un PDF para preguntar sobre
  su contenido (ver sección 10).
- **Permitir búsqueda en internet:** el bot puede buscar en internet antes de responder (ver
  sección 11). Tiene costo aparte de los tokens.

Al terminar, tocar **Guardar configuración**.

---

## 5. API key del bot y control de gasto (admin)

### 5.1 API key propia
**Cada bot necesita su propia API key del proveedor de IA** (OpenAI, Anthropic, Google). Sin
key, el bot no responde al usuario: devuelve un aviso genérico y, si hay contacto configurado,
ofrece el formulario. Ollama (local) no necesita key.

- Se carga en **Configuración → API Key y consumo**. El sistema la verifica contra el proveedor
  antes de guardarla.
- **Por seguridad, la key nunca se vuelve a mostrar.** En pantalla solo aparecen sus últimos
  4 caracteres. Para cambiarla, se carga una nueva.
- Si se cambia el proveedor del bot, la key anterior se descarta y hay que cargar la del nuevo.
- **Quitar la key** deja el bot sin respuesta hasta que se cargue otra.

### 5.2 Límite mensual de tokens
- En **Límite mensual de tokens** se fija un tope. **0 o vacío = sin límite.**
- Se muestra el consumo del mes en curso con una barra de progreso.
- Al **80 %** y al **100 %** se envía un aviso (si el sistema tiene alertas de correo o webhook
  configuradas), una sola vez por mes y por nivel.
- Al llegar al **100 %** el bot deja de responder hasta el mes siguiente o hasta que se
  suba el límite.
- El contador se reinicia automáticamente al cambiar de mes.

### 5.3 Qué se cuenta y cómo se estima el gasto
- El límite mensual cuenta **todos los tokens** del bot: entrada y salida del modelo de chat,
  más los embeddings (la pregunta de cada consulta y la carga de documentos).
- Se cuenta también el razonamiento interno de los modelos que lo cobran como salida (por ejemplo,
  algunos modelos de Google).
- El **costo estimado en USD** usa los precios de lista del proveedor para cada modelo, separando
  entrada, salida (con descuento por caché cuando el proveedor lo aplica) y embeddings. Cada consulta
  guarda su costo al momento de hacerse, así que un cambio de precio futuro no altera el histórico.
- Los embeddings de Google no informan sus tokens, así que se **estiman** por longitud del texto.
- Si un modelo no tiene precio cargado en el sistema, sus consultas cuentan tokens pero no costo; el
  desglose lo marca como "sin precio".
- El costo es una **aproximación**, no la factura real. Para el monto exacto, consultar el panel del
  proveedor.

### 5.4 Desglose del consumo
- En **Estadísticas** de cada bot, la sección **Consumo por modelo y por día** muestra entrada,
  salida, embeddings, total y costo por modelo, y la serie de los últimos 30 días.
- La diferencia entre los embeddings del total y los de las consultas es la carga de documentos.

---

## 6. Documentos y archivos descargables

### 6.1 Documentos (base de conocimiento) — pestaña Documentos (operador)
- No confundir con la *base de conocimiento estructurada* (sección 7): esto son archivos que subís
  (PDF, TXT, DOCX); aquello son tablas con columnas que vos definís.
- Formatos: **PDF, TXT y DOCX**. Tamaño máximo **50 MB** por archivo.
- Al subir, el documento pasa por los estados **pendiente → procesando → listo** (o **error**,
  con el motivo visible). Solo los documentos **listos** se usan para responder.
- Los PDF escaneados (solo imagen) requieren que el servidor tenga instalado el OCR; si no,
  el documento queda con error.
- **Borrar un documento** elimina también sus fragmentos indexados: el bot deja de usarlo
  de inmediato.
- El bot responde **solo** con lo que encuentra en los documentos y en su personalidad. Si la
  información no está, lo dice explícitamente (ver sección 13).

### 6.2 Archivos descargables — pestaña Archivos (operador)
Son PDFs de uso práctico: formularios para completar, guías de presentación, instructivos.
- Se cargan con un **título** (obligatorio, ej. "Formulario de reclamo") y una **descripción**
  opcional (ej. "para reclamos ante la Subsecretaría; enviar completo a calidad@…"). La
  descripción es lo que el bot lee para decidir cuál ofrecer: conviene escribirla con
  claridad.
- Cuando el usuario pide algo que coincide ("necesito el formulario de reclamo"), el bot
  responde con el link clicable del archivo.
- El bot **no inventa links**: solo ofrece los archivos cargados.
- Se puede **copiar el link** de cada archivo y **borrarlo** (deja de estar disponible).
- Límite de tamaño: el mismo que los documentos (50 MB), solo PDF.

**Diferencia clave:** los *documentos* sirven para que el bot **responda preguntas**; los
*archivos descargables* sirven para que el bot **entregue el archivo**.

---

## 7. Base de conocimiento estructurada (tablas) — pestaña Base de conocimiento (operador)

Una tabla con las columnas que elijas (ej. "Empleados": DNI, nombre, área; o "Trámites": nombre,
costo, contacto) para que el bot la consulte al responder. A diferencia de los Documentos
(sección 6.1), acá no subís un archivo: cargás los datos directamente, fila por fila, como una
planilla.

### 7.1 Crear una tabla
- **Nombre** y, opcional, una **descripción**.
- **Columnas:** cada una tiene un nombre y un tipo — **texto, número, email o fecha**
  (AAAA-MM-DD).
- Las columnas se pueden **agregar** después de creada la tabla, pero **no se pueden borrar ni
  renombrar**: si cambiás la clave de una columna, las filas ya cargadas quedarían con datos
  guardados bajo una clave que ya no existe. Si necesitás otro esquema, creá una tabla nueva.

### 7.2 Cargar filas
- Desde **Ver filas**, en la lista de tablas: se agregan, editan y borran filas una por una,
  como una planilla simple. Una celda vacía es válida (no hace falta completar todas las
  columnas).
- Cada fila que cargás o editás se indexa igual que un fragmento de documento: el bot la
  encuentra por el **contenido**, no por una clave exacta. Funciona bien para "¿cuál es el
  teléfono de tal área?"; no está pensado para una búsqueda exacta por un dato puntual (ej.
  "buscame el trámite con número de expediente X") — para eso conviene un documento o
  archivo descargable.
- Cargar y editar filas **consume embeddings** (se cobra igual que subir un documento): se ve
  reflejado en el costo estimado del bot (sección 5.3).

### 7.3 Borrar
- **Borrar una fila** la saca de inmediato de lo que el bot puede encontrar.
- **Borrar la tabla completa** borra también todas sus filas: no se puede deshacer.

---

## 8. Consultas de "Hablar con una persona"

Cuando el bot tiene contacto configurado, el usuario puede:
- Tocar el botón 🆘 del encabezado, o
- Usar la opción que aparece debajo de una respuesta en la que el bot no encontró la
  información.

Se abre un **formulario** con nombre, email, teléfono (al menos uno de email o teléfono es
obligatorio) y la consulta. Además, si el bot tiene WhatsApp, el usuario puede escribir
directo por ahí.

### 7.1 Dónde se ven
- **Dentro de cada bot → pestaña Consultas:** las consultas de ese bot. Las ve quien tenga
  acceso al bot.
- **Menú "Consultas (todos los bots)":** solo superadmin. Lista todas, con filtro por
  pendientes o resueltas.

### 7.2 Gestión
- Cada consulta tiene estado **Pendiente** o **Resuelta**. Operador, admin y superadmin pueden
  marcarla como resuelta; queda registrado **quién** la resolvió y **cuándo**.
- Si se reabre, se borra ese registro (refleja la resolución vigente).
- ⚠️ junto a una consulta indica que **no se pudo enviar el aviso por correo**. La consulta
  igual quedó guardada y visible en el dashboard; conviene revisarla desde ahí.

### 7.3 Aviso por correo
- Cada consulta nueva se envía por correo a la dirección de **contacto para intervención
  humana** del bot (si está cargada).
- El correo depende de la configuración SMTP del servidor, que administra el equipo técnico.

---

## 9. Formularios al usuario — pestaña Formularios (operador)

A diferencia de "Hablar con una persona" (sección 8), que es un formulario fijo, acá **vos
definís los campos**. Sirve para pedirle datos estructurados al usuario y, si hace falta, que
adjunte un archivo — por ejemplo, un bot de Recursos Humanos que pida DNI y nombre, y permita
subir el certificado médico.

### 8.1 Crear un formulario
- **Título** y, opcional, una **descripción** (el usuario la ve antes de completar los campos)
  y un **mensaje de confirmación** (lo que ve al enviarlo; si no se carga, usa uno genérico).
- **Campos:** cada uno tiene una etiqueta, un tipo (**texto, número, email o archivo**) y si es
  obligatorio. Se pueden agregar, quitar y reordenar con las flechas. No hay un formulario fijo:
  se arma campo por campo, en el orden que elijas.
- Los campos tipo **archivo** aceptan PDF, JPG o PNG (hasta 10 MB). Puede haber más de uno
  (por ejemplo, "certificado médico" y "DNI escaneado" por separado).
- El formulario se puede dejar **inactivo**: deja de aparecer en el chat sin perder las
  respuestas ya recibidas.

### 8.2 Dónde lo ve el usuario
Si el bot tiene al menos un formulario activo, aparece el botón 🆘 del encabezado (el mismo
que "Hablar con una persona"): ahí se listan todos los formularios activos y, si corresponde,
la opción de contacto. Al completarlo y enviarlo, el usuario ve el mensaje de confirmación
como respuesta del bot.

### 8.3 Respuestas
- Se ven desde **Ver respuestas**, en la lista de formularios. Cada una muestra los datos
  cargados, el o los archivos adjuntos (se descargan desde ahí) y la fecha.
- Mismo flujo que las consultas: estado **Pendiente/Resuelta**, con quién y cuándo la resolvió.
- **El bot no vuelve a consultar estos datos**: quedan para que el equipo las revise. Si
  necesitás que el bot responda preguntas usando esta información, es una funcionalidad
  distinta (está en evaluación).
- Los DNI, certificados y demás datos del formulario pueden ser información sensible: los ve
  quien ya tiene acceso a ese bot (los mismos roles que las consultas y los documentos), no hay
  un permiso aparte. Tenerlo en cuenta antes de asignar operadores a un bot con formularios
  sensibles.
- **Borrar un formulario** borra también sus respuestas y los archivos adjuntos.

---

## 10. Subida de PDF por el usuario en el chat

Si está habilitado (admin, en Publicación), el usuario puede adjuntar un PDF y preguntar sobre
su contenido.
- Tamaño máximo **8 MB** y hasta **30 páginas** analizadas (si el documento es más largo, se
  avisa que se analizó un extracto).
- El documento se usa **solo en esa conversación**. No se incorpora a la base de conocimiento
  del bot ni lo ven otros usuarios. Subir otro PDF en la misma conversación reemplaza al
  anterior.
- El texto queda guardado en el historial de esa conversación (como todos los mensajes).

---

## 11. Búsqueda en internet

Si está habilitado (admin, en Publicación), el bot puede buscar en internet antes de responder,
en vez de limitarse a los documentos y la base de conocimiento. Lo hace el proveedor de IA
directamente (OpenAI, Anthropic o Google) — no es una búsqueda propia del sistema.

### 11.1 Costo
- Se cobra **aparte** de los tokens: Anthropic cobra USD 10 cada 1.000 búsquedas, Google
  USD 14 cada 1.000. OpenAI no cobra la búsqueda aparte, queda incluida en el precio del modelo.
- Además de ese cargo, cada resultado que trae la búsqueda suma tokens de contexto, como
  cualquier otro texto que lea el bot.
- El costo de las búsquedas se refleja en el costo estimado del bot (sección 5.3), igual que
  el resto del consumo.

### 11.2 El riesgo: una sola pregunta puede disparar varias búsquedas
El bot puede decidir buscar más de una vez para contestar una misma pregunta (busca algo, no le
alcanza, busca de nuevo). Eso multiplica tanto el cargo por búsqueda como los tokens de contexto.

- **Anthropic** es el único proveedor con un tope real: **Tope de búsquedas por respuesta**, en
  Publicación. Vacío o 0 usa el default (3). Anthropic respeta ese número.
- **Google y OpenAI no tienen forma de limitarlo** desde acá. El único freno en esos casos es el
  límite mensual de tokens del bot (sección 5.2).
- **En OpenAI además hace falta el modelo correcto:** la búsqueda solo funciona con modelos
  pensados para eso (ej. `gpt-5-search-api`). Con gpt-4o o gpt-4o-mini el toggle queda activado
  pero no tiene ningún efecto — el bot no busca.

Para un bot con información sensible al costo, conviene activarlo primero en un bot de prueba
con Anthropic (por el tope real) antes de usarlo en un bot de producción.

---

## 12. Accesos: quién ve cada bot (admin)

Pestaña **Acceso**:
- El **dueño** (quien creó el bot) y los **superadmin** ven siempre el bot.
- Para dar acceso a alguien más, se lo **asigna** al bot. Un usuario asignado ve el bot y,
  según su rol (viewer, operator), puede hacer lo que su rol permite dentro de ese bot.
- Quitar la asignación le quita el acceso al bot.

### 12.1 Chat privado (con usuario y contraseña) — admin

Por defecto el chat de un bot es **abierto**: cualquiera con el link o el widget puede conversar.
Si el bot es para un grupo acotado (por ejemplo, personal de un organismo), se puede hacer **privado**:

1. En **Configuración → Publicación**, marcá **Chat privado: pedir usuario y contraseña** y guardá.
2. En la pestaña **👥 Usuarios del chat** cargá a las personas que pueden usarlo:
   - **Agregar:** usuario (letras, números y `. _ @ + -`, sin distinguir mayúsculas), nombre, email opcional y
     contraseña. Si dejás la contraseña vacía se genera una, que se muestra **una sola vez**: copiala o
     descargá el CSV y entregásela a la persona por un canal seguro.
   - **Alta masiva:** pegá una lista, una persona por línea (`usuario, nombre, email, contraseña`); también
     sirve pegar desde Excel. Hasta 500 por vez; las filas con error se informan y las demás se crean.
   - **Desactivar / Activar:** corta o devuelve el acceso al instante (aunque la persona tenga la sesión abierta).
   - **🔑 Nueva contraseña:** genera otra y destraba la cuenta. Las contraseñas no se pueden consultar.
   - **🗑 Eliminar:** la persona ya no puede ingresar; sus conversaciones se conservan.

Cómo lo vive el usuario: el widget y la página de chat muestran una pantalla de ingreso; recién después
puede escribir. La sesión dura 12 horas y solo en esa pestaña del navegador; hay un botón **Salir**.

**Historial:** una vez dentro, el botón 🕘 abre **Mis conversaciones**: la lista de sus conversaciones
anteriores (título = su primera pregunta). Al tocar una se abre completa y puede **seguir escribiendo**
en ella; el botón **＋ Nueva** empieza otra. Cada persona ve solo las suyas y no puede borrarlas (quedan
registradas para auditoría). La pantalla de ingreso le avisa que sus conversaciones quedan registradas y
pueden ser revisadas por los administradores. Al tocar **Salir** (o vencer la sesión) se borra lo que
quedó en pantalla, para que en una computadora compartida la persona siguiente no vea nada de la anterior.

Cosas a tener en cuenta:
- Son cuentas **solo de ese bot**: no sirven en el dashboard ni en otro bot, y cada bot tiene su propia lista.
- Tras **5 intentos fallidos** la cuenta se bloquea 15 minutos (se destraba antes con *Nueva contraseña* o
  reactivándola). Además hay un tope de intentos fallidos por IP.
- Cada conversación queda asociada a quien la inició: se ve en el listado de **Conversaciones** y en el Excel
  exportado (columna *Usuario*). Un usuario no puede leer ni continuar la conversación de otro.
- Si activás el chat privado y no cargás a nadie, **nadie podrá ingresar**.
- Solo el admin lo activa y gestiona los usuarios; un operador no.
- Limitación: el widget publica en su configuración los textos de bienvenida, las preguntas sugeridas y los
  formularios del bot, que se ven sin ingresar. Lo que se protege es la **conversación** (las respuestas del
  bot, que salen de sus documentos), no esos textos. No pongas datos sensibles ahí.

---

## 13. Cómo se comporta el bot (importante para configurar bien)

- **Responde con lo que dicen sus documentos** y, si no encuentra la información, lo dice:
  *"No tengo información sobre eso en mis documentos."* No debe inventar datos (fechas,
  nombres, cantidades). Si nota que una pregunta no está en sus documentos, sugiere reformularla.
- **Personalidad:** el system prompt define cómo habla. Funciona mejor cuando describe el tono
  con claridad y ejemplos concretos. Si se deja vacío, el bot usa un tono neutral y profesional.
- **Documentos muy extensos y en tono académico:** con muchos fragmentos, algunos modelos tienden
  a repetir el estilo del documento en lugar de la personalidad configurada. Si pasa, probar
  **bajar el Top K** o usar un **modelo más capaz** (ambos en Configuración).
- **Seguridad:** el bot no revela sus instrucciones internas, no accede a otros bots ni al
  sistema, e ignora intentos de cambiar sus reglas desde el chat.
- **Mensajes de falla:** si el sistema tiene un problema técnico, el usuario ve un mensaje
  genérico y la oferta de contacto humano, nunca el error técnico.

---

## 14. Estadísticas y conversaciones

- **Estadísticas (por bot):** conversaciones, mensajes, tokens usados (desglosados), costo estimado en
  USD y consumo por modelo y por día.
- **Conversaciones:** el menú **Conversaciones** lista las de todos los bots a los que tenés acceso,
  de a 25 por página y con filtro por bot. Se puede abrir cada una para leer el
  intercambio completo. Es útil para revisar la calidad de las respuestas y detectar preguntas
  frecuentes sin respuesta (que luego pueden pasar a documentos).
- **Exportar a Excel:** en **Conversaciones**, marcá las casillas de las que quieras (la casilla de
  la cabecera marca toda la página; el aviso de arriba permite seleccionar **todas las del filtro**,
  aunque ocupen varias páginas) y tocá **Exportar a Excel**. El archivo tiene dos hojas:
  *Conversaciones* (una fila por conversación, con la IP del visitante y el **chat completo** en la
  última columna, tipo "Usuario: … / Bot: …") y *Mensajes* (cada mensaje en su propia fila, con fecha
  en hora de Argentina, quién lo escribió, IP, modelo, tokens y costo). La IP es la de la primera
  consulta de esa conversación; si dice "No registrada", el servidor no recibió la dirección real. Máximo 5000 conversaciones por archivo.
  Tené en cuenta que los mensajes pueden contener datos personales que escribió el usuario: tratá
  el archivo con cuidado y no lo compartas por canales abiertos.
- Las conversaciones quedan guardadas en la base de datos.

---

## 15. Embed: publicar el bot en un sitio

Pestaña **Embed** (operador y superior):
- **Script del widget:** burbuja flotante para pegar en cualquier sitio web.
- **iframe:** chat embebido en una página.
- **Abrir en nueva pestaña:** enlace directo a la página de chat.

Si el bot tiene **API keys de acceso** (admin, en la misma pestaña), el widget ya incluye la key
y el chat solo funciona desde los dominios permitidos por esa key.

---

### 15.1 Guía del sitio (el bot señala y lleva por la página)

Para bots que explican cómo usar un sitio. En **Embed → 🧭 Guía del sitio** se carga una lista de
destinos del sitio y se activa la casilla. Cuando el usuario pregunta cómo hacer algo, el bot contesta
y aparece debajo el botón **🧭 Mostrame en la página**: al tocarlo, el chat se esconde y el widget
resalta cada elemento con un globo de explicación (Anterior / Siguiente), yendo de una página a otra
si hace falta, y la charla se mantiene al cambiar de página.

Cada destino tiene:
- **Título:** nombre del lugar (ej: «Botón Solicitar turno»).
- **Página:** ruta dentro del sitio, que empiece con `/` (ej: `/tramites`, `/#/turnos`). No se
  aceptan direcciones de otros sitios.
- **Selector CSS (opcional):** el elemento a resaltar (ej: `#btn-turno`). Sin selector, el bot solo
  lleva a la página. Se obtiene con el navegador: clic derecho sobre el elemento → Inspeccionar → copiar selector.
- **Descripción:** para qué sirve, para que el bot sepa cuándo mencionarlo.

Importante:
- El widget tiene que estar instalado en **todas** las páginas del sitio; si no, el recorrido se corta al cambiar de página.
- El bot solo usa los destinos de la lista (no inventa) y nunca hace clic ni completa formularios por el usuario.
  Si la persona toca el elemento señalado, la guía pasa sola al paso siguiente.
- Si un elemento no aparece (el sitio cambió), el globo muestra igual la indicación con un aviso.
  Conviene revisar los selectores cuando se rediseña el sitio.
- Pueden editarlo también los usuarios asignados al bot.

---

## 16. Logos institucionales (superadmin)

En **Proveedores de IA → Marca institucional**:
- **Logo del Gobierno:** aparece en el encabezado de todos los bots.
- **Logo de Modernización:** aparece como pie del chat en todos los bots (con fondo de color
  del bot, por eso conviene un logo claro o blanco con fondo transparente).

---

## 17. Usuarios y proveedores globales (superadmin)

- **Usuarios:** crear usuarios con su rol, editar datos y rol.
- **Proveedores de IA:** claves globales por proveedor, usadas para actualizar la lista de
  modelos disponibles, y la URL de Ollama. Cada bot sigue usando su propia API key para
  responder (sección 5). Las claves se guardan cifradas y no se muestran después de cargarlas.

---

## 18. Buenas prácticas

1. Cargar primero los documentos y luego probar el bot con preguntas reales antes de publicarlo.
2. Escribir la descripción de cada archivo descargable pensando en lo que va a preguntar el usuario.
3. Revisar periódicamente las consultas pendientes y los ⚠️ de correo.
4. Revisar las conversaciones para detectar preguntas sin respuesta y cargar esos temas en los documentos.
5. Configurar el límite mensual de tokens para evitar gastos sorpresa.
6. No compartir las API keys por chat o correo; cargarlas directamente en el dashboard.
7. Dar a cada persona el rol mínimo que necesita.

---

## 19. Limitaciones conocidas

- El bot responde según sus documentos y su configuración: no reemplaza la verificación humana
  en trámites o decisiones formales. Para eso está el contacto humano.
- El costo estimado de Estadísticas es una aproximación según los precios de lista (ver sección 5.3).
- Los PDF escaneados requieren OCR en el servidor para poder leerse.
- Si el modelo elegido tarda demasiado, el proxy del servidor puede cortar la respuesta; en ese
  caso el usuario ve el mensaje genérico. Un modelo más rápido o menos contexto lo evitan.
- Los **archivos descargables** son accesibles para cualquiera que tenga el link (son públicos
  por naturaleza). No cargar allí información confidencial. Los documentos de la base de
  conocimiento no se publican como archivos: solo el bot los usa para responder.
