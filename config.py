import os

import discord

# Configuración del Bot
BOT_TOKEN = os.getenv("DISCORD_TOKEN")
PREFIX = "!"
COLOR_EMBED = 0x8B0000  # Color rojo oscuro #0x8B0000

# Configuración de Bienvenida
WELCOME_CHANNEL_ID = None  # ID del canal donde se enviarán los mensajes de bienvenida
WELCOME_CHANNEL_NAME = "👋・bienvenidas"
RULES_CHANNEL_ID = None  # ID del canal donde están las reglas
RULES_CHANNEL_NAME = "📜・reglas"
CHAT_CHANNEL_ID = 1509359333140594768
CHAT_CHANNEL_NAME = "💬・chat"
GOODBYE_CHANNEL_ID = None
GOODBYE_CHANNEL_NAME = "👋・despedidas"
BOOST_CHANNEL_ID = None  # ID opcional del canal para notificaciones de boost
BOOST_CHANNEL_NAME = "📢・updates"
WELCOME_BANNER = None  # Sin banner externo

# Configuración de Invitaciones
INVITE_LOG_CHANNEL_ID = None  # ID del canal donde se enviarán los logs de invitaciones

# Configuración de Voz
VOICE_CHANNEL_ID = None  # ID del canal de voz donde el bot estará conectado siempre (usar /join_voice manualmente)

# IDs de Roles (opcional)
ADMIN_ROLE_ID = None  # Rol requerido para comandos de admin
SUPPORT_ROLE_ID = None
CO_ADMIN_ROLE_NAME = "Admin"
AUTO_ROLE_ID = None  # Rol que se asigna automáticamente al entrar
AUTO_ROLE_NAME = "MIEMBROS"  # Nombre del rol automático si no se configura el ID (ajustar según el nombre exacto del rol en tu servidor)
MOD_LOG_CHANNEL_ID = None
MOD_LOG_CHANNEL_NAME = "chat-admins"
VOUCHES_CHANNEL_ID = 1509359333538791459
VOUCHES_CHANNEL_NAME = "✅・nexus-vouches"

# Datos ATH Móvil por vendedor
ATH_NEXUS_PHONE = "787-519-7893"
ATH_NEXUS_NAME = "Eriel"
ATH_NOXY_PHONE = "787-943-9480"
ATH_NOXY_NAME = "Jane Rodriguez"

# Configuración de múltiples canales de vouches para diferentes vendedores
VOUCHES_CHANNELS = {
    "nexus": {"id": 1509359333538791459, "name": "✅・nexus-vouches"},
    "mayer": {"id": None, "name": "✅・mayer-vouches"},
    "noxy": {"id": None, "name": "✅・noxy-vouches"}
}
VOUCHES_SELLER_IDS = {
	"nexus": None,
	"mayer": None,
	"noxy": None
}
VOUCH_COUNTER_STARTS = {
	"nexus": 190,
	"mayer": 0,
	"noxy": 21
}

# Restricción de comandos por canal
COMMANDS_RESTRICTION_ENABLED = True
COMMANDS_CHANNEL_ID = None
COMMANDS_CHANNEL_NAME = "🔧・comandos"

# Nexus Drop
DROP_CHANNEL_ID = None
DROP_CHANNEL_NAME = "drops"
TICKET_OPEN_CHANNEL_ID = 1509367067269136414  # Canal donde se abren tickets para reclamar un Drop

# Encuestas
SURVEY_STAFF_CHANNEL_ID = None
SURVEY_STAFF_CHANNEL_NAME = "chat-admins"

# Reputación (Nexus Reputation)
REPUTATION_ENABLED = True
REPUTATION_CHANNEL_ID = None
REPUTATION_CHANNEL_NAME = "💎・reputacion"

# Rangos automáticos por cantidad de compras (solo color/nombre, sin permisos especiales)
PURCHASE_RANK_ROLES = {
	3: "🥉 Cliente Bronze",
	5: "🥈 Cliente Silver",
	10: "🥇 Cliente Gold",
	20: "💎 Top Comprador"
}

# Leaderboard de compradores (solo se publica cuando cambia el Top 10)
LEADERBOARD_ENABLED = True
LEADERBOARD_SIZE = 10

# Nexus AI Help - Auto-respuestas de preguntas frecuentes
FAQ_ENABLED = True
FAQ_COOLDOWN_SECONDS = 30
FAQ_TOPICS = [
	{
		"key": "drops",
		"keywords": [
			"drop", "drops", "como funciona eso de los drops", "como funcionan los drops",
			"dropeo", "el drop", "los drops", "funcionan los drops", "eso de los drops",
			"reclamar drop", "reclamar un drop", "cuando hay drop", "cuando es el drop",
			"como participar en el drop", "como entro al drop", "donde anuncian los drops",
			"hay drop", "hay drops", "drop disponible", "drops disponibles"
		],
		"message": """🎁 **¿Cómo funcionan los Drops?**

Los **Drops** son recompensas que se publican en el servidor de **Nexus Stock**.

🔔 Cuando haya un Drop disponible, se anunciará en **#drops**.

🎟️ Si quieres reclamarlo, abre un ticket seleccionando **🎁 Reclamar Drop**.

👤 El Staff verificará tu reclamo y te indicará los siguientes pasos.

⚠️ Cada Drop puede tener condiciones o requisitos diferentes, así que revisa siempre el anuncio del Drop antes de reclamarlo.

🔴 **Nexus Stock — Drops & Rewards**"""
	},
	{
		"key": "pago",
		"keywords": ["como pago", "cómo pago", "como se paga", "cómo se paga", "como pagar", "cómo pagar", "metodo de pago", "método de pago", "metodos de pago", "métodos de pago", "formas de pago", "donde pago", "dónde pago", "payments", "pagar"],
		"message": """💳 **¿CÓMO PAGO?**

Para realizar un pago, abre un **ticket de compra** y nuestro equipo te indicará los métodos de pago disponibles y los pasos a seguir. Los métodos de pago están en el canal #payments.

📌 **No envíes ningún pago por métodos o personas que no hayan sido confirmados por el staff de Nexus.**

Una vez realizado el pago, envía captura de que se realizó el pago dentro del ticket para que podamos verificarlo."""
	},
	{
		"key": "garantia",
		"keywords": ["garantia", "garantía", "garantias", "garantías", "hay garantia", "hay garantía", "tiene garantia", "tiene garantía", "la garantia", "la garantía"],
		"message": """🛡️ **¿HAY GARANTÍA?**

Nexus no ofrece garantía en las cuentas a menos que se indique específicamente en la descripción del producto.

Una vez realizada la compra, cualquier situación que ocurra con la cuenta queda bajo responsabilidad del comprador.

📌 **Importante:** Si una cuenta incluye garantía, el período y las condiciones estarán indicados claramente en la descripción antes de realizar la compra."""
	},
	{
		"key": "info_producto",
		"keywords": ["donde veo la info", "dónde veo la info", "informacion de la cuenta", "información de la cuenta", "info de la cuenta", "que trae la cuenta", "qué trae la cuenta", "contenido de la cuenta"],
		"message": """🧾 **INFORMACIÓN DEL PRODUCTO**

Toda la información disponible de una cuenta aparece en su descripción antes de la compra.

Esto puede incluir:

• 📦 Contenido de la cuenta
• 🛡️ Garantía, si aplica
• 💰 Precio
• 🔑 Información incluida

**Lee la descripción completa antes de comprar.**"""
	},
	{
		"key": "origen_cuentas",
		"keywords": ["de donde sacan las cuentas", "de dónde sacan las cuentas", "de donde sacan cuentas", "de donde las sacan", "como consiguen las cuentas", "cómo consiguen las cuentas", "donde consiguen las cuentas", "dónde consiguen las cuentas", "de donde sacan"],
		"message": """🔒 **¿DE DÓNDE SACAN LAS CUENTAS?**

Esa información es **privada** y no podemos revelar detalles sobre nuestros métodos de obtención.

🪄 Es como pedirle a un mago que revele sus trucos... parte del trabajo es mantener el secreto.

Gracias por entender y respetar nuestra privacidad. 🤝"""
	},
	{
		"key": "stock_disponible",
		"cooldown_seconds": 0,
		"keywords": [
			"cuentas disponibles", "cuenta disponible", "tienes cuentas", "tienen cuentas", "hay cuentas",
			"cuentas en stock", "cuenta en stock", "stock actual", "stock de cuentas",
			"cuando hay restock", "cuando vuelve el stock", "restock", "accounts available", "do you have accounts",
			"te quedan cuentas", "te queda alguna cuenta", "tienes cuentas disponibles", "hay cuentas disponibles",
			"queda stock", "tienes stock", "hay stock", "qué cuentas tienes", "que cuentas quedan",
			"qué tienes disponible", "tienes algo disponible", "hay algo en venta", "sigues teniendo cuentas",
			"aún tienes cuentas", "te quedan cuentas de play", "tienes cuentas de play", "hay cuentas ps4",
			"hay cuentas ps5", "tienes cuentas psn", "te queda alguna psn", "vendes cuentas de playstation",
			"tienes alguna cuenta de ps", "hay stock de play", "te quedan cuentas de fortnite", "tienes cuentas fn",
			"hay cuentas fn", "tienes alguna fort", "te queda alguna fortnite", "hay stock de fortnite",
			"vendes cuentas de fortnite", "tienes cuentas con skins", "hay cuentas con skins", "tienes cuentas de xbox",
			"te quedan cuentas xbox", "tienes cuentas de steam", "hay cuentas de steam", "tienes cuentas de epic",
			"te quedan cuentas de epic", "tienes cuentas de minecraft", "hay cuentas de minecraft",
			"tienes cuentas de roblox", "hay cuentas de roblox", "cuando llega restock", "cuándo reponen",
			"cuando vuelven a tener", "habrá restock", "va a llegar stock", "cuando suben cuentas",
			"cuando ponen más cuentas", "van a subir más", "cuándo habrá más cuentas", "cuanto cuestan las cuentas",
			"a cuanto las tienes", "qué precio tienen", "cuánto vale una cuenta", "tienes alguna barata",
			"quería ver q cuentas tienes", "quería ver qué cuentas tienes",
			"hay ofertas", "qué cuentas están en venta", "puedo comprar una cuenta", "cómo compro",
			"te quedan", "t qdan", "q te queda", "q t queda", "q te qda", "q tienes",
			"q tns", "q hay", "hay", "queda", "queda algo", "tienes", "tienes algo",
			"tienes alguna", "tienes algunas", "tienes st", "hay st", "queda st",
			"t queda algo", "t qda algo", "t quedan cuentas", "t qdan cuentas",
			"t qdan accs", "q cuentas tienes", "tienes acc", "t quedan acc", "q acc tienes", "q acc quedan",
			"q cuentas t quedan", "q tienes disp", "tienes disp",
			"hay disp", "alguna disponible", "alguna disp", "tienes og", "t quedan og",
			"t qdan og", "te quedan con correo og", "tienes con correo og", "hay con correo og",
			"q tienes con og", "t quedan con gmail", "tienes con gmail", "hay con gmail",
			"t quedan con correo", "tienes con correo", "q correo tienen",
			"t quedan con correo g", "tienes con correo g", "tienes con mail",
			"t quedan con mail", "hay cuentas con mail", "tienes nfa", "t qdan nfa",
			"te queda alguna nfa", "tienes fa", "t qdan fa", "te quedan fa", "alguna fa",
			"alguna nfa", "t qdan play", "tienes psn", "q psn tienes", "hay psn", "t qdan fort",
			"tienes fort", "tienes fn", "hay fn", "q fort tienes", "tienes xbox", "tienes steam",
			"tienes epic", "tienes minecraft", "tienes roblox", "hay cuentas de fort",
			"hay cuentas de mine", "cuando restock", "cuando rst", "pa cuando restock",
			"cuando subes", "cuando suben", "vas a subir", "subiras mas", "cuando llegan",
			"cuando tendras mas", "no hay nada", "no tienes nada", "se acabo el stock",
			"ya no quedan", "ya no tienes", "queda alguna", "queda algo disponible",
			"me interesa una cuenta", "quiero una cuenta", "busco cuenta", "busco acc",
			"tienes algo para vender", "q vendes", "q tienes en stock", "que hay pa mi",
			"tienes cuenta con", "tienes cuentas nfa", "tienes cuenta fa",
			"tienes cuenta headless", "tienes cuenta headless?",
			"cuenta full tryhard", "full tryhard sin nada exclusivo",
			"cuenta tryhard sin nada exclusivo", "sin nada exclusivo",
			"puedes conseguir alguna para stock", "conseguir alguna para stock",
			"puedes conseguir una para stock", "conseguir una para stock"
		],
		"message": """📢 **¿BUSCAS CUENTAS DISPONIBLES?**

Todas nuestras cuentas disponibles se encuentran en **NEXUS STOCK**.

🛒 Dirígete al canal **#nexus-stock** para consultar nuestro stock actual y descubrir las cuentas disponibles.

⏳ **¿No encuentras ninguna cuenta?** ¡No te preocupes! Ten paciencia, pronto tendremos nuevo restock. Mantente pendiente para no perderte las próximas novedades.

🔴 **NEXUS STOCK** — Siempre atentos al próximo restock."""
	}
]

# Moderacion
MODERATION_ENABLED = True
PROHIBITED_WORDS = [
	"cabron",
	"puto",
	"puta",
	"cb",
	"mamabicho",
	"mmb",
	"hijueputa",
	"hijo de puta",
	"hdpt",
	"cagate en tu madre",
	"pendejo",
	"pndj",
	"wlb",
	"welebichos",
	"me maman el bicho",
	"mierda",
	"basura",
	"pato",
	"patito",
	"patote",
	"pajuato",
	"patin",
	"mama bicho",
	"mamaguevo",
	"mama huevo",
	"cabrón",
	"kbron",
	"kbrón",
	"cabrna",
	"cbn",
	"puñeta",
	"puñet",
	"pendeja",
	"pendejos",
	"pendejas",
	"pndjo",
	"pndja",
	"pñta",
	"jodío",
	"jodio",
	"jodía",
	"jodia",
	"jodón",
	"jodon",
	"singao",
	"singa",
	"sng",
	"sngao",
	"singa'o",
	"bellaco",
	"bellaca",
	"bellak",
	"bellako",
	"mielda",
	"comemierda",
	"come mierda",
	"careverga",
	"cara de bicho",
	"cara e bicho",
	"caraepinga",
	"mamao",
	"mmg",
	"mmgv",
	"mamón",
	"mamon",
	"mamona",
	"lambebicho",
	"lambón",
	"lambon",
	"arrastrado",
	"ridículo",
	"ridicula",
	"payaso",
	"payasa",
	"charro",
	"charra",
	"animal",
	"bestia",
	"bruto",
	"bruta",
	"ignorante",
	"inútil",
	"inutil",
	"estúpido",
	"estupido",
	"estúpida",
	"estupida",
	"imbécil",
	"imbecil",
	"idiota",
	"asqueroso",
	"asquerosa",
	"patético",
	"patetico",
	"hija de puta",
	"hdp",
	"hpt",
	"malparido",
	"malparida",
	"maldito",
	"maldita",
	"desgraciado",
	"desgraciada",
	"condenado",
	"condenada",
	"escoria",
	"rata",
	"traidor",
	"traidora",
	"perra",
	"perro",
	"zorra",
	"put@",
	"put4",
	"mamavergas",
	"chupapinga",
	"chupavergas",
	"pinga",
	"verga",
	"vergón",
	"vergon",
	"coño",
	"cojones",
	"carajo",
	"crj",
	"crjta",
	"vete pal carajo",
	"vete pal crj",
	"vete a la mierda",
	"vete pal coño",
	"me cago en ti",
	"me cago en tu madre",
	"chinga tu madre",
	"chingado",
	"chingada",
	"chingas a tu madre",
	"fuck",
	"fck",
	"fuk",
	"fucker",
	"fucking",
	"motherfucker",
	"mf",
	"shit",
	"sh1t",
	"bullshit",
	"bitch",
	"btch",
	"b1tch",
	"asshole",
	"dumbass",
	"jackass",
	"dickhead",
	"dick",
	"dck",
	"pussy",
	"bastard",
	"slut",
	"whore",
	"skank",
	"scumbag",
	"dipshit",
	"shithead",
	"stfu",
	"gtfo",
	"fuck you",
	"fuck off",
	"go fuck yourself",
	"piece of shit",
	"p3nd3j0",
	"p3nd3ja",
	"kbrn",
	"k.b.r.o.n",
	"cbrn",
	"c.b.r.n",
	"c.b",
	"m.m.b",
	"m.m.g",
	"h.d.p",
	"h.p",
	"pñt",
	"f.u.c.k",
	"f4ck",
	"fvck",
	"fucc",
	"m4m4b1ch0",
	"m4m4g",
	"v3rg4",
	"p1ng4",
	"cñ",
	"weler",
	"trans",
	"transexual",
	"transexualidad",
	"transgenero",
	"transgénero",
	"transgender",
	"sexo",
	"secso",
	"secsito",
	"sex0",
	"s3xo",
	"sex",
	"sexual",
	"sexuales",
	"sexualidad",
	"sexualmente",
	"porno",
	"pornografia",
	"pornografía",
	"pornografico",
	"pornográfico",
	"xxx",
	"nude",
	"nudes",
	"desnudo",
	"desnuda",
	"desnudos",
	"desnudas",
	"pene",
	"penes",
	"penecito",
	"penesito",
	"p3ne",
	"penis",
	"pija",
	"pijas",
	"polla",
	"pollas",
	"pito",
	"pitos",
	"teta",
	"tetas",
	"totito",
	"tota",
	"troto",
	"boob",
	"boobs",
	"tits",
	"vagina",
	"vaginas",
	"vulva",
	"vulvas",
	"clitoris",
	"clítoris",
	"culo",
	"culos",
	"nalgas",
	"masturbar",
	"masturbacion",
	"masturbación",
	"masturbando",
	"follar",
	"follando",
	"sexo oral",
	"oral sex",
	"eyacular",
	"eyaculacion",
	"eyaculación",
	"semen",
	"prostitucion",
	"prostitución",
	"prostituci0n",
	"prostituta",
	"prostitutas",
	"prostituto",
	"prostitutos",
	"prostituir",
	"escort",
	"escorts",
	"trabajadora sexual",
	"trabajador sexual",
	"onlyfans",
	"droga",
	"drogas",
	"dr0ga",
	"dr0gas",
	"drogado",
	"drogada",
	"drogadicto",
	"drogadicta",
	"narcotico",
	"narcótico",
	"narcoticos",
	"narcóticos",
	"marihuana",
	"marijuana",
	"cannabis",
	"weed",
	"mota",
	"porro",
	"porros",
	"cocaina",
	"cocaína",
	"cocaine",
	"perico",
	"crack",
	"heroina",
	"heroína",
	"heroin",
	"fentanilo",
	"fentanyl",
	"metanfetamina",
	"meth",
	"tusi",
	"mdma",
	"extasis",
	"éxtasis",
	"lsd",
	"ketamina",
	"ketamine",
	"opio",
	"opioide",
	"opioides",
	"traficante de drogas",
	"venta de drogas"
]  # Agrega aqui las palabras que quieras bloquear
PROMOTION_INVITE_PATTERNS = ["discord.gg/", "discord.com/invite/", ".gg/"]
PROMOTION_DIRECT_PHRASES = ["entra a mi server", "entra a mi servidor", "join my server"]
PROMOTION_ACTION_TERMS = ["vendo", "vendemos", "venta", "ventas", "en venta", "a la venta", "promocion", "promoción", "promocionando", "publicidad", "anuncio", "anunciar", "oferta", "ofertas", "descuento", "rebaja", "barato", "baratos", "únete", "unete", "join", "invite", "invitacion", "invitación", "instagram", "tiktok", "youtube", "twitter", "telegram", "whatsapp", "snapchat", "sígueme", "sigueme", "follow me", "follow"]
PROMOTION_LINK_CONTEXT_TERMS = ["vendo", "vendemos", "venta", "ventas", "en venta", "a la venta", "compra aqui", "compra aquí", "oferta", "ofertas", "barato", "baratos", "promocion", "promoción", "promocionando", "publicidad", "anuncio", "anunciar", "descuento", "rebaja", "precio", "precios", "stock", "nuevo stock", "disponible", "sigueme", "sígueme", "follow", "follow me"]
PROMOTION_DISCORD_CONTEXT_TERMS = ["vendo", "vendemos", "venta", "ventas", "en venta", "a la venta", "promocion", "promoción", "promocionando", "publicidad", "anuncio", "anunciar", "oferta", "ofertas", "descuento", "rebaja", "barato", "baratos", "únete", "unete", "unanse", "join", "entra a mi server", "entra a mi servidor", "join my server", "invite", "invitacion", "invitación", "instagram", "tiktok", "youtube", "twitter", "telegram", "whatsapp", "snapchat", "sígueme", "sigueme", "follow me", "follow"]
PROMOTION_DM_CONTEXT_TERMS = ["comprar", "compren", "compra"]
BAD_WORD_TIMEOUT_MINUTES = 10
PROMOTION_FIRST_TIMEOUT_MINUTES = 5
PROMOTION_SECOND_TIMEOUT_MINUTES = 10
PROMOTION_WARNINGS_BEFORE_BAN = 4
OWNER_MENTION_WINDOW_HOURS = 48
OWNER_MENTION_TIMEOUTS_MINUTES = {3: 5, 4: 10, 5: 30}
OWNER_MENTION_TIMEOUT_6_PLUS_MINUTES = 60

# Conteo inicial de compradores; se resuelven a IDs reales del servidor al iniciar/consultar el top.
INITIAL_PURCHASE_COUNTS = {
	"fabian055502": 2,
	"psfivee": 1,
	"sudllix": 1,
	"joedieldelgado": 1,
	"clownnbot": 1,
	"ianx26pro104": 1,
	"keniii12334": 1
}

# Tickets: aviso a las 15 horas y cierre a las 20 horas sin actividad
TICKET_INACTIVITY_ENABLED = True
TICKET_WARNING_HOURS = 15
TICKET_CLOSE_HOURS = 20

# Mensaje del Panel de Tickets
TICKET_PANEL_MESSAGE = """
BIENVENIDO AL SISTEMA OFICIAL DE SOPORTE DE NEXUS STOCK. ABAJO ELIGE LA OPCIÓN POR LA QUE QUIERAS ABRIR TICKET 👇
"""
TICKET_PANEL_FOOTER = "NexusStore © Selecciona una de las razones por las cuales abrir ticket abajo."

# Imagen y Banner del Panel de Tickets
TICKET_PANEL_IMAGE = None  # Sin imagen externa
TICKET_PANEL_BANNER = None  # Sin banner externo

RULES_MESSAGE = """# 🔴 REGLAS OFICIALES — NEXUS STOCK 🔴

> Aquí venimos a comprar tranquilos, no a formar revolú. Romper las reglas puede terminar en **mute, aislamiento o baneo sin aviso**.

### 1️⃣ Respeto obligatorio 🤝

Nada de insultos serios, amenazas, acoso, discrimen ni buscar peleas. El vacilón está permitido, pero si te piden que pares, **paras**.

### 2️⃣ Cero publicidad ❌

No promociones servidores, tiendas, productos, servicios, redes ni enlaces sin autorización. Tampoco vengas a pescar clientes.

### 3️⃣ No tires DM 📩

Está prohibido escribirles a miembros para vender, promocionar, molestar o intentar estafar. Si recibes un DM sospechoso, toma captura y abre un ticket.

### 4️⃣ No vendas por tu cuenta 💰

Solo **Nexus Stock** y vendedores autorizados pueden vender. No publiques ventas, intercambios ni intentes cerrar negocios escondidos por DM.

### 5️⃣ Usa cada canal correctamente 📂

Habla y comenta en <#1509359333140594768>.
<#1509359333538791459> es **solo para vouches reales**, no para conversar.
Para ayuda, abre ticket en <#1509367067269136414>.

### 6️⃣ Nada de spam 🚫

No hagas spam de mensajes, emojis, menciones, comandos o imágenes. No abuses de los bots ni etiquetes al staff innecesariamente.

### 7️⃣ Cero estafas 🚨

Comprobantes falsos, suplantación, vouches inventados o cualquier intento de estafa resultan en **baneo permanente**.

### 8️⃣ Soporte por tickets 🎫

No molestes a owners o administradores por privado. Abre un ticket y espera tu turno, mi pana.

### 9️⃣ Español en los chats 🇵🇷

Habla español, excepto en canales destinados a otro idioma.

### 🔟 Usa el sentido común 🧠

Que algo no aparezca escrito aquí no significa que esté permitido. No te hagas el loco.

> Las reglas pueden cambiar. Permanecer en el servidor significa que las aceptas.

🔴 **Respeta, no promociones, no tires DM y no vendas por tu cuenta.**

@everyone"""

# Métodos de Pago
PAY_METHODS_TITLE = "**NEXUSFN v1.0.0**"
PAY_METHODS_MESSAGE = """
El checker oficial desarrollado por **Nexus Stock**.

⚡ **Rápido**.
🔒 **Seguro**.
🖥️ **Protección HWID**.
📈 **Dashboard en tiempo real**.

━━━━━━━━━━━━━━━━━━━━━━

✅ Características
• **Sistema de licencias**
• **Protección HWID**
• **Dashboard en tiempo real**
• **Multi-thread**
• **Resultados organizados**
• **Actualizaciones**
• **Soporte**

━━━━━━━━━━━━━━━━━━━━━━

🎫 Para comprar, abre un ⁠├・🎫・tickets .

💰 PRECIOS
🗓️ 3 Días ............. $3

🗓️ 7 Días ............. $5

🗓️ 30 Días .......... $15

♾️ Lifetime ........ $35

━━━━━━━━━━━━━━━━━━━━━━

💳 Métodos de pago

{paypal} • PayPal
{bitcoin} • Crypto
{bank} • Ath movil

📌 INFORMACIÓN
🔒 Cada licencia queda ligada al HWID.

🖥️ Una licencia funciona en un solo PC.

📥 Las actualizaciones serán anunciadas en este canal.

🎫 Si necesitas ayuda abre un ⁠├・🎫・tickets .

@everyone
"""


# Configuración de Versículo Diario
VERSE_CHANNEL_ID = None  # ID del canal donde se enviarán los versículos diarios
VERSE_TIME = "08:00"  # Hora de envío del versículo (formato HH:MM)
VERSE_ENABLED = True  # Activar/desactivar envío automático
VERSE_TIMEZONE = "America/Bogota"  # Zona horaria para el envío

# Configuración Anti-Link
ANTI_LINK_ENABLED = False  # Activar/desactivar sistema anti-link
ALLOWED_LINK_ROLE_ID = None  # ID del rol que puede enviar enlaces

# Configuración Anti-Nuke (Blindaje Interno)
ANTI_NUKE_ENABLED = False  # Activar/desactivar sistema anti-nuke
NUKE_LIMIT_CHANNELS = 3  # Límite de canales que se pueden borrar en 60 segundos
NUKE_LIMIT_ROLES = 2  # Límite de roles que se pueden borrar en 60 segundos
NUKE_LIMIT_KICKS = 3  # Límite de usuarios que se pueden expulsar en 60 segundos
NUKE_LIMIT_BANS = 2  # Límite de usuarios que se pueden banear en 60 segundos
SAFE_ADMIN_ROLES = [None]  # Roles que no serán afectados por el anti-nuke

# Configuración Anti-Raid (Blindaje Perimetral)
ANTI_RAID_ENABLED = False  # Activar/desactivar sistema anti-raid
MIN_ACCOUNT_AGE_DAYS = 7  # Edad mínima de cuenta para entrar (días)
RAID_THRESHOLD_USERS = 5  # Número de usuarios que entran en tiempo corto para considerar raid
RAID_TIME_WINDOW = 30  # Ventana de tiempo para detectar raid (segundos)
CAPTCHA_ENABLED = False  # Activar/desactivar verificación por captcha

# Configuración Anti-Phishing y Seguridad
ANTI_PHISHING_ENABLED = False  # Activar/desactivar anti-phishing
ANTI_IP_LOGGER_ENABLED = False  # Activar/desactivar anti-ip logger
ANTI_INVITE_SPAM_ENABLED = False  # Activar/desactivar anti-spam de invitaciones
# NexusFN: anuncio del checker (/nexusfn). Las capturas se adjuntan desde estos archivos del proyecto.
NEXUSFN_IMAGES = ["nexusfn_menu.png", "nexusfn_dashboard.png"]
NEXUSFN_MESSAGE = """# 🔴 NEXUSFN CHECKER — v2.0.0
### Desarrollado por Nexus Stock 🇵🇷

Llegó la nueva versión de **NexusFN**: más rápida, organizada y fácil de usar. Compras tu licencia, sigues el tutorial incluido y quedas ready.

```
╔════════════════════════════╗
          💵 PLANES
╚════════════════════════════╝
```

📅 3 días — **$3**
📅 7 días — **$5**
📅 30 días — **$15**
♾️ Lifetime — **$40**

```
╔════════════════════════════╗
         🚀 QUÉ TRAE
╚════════════════════════════╝
```

🔐 Licencias protegidas mediante HWID
🖥️ Dashboard actualizado en tiempo real
⚙️ Procesamiento multi-thread
📂 Resultados separados y organizados
🧹 Eliminación automática de duplicados
🔄 Actualizaciones para nuevas versiones
🛠️ Soporte directo si algo se te complica
🎥 Tutorial completo incluido para que no te pierdas

```
╔════════════════════════════╗
   📚 RECURSOS & TUTORIALES
╚════════════════════════════╝
```

📢 Viene con canales de telegram y links de paginas en donde puedes comseguir combolistas para el uso de el checker.
📖 Tutorial completo de instalación y configuración.
🎥 Guías paso a paso para utilizar NexusFN correctamente.
🧩 Tutoriales de configuración para las diferentes opciones compatibles.
🔐 Guías de configuración de seguridad y autenticación.

🎮 BYPASSER CON SU TUTORIAL INCLUIDO PARA EVITAR EL 2FA DE LAS SIGUIENTES PLATAFORMAS:

• Nintendo
• Xbox
• Facebook
• Google

NOTA: PUEDES ALMACENAR LAS CUENTAS BYPASEADAS Y ENTRAR A LOS AJUSTES DE EPIC, COPIAR EXCHANGE CODE PARA ENTRAR A EPIC DESDE UN LINK Y ENTRAR A EL JUEGO DESDE EL PROGRAMA CON LA CUENTA SELECCIONADA

📚 Todo viene acompañado de tutoriales para que puedas configurar y utilizar cada apartado correctamente.

```
╔════════════════════════════╗
      💻 ¿QUÉ NECESITAS?
╚════════════════════════════╝
```

🪟 Windows 10 / Windows 11
🌐 Conexión a Internet estable
💻 PC compatible con el programa
🔑 Una licencia activa de NexusFN
📧 Funciona solo con combos HOTMAIL / OUTLOOK / LIVE
📖 Seguir el tutorial incluido

No necesitas configuraciones complicadas. Una vez tengas tu licencia, sigue el tutorial y realiza la activación en tu PC.

```
╔════════════════════════════╗
      ⚙️ ¿CÓMO FUNCIONA?
╚════════════════════════════╝
```

1️⃣ Compras el plan que quieras.
2️⃣ Recibes tu licencia.
3️⃣ Descargas NexusFN.
4️⃣ Sigues el tutorial incluido.
5️⃣ Activas tu licencia en tu PC.
6️⃣ El sistema verifica la licencia y el HWID.
7️⃣ Una vez validado, puedes utilizar el programa.
8️⃣ El dashboard muestra el progreso y los resultados del proceso en tiempo real.

🔐 Tu licencia queda vinculada al primer PC donde se activa.

```
╔════════════════════════════╗
        📌 IMPORTANTE
╚════════════════════════════╝
```

• Cada licencia queda vinculada a un solo PC.
• Sigue el tutorial antes de utilizar el programa.
• No compartas tu licencia con otras personas.
• Las licencias tienen la duración del plan comprado.
• Si cambias de PC, puedes solicitar un HWID Reset mediante soporte.
• Si tienes algún problema, tranquilo: tira un ticket y verificamos qué pasó.

```
╔════════════════════════════╗
           💳 PAGOS
╚════════════════════════════╝
```

• ATH Móvil
• PayPal — Amigos y Familiares
• Litecoin (LTC)
• Bitcoin (BTC)

```
╔════════════════════════════╗
       🛒 ¿LO QUIERES?
╚════════════════════════════╝
```

No des más vueltas, tira un ticket aquí:

(👉 <#1509367067269136414> 👈)

Dinos cuál plan quieres y te atendemos tan pronto estemos disponibles.

📢 Las actualizaciones y avisos de **NexusFN v2.0.0** se publicarán en este canal."""
