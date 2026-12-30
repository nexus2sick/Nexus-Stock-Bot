from discord import member
import discord
from discord.ext import commands
from discord import app_commands
import config
import asyncio
import logging
import os
import re

import contextlib
import time
import typing
from typing import Optional
import aiohttp
from aiohttp import web
import json
import sqlite3
import asyncpg
import uuid
import io
from datetime import datetime, timedelta
import pytz
import random
from PIL import Image, ImageDraw, ImageFont, ImageOps

def has_admin_role():
    """Permite estos comandos al dueño o al rol coadministrador."""
    async def predicate(interaction: discord.Interaction):
        if interaction.guild is None:
            return False
        if interaction.user.id == interaction.guild.owner_id:
            return True
        role = get_co_admin_role(interaction.guild)
        return role is not None and role in interaction.user.roles
    return app_commands.check(predicate)

def has_account_publish_permission():
    async def predicate(interaction: discord.Interaction):
        if interaction.guild is None:
            return False
        if (
            interaction.user.id == interaction.guild.owner_id
            or interaction.user.guild_permissions.administrator
        ):
            return True
        role = get_co_admin_role(interaction.guild)
        return role is not None and role in interaction.user.roles
    return app_commands.check(predicate)

def has_admin_role_prefix():
    """Permite comandos de prefijo al dueño o al rol coadministrador."""
    async def predicate(ctx):
        if ctx.guild is None:
            return False
        if ctx.author.id == ctx.guild.owner_id:
            return True
        role = get_co_admin_role(ctx.guild)
        return role is not None and role in ctx.author.roles
    return commands.check(predicate)

def get_co_admin_role(guild):
    role_name = re.sub(r"[^a-z0-9]", "", config.CO_ADMIN_ROLE_NAME.casefold())
    return next(
        (
            role for role in guild.roles
            if re.sub(r"[^a-z0-9]", "", role.name.casefold()) == role_name
        ),
        None,
    )

def has_co_admin_access():
    async def predicate(interaction: discord.Interaction):
        if interaction.guild is None:
            return False
        if interaction.user.id == interaction.guild.owner_id:
            return True
        role = get_co_admin_role(interaction.guild)
        return role is not None and role in interaction.user.roles
    return app_commands.check(predicate)

def has_voucher_permission():
    """Permite comandos de vouch a administradores, fundadores y owners."""
    async def predicate(interaction: discord.Interaction):
        if interaction.guild is None:
            return False
        
        # Owner siempre tiene permiso
        if interaction.user.id == interaction.guild.owner_id:
            return True
        
        co_admin_role = get_co_admin_role(interaction.guild)
        if co_admin_role is not None and co_admin_role in interaction.user.roles:
            return True

        # Buscar roles permitidos
        allowed_role_names = {"vendedor", "vendedores", "administrador", "administradores", "admin", "admins", "fundador", "fundadores", "founder", "creador", "creator"}
        user_role_names = {
            re.sub(r"[^a-z0-9]", "", role.name.lower())
            for role in interaction.user.roles
            if role != co_admin_role
        }
        
        # Verificar si tiene algún rol permitido
        has_permission = any(
            allowed_name in role_name
            for role_name in user_role_names
            for allowed_name in allowed_role_names
        )
        
        return has_permission
    return app_commands.check(predicate)

# Configurar logging limpio y silencioso para errores de voz
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Suprimir completamente todos los errores de voz
logging.getLogger('discord.voice_state').setLevel(logging.CRITICAL + 1)  # Más alto que CRITICAL
logging.getLogger('discord.gateway').setLevel(logging.INFO)
logging.getLogger('discord.voice_client').setLevel(logging.CRITICAL + 1)
logging.getLogger('discord.player').setLevel(logging.CRITICAL + 1)
logging.getLogger('discord.opus').setLevel(logging.CRITICAL + 1)

# También suprimir warnings de discord que puedan estar relacionados con voz
logging.getLogger('discord').setLevel(logging.WARNING)

class ChannelRestrictionError(app_commands.CheckFailure):
    """Se lanza cuando un comando se usa fuera de tickets o del canal de comandos."""
    pass

class NexusCommandTree(app_commands.CommandTree):
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.command is not None and interaction.command.name == "drop":
            if interaction.guild is None or not is_drop_channel(interaction.guild, interaction.channel_id):
                drop_channel = (
                    get_drop_channel(interaction.guild)
                    if interaction.guild is not None
                    else None
                )
                channel_name = drop_channel.mention if drop_channel else f"#{config.DROP_CHANNEL_NAME}"
                raise ChannelRestrictionError(f"El comando `/drop` solo puede usarse en {channel_name}.")
            return True
        if (
            interaction.command is not None
            and interaction.command.name == "encuesta"
            and interaction.guild is not None
            and can_manage_drop(interaction.user)
        ):
            return True

        if not config.COMMANDS_RESTRICTION_ENABLED or interaction.guild is None:
            return True

        # El dueño del servidor puede usar comandos en cualquier canal
        if interaction.user.id == interaction.guild.owner_id:
            return True

        co_admin_role = get_co_admin_role(interaction.guild)
        if co_admin_role is not None and co_admin_role in interaction.user.roles:
            return True

        channel = interaction.channel
        if channel and getattr(channel, "category", None) and channel.category.name.upper() == "TICKETS":
            return True

        commands_channel = get_configured_channel(interaction.guild, config.COMMANDS_CHANNEL_ID, config.COMMANDS_CHANNEL_NAME)
        if commands_channel and channel and channel.id == commands_channel.id:
            return True

        raise ChannelRestrictionError(
            f"Los comandos solo pueden usarse en tickets o en {commands_channel.mention if commands_channel else '#' + config.COMMANDS_CHANNEL_NAME}."
        )

class NexusStoreBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        intents.guilds = True
        intents.members = True
        intents.voice_states = True  # Añadir intent para estados de voz
        
        super().__init__(
            command_prefix=config.PREFIX,
            intents=intents,
            help_command=None,
            tree_cls=NexusCommandTree
        )
        
        # Variables para manejo de voz
        self.voice_reconnect_attempts = {}
        self.last_voice_error = {}
        
        # Variables para evitar duplicados
        self.welcome_sent = set()  # Para evitar mensajes de bienvenida duplicados
        self.invite_sent = set()   # Para evitar mensajes de invitación duplicados
        
        # Variables para anti-spam y anti-flood
        self.user_messages = {}  # Para tracking de mensajes por usuario
        self.flood_warnings = set()  # Para evitar advertencias duplicadas
        
        # Variables para sistema de blindaje RB3 Guard
        self.nuke_tracking = {}  # Para tracking de acciones anti-nuke
        self.raid_tracking = []  # Para tracking de joins anti-raid
        self.phishing_links = set()  # Base de datos de enlaces de phishing
        self.ip_logger_links = set()  # Base de datos de IP loggers
        self.invite_spam_tracking = {}  # Tracking de spam de invitaciones
        self.moderation_warnings = {}
        self.recent_bans = {}
        self.faq_cooldown = {}
        self.ticket_warning_sent = set()
        self._web_runner = None
        
                
        # Inicializar bases de datos de seguridad
        self._init_security_databases()
    
    def _init_security_databases(self):
        """Inicializa las bases de datos de seguridad para el blindaje"""
        # Enlaces de phishing conocidos
        phishing_domains = [
            'discord-gift.com', 'freediscordnitro.com', 'nitro-gift.net',
            'discord-nitro.com', 'getdiscordnitro.com', 'discordnitrofree.com',
            'steam-gifts.net', 'freesteamkeys.com', 'steamgift.net',
            'bit-ly.com', 'discordl.com', 'discord-app.com', 'discordgift.net'
        ]
        
        # Servicios de IP logging conocidos
        ip_logger_domains = [
            'iplogger.org', 'iplogger.com', 'grabify.link',
            'gyazo.nl', 'iplogger.co', '2no.co', 'iplogger.info',
            'whatstheirip.com', 'ipgrabber.org', 'ipfish.com',
            'yooo.ink', 'iplogger.ru', 'iplogger.biz'
        ]
        
        # Dominios de spam de invitaciones
        invite_spam_domains = [
            'discord.gg', 'discord.com/invite', 'discord.io',
            'invite.gg', 'discord.me', 'dsc.gg', 'dis.gd'
        ]
        
        # Cargar las bases de datos
        self.phishing_links.update(phishing_domains)
        self.ip_logger_links.update(ip_logger_domains)
        self.invite_spam_domains = set(invite_spam_domains)
        
        logger.info(f"Base de datos de seguridad inicializada:")
        logger.info(f"- {len(self.phishing_links)} dominios de phishing")
        logger.info(f"- {len(self.ip_logger_links)} dominios de IP logger")
        logger.info(f"- {len(self.invite_spam_domains)} dominios de spam de invitaciones")

    async def start_health_server(self):
        app = web.Application()

        async def health_check(request):
            if not self.is_ready():
                return web.Response(status=503, text="Discord bot is not connected")
            return web.Response(text="Nexus Store Bot OK")

        app.router.add_get("/", health_check)
        self._web_runner = web.AppRunner(app)
        await self._web_runner.setup()
        site = web.TCPSite(
            self._web_runner,
            "0.0.0.0",
            int(os.getenv("PORT", "10000")),
        )
        await site.start()
        logger.info("Servidor de salud HTTP iniciado")

    async def login(self, token: str) -> None:
        retry_delay = 60
        while True:
            try:
                await super().login(token)
                return
            except discord.HTTPException as error:
                if error.status != 429:
                    raise

                await self.http.close()
                logger.warning(
                    "Discord limitó temporalmente el inicio de sesión (HTTP 429); "
                    "se volverá a intentar en %s segundos.",
                    retry_delay,
                )
                await asyncio.sleep(retry_delay)
                self.http.connector = aiohttp.TCPConnector(limit=0)
                retry_delay = min(retry_delay * 2, 1800)

    async def setup_hook(self):
        await initialize_reputation_store()
        await initialize_drop_store()
        await initialize_owner_mention_store()
        await initialize_survey_store()
    
    async def on_ready(self):
        logger.info(f'Bot conectado como {self.user}')
        logger.info(f'ID del Bot: {self.user.id}')
        logger.info('------')
        await self.tree.sync()
        logger.info("Comandos slash sincronizados")
    
    async def on_voice_state_update(self, member, before, after):
        """Manejar cambios de estado de voz de forma silenciosa"""
        if member == self.user:
            if before.channel and not after.channel:
                # Reconexión silenciosa
                await asyncio.sleep(10)
                try:
                    await connect_to_voice_channel()
                except:
                    pass
            elif after.channel and not before.channel:
                # Conexión silenciosa - no logging
                pass
    
    async def on_disconnect(self):
        """Manejar desconexión del bot de forma silenciosa"""
        pass
    
    async def on_resumed(self):
        """Manejar reconexión del bot de forma silenciosa"""
        # Reconectar a voz silenciosamente si estaba conectado
        try:
            await connect_to_voice_channel()
        except:
            pass

bot = NexusStoreBot()

GIVEAWAYS_FILE = "giveaways.json"
DROP_FILE = os.getenv("DROPS_FILE", "drops.json")
DROP_COLOR = 0x0C3B2E
drop_store_lock = asyncio.Lock()
drop_publish_lock = asyncio.Lock()
SURVEYS_DB_PATH = os.getenv("SURVEYS_DB_PATH", "surveys.sqlite3")
SURVEY_RED = 0xDC2626
SURVEY_SILVER = 0xC0C0C0
survey_publish_lock = asyncio.Lock()
OWNER_MENTION_DB_PATH = os.getenv("OWNER_MENTION_DB_PATH", "owner_mentions.sqlite3")


async def initialize_owner_mention_store():
    def initialize():
        directory = os.path.dirname(os.path.abspath(OWNER_MENTION_DB_PATH))
        os.makedirs(directory, exist_ok=True)
        connection = sqlite3.connect(OWNER_MENTION_DB_PATH, timeout=15)
        try:
            connection.execute("PRAGMA busy_timeout = 15000")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS owner_mention_events (
                    id INTEGER PRIMARY KEY,
                    guild_id INTEGER NOT NULL,
                    target_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    mentioned_at REAL NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_owner_mention_events_lookup
                ON owner_mention_events (guild_id, target_id, user_id, mentioned_at)
                """
            )
            cutoff = time.time() - config.OWNER_MENTION_WINDOW_HOURS * 3600
            connection.execute(
                "DELETE FROM owner_mention_events WHERE mentioned_at <= ?",
                (cutoff,),
            )
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    await asyncio.to_thread(initialize)
    logger.info(f"Historial de menciones al Owner inicializado en {OWNER_MENTION_DB_PATH}")


def _record_owner_mention_sync(guild_id, target_id, user_id, mentioned_at):
    directory = os.path.dirname(os.path.abspath(OWNER_MENTION_DB_PATH))
    os.makedirs(directory, exist_ok=True)
    connection = sqlite3.connect(OWNER_MENTION_DB_PATH, timeout=15)
    cutoff = mentioned_at - config.OWNER_MENTION_WINDOW_HOURS * 3600
    try:
        connection.execute("PRAGMA busy_timeout = 15000")
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "DELETE FROM owner_mention_events WHERE mentioned_at <= ?",
            (cutoff,),
        )
        connection.execute(
            """
            INSERT INTO owner_mention_events (guild_id, target_id, user_id, mentioned_at)
            VALUES (?, ?, ?, ?)
            """,
            (guild_id, target_id, user_id, mentioned_at),
        )
        count = connection.execute(
            """
            SELECT COUNT(*) FROM owner_mention_events
            WHERE guild_id = ? AND target_id = ? AND user_id = ? AND mentioned_at > ?
            """,
            (guild_id, target_id, user_id, cutoff),
        ).fetchone()[0]
        connection.commit()
        return count
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


async def record_owner_mention(guild_id, target_id, user_id, mentioned_at=None):
    timestamp = time.time() if mentioned_at is None else mentioned_at
    return await asyncio.to_thread(
        _record_owner_mention_sync,
        guild_id,
        target_id,
        user_id,
        timestamp,
    )


def owner_mention_timeout_minutes(mention_count):
    return config.OWNER_MENTION_TIMEOUTS_MINUTES.get(
        mention_count,
        config.OWNER_MENTION_TIMEOUT_6_PLUS_MINUTES,
    )


@contextlib.contextmanager
def survey_db_connection():
    directory = os.path.dirname(os.path.abspath(SURVEYS_DB_PATH))
    os.makedirs(directory, exist_ok=True)
    connection = sqlite3.connect(SURVEYS_DB_PATH, timeout=15)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 15000")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _survey_from_row(connection, row):
    if row is None:
        return None
    survey = {
        "survey_id": row["survey_id"],
        "message_id": row["message_id"],
        "control_message_id": row["control_message_id"],
        "control_channel_id": row["control_channel_id"],
        "guild_id": row["guild_id"],
        "channel_id": row["channel_id"],
        "creator_id": row["creator_id"],
        "question": row["question"],
        "options": json.loads(row["options_json"]),
        "end_time": row["end_time"],
        "image_url": row["image_url"],
        "ended": bool(row["ended"]),
        "result_announced": bool(row["result_announced"]),
    }
    counts = [0] * len(survey["options"])
    for vote_row in connection.execute(
        "SELECT option_index, COUNT(*) AS vote_count FROM survey_votes "
        "WHERE survey_id = ? GROUP BY option_index",
        (survey["survey_id"],),
    ):
        if 0 <= vote_row["option_index"] < len(counts):
            counts[vote_row["option_index"]] = vote_row["vote_count"]
    survey["counts"] = counts
    survey["total_votes"] = sum(counts)
    return survey


def _get_survey_sync(survey_id):
    with survey_db_connection() as connection:
        row = connection.execute(
            "SELECT * FROM surveys WHERE survey_id = ?",
            (survey_id,),
        ).fetchone()
        return _survey_from_row(connection, row)


async def initialize_survey_store():
    def initialize():
        with survey_db_connection() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS surveys (
                    survey_id TEXT PRIMARY KEY,
                    message_id INTEGER UNIQUE,
                    control_message_id INTEGER UNIQUE,
                    control_channel_id INTEGER,
                    guild_id INTEGER NOT NULL,
                    channel_id INTEGER NOT NULL,
                    creator_id INTEGER NOT NULL,
                    question TEXT NOT NULL,
                    options_json TEXT NOT NULL,
                    end_time REAL NOT NULL,
                    image_url TEXT,
                    ended INTEGER NOT NULL DEFAULT 0,
                    result_announced INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            survey_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(surveys)")
            }
            if "control_channel_id" not in survey_columns:
                connection.execute("ALTER TABLE surveys ADD COLUMN control_channel_id INTEGER")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS survey_votes (
                    survey_id TEXT NOT NULL REFERENCES surveys(survey_id) ON DELETE CASCADE,
                    user_id INTEGER NOT NULL,
                    option_index INTEGER NOT NULL,
                    voter_name TEXT NOT NULL DEFAULT 'Usuario no disponible',
                    PRIMARY KEY (survey_id, user_id)
                )
                """
            )
            vote_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(survey_votes)")
            }
            if "voter_name" not in vote_columns:
                connection.execute(
                    "ALTER TABLE survey_votes ADD COLUMN voter_name TEXT NOT NULL "
                    "DEFAULT 'Usuario no disponible'"
                )
            connection.execute("DELETE FROM surveys WHERE message_id IS NULL")

    await asyncio.to_thread(initialize)
    logger.info(f"Almacenamiento SQLite de encuestas inicializado en {SURVEYS_DB_PATH}")


async def create_survey_record(survey):
    def create():
        with survey_db_connection() as connection:
            connection.execute(
                """
                INSERT INTO surveys (
                    survey_id, guild_id, channel_id, creator_id, question,
                    options_json, end_time, image_url
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    survey["survey_id"],
                    survey["guild_id"],
                    survey["channel_id"],
                    survey["creator_id"],
                    survey["question"],
                    json.dumps(survey["options"], ensure_ascii=False),
                    survey["end_time"],
                    survey["image_url"],
                ),
            )

    await asyncio.to_thread(create)


async def set_survey_message(survey_id, message_id, image_url):
    def update():
        with survey_db_connection() as connection:
            connection.execute(
                "UPDATE surveys SET message_id = ?, image_url = ? WHERE survey_id = ?",
                (message_id, image_url, survey_id),
            )

    await asyncio.to_thread(update)


async def set_survey_control_message(survey_id, channel_id, message_id):
    def update():
        with survey_db_connection() as connection:
            connection.execute(
                "UPDATE surveys SET control_channel_id = ?, control_message_id = ? WHERE survey_id = ?",
                (channel_id, message_id, survey_id),
            )

    await asyncio.to_thread(update)


def get_survey_staff_channel(guild):
    channel = (
        guild.get_channel(config.SURVEY_STAFF_CHANNEL_ID)
        if config.SURVEY_STAFF_CHANNEL_ID
        else None
    )
    if channel is None:
        configured_name = config.SURVEY_STAFF_CHANNEL_NAME.lstrip("#")
        channel = discord.utils.get(guild.text_channels, name=configured_name)
    if not isinstance(channel, discord.TextChannel):
        return None, "No encontré el canal de texto configurado para el control de Staff."
    if channel.permissions_for(guild.default_role).view_channel:
        return None, f"El canal {channel.mention} no es privado: ocúltalo a @everyone."
    bot_member = guild.me
    if bot_member is None:
        return None, "No pude verificar los permisos del bot en el canal de Staff."
    bot_permissions = channel.permissions_for(bot_member)
    if not bot_permissions.view_channel or not bot_permissions.send_messages:
        return None, f"El bot necesita ver y enviar mensajes en {channel.mention}."
    return channel, None


async def delete_survey_record(survey_id):
    def delete():
        with survey_db_connection() as connection:
            connection.execute("DELETE FROM surveys WHERE survey_id = ?", (survey_id,))

    await asyncio.to_thread(delete)


async def get_survey(survey_id):
    return await asyncio.to_thread(_get_survey_sync, survey_id)


async def get_survey_voters(survey_id):
    def read():
        with survey_db_connection() as connection:
            rows = connection.execute(
                """
                SELECT user_id, option_index, voter_name
                FROM survey_votes
                WHERE survey_id = ?
                ORDER BY option_index, voter_name COLLATE NOCASE
                """,
                (survey_id,),
            ).fetchall()
            return [dict(row) for row in rows]

    return await asyncio.to_thread(read)


async def list_active_surveys():
    def read():
        with survey_db_connection() as connection:
            rows = connection.execute(
                "SELECT * FROM surveys WHERE ended = 0 AND message_id IS NOT NULL"
            ).fetchall()
            return [_survey_from_row(connection, row) for row in rows]

    return await asyncio.to_thread(read)


async def list_survey_controls():
    def read():
        with survey_db_connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM surveys
                WHERE control_message_id IS NOT NULL AND message_id IS NOT NULL
                """
            ).fetchall()
            return [_survey_from_row(connection, row) for row in rows]

    return await asyncio.to_thread(read)


async def list_pending_survey_results():
    def read():
        with survey_db_connection() as connection:
            rows = connection.execute(
                "SELECT * FROM surveys WHERE ended = 1 AND result_announced = 0 AND message_id IS NOT NULL"
            ).fetchall()
            return [_survey_from_row(connection, row) for row in rows]

    return await asyncio.to_thread(read)


async def mark_survey_result_announced(survey_id):
    def update():
        with survey_db_connection() as connection:
            connection.execute(
                "UPDATE surveys SET result_announced = 1 WHERE survey_id = ?",
                (survey_id,),
            )

    await asyncio.to_thread(update)


async def cast_survey_vote(survey_id, user_id, option_index, voter_name="Usuario no disponible"):
    def vote():
        with survey_db_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM surveys WHERE survey_id = ?",
                (survey_id,),
            ).fetchone()
            if row is None:
                return "missing", None
            if row["ended"]:
                return "ended", _survey_from_row(connection, row)
            if row["end_time"] <= discord.utils.utcnow().timestamp():
                return "expired", _survey_from_row(connection, row)

            options = json.loads(row["options_json"])
            if not 0 <= option_index < len(options):
                return "invalid_option", None
            previous = connection.execute(
                "SELECT option_index FROM survey_votes WHERE survey_id = ? AND user_id = ?",
                (survey_id, user_id),
            ).fetchone()
            if previous is not None and previous["option_index"] == option_index:
                connection.execute(
                    "UPDATE survey_votes SET voter_name = ? WHERE survey_id = ? AND user_id = ?",
                    (voter_name, survey_id, user_id),
                )
                return "unchanged", _survey_from_row(connection, row)
            previous_counts = _survey_from_row(connection, row)["counts"]
            connection.execute(
                """
                INSERT INTO survey_votes (survey_id, user_id, option_index, voter_name)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (survey_id, user_id)
                DO UPDATE SET
                    option_index = excluded.option_index,
                    voter_name = excluded.voter_name
                """,
                (survey_id, user_id, option_index, voter_name),
            )
            updated = connection.execute(
                "SELECT * FROM surveys WHERE survey_id = ?",
                (survey_id,),
            ).fetchone()
            updated_survey = _survey_from_row(connection, updated)
            updated_survey["previous_counts"] = previous_counts
            return ("updated" if previous else "voted"), updated_survey

    return await asyncio.to_thread(vote)


async def remove_survey_vote(survey_id, user_id):
    def remove():
        with survey_db_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM surveys WHERE survey_id = ?",
                (survey_id,),
            ).fetchone()
            if row is None:
                return "missing", None
            if row["ended"]:
                return "ended", _survey_from_row(connection, row)
            if row["end_time"] <= discord.utils.utcnow().timestamp():
                return "expired", _survey_from_row(connection, row)

            previous_counts = _survey_from_row(connection, row)["counts"]
            cursor = connection.execute(
                "DELETE FROM survey_votes WHERE survey_id = ? AND user_id = ?",
                (survey_id, user_id),
            )
            updated = connection.execute(
                "SELECT * FROM surveys WHERE survey_id = ?",
                (survey_id,),
            ).fetchone()
            updated_survey = _survey_from_row(connection, updated)
            updated_survey["previous_counts"] = previous_counts
            return ("removed" if cursor.rowcount else "no_vote"), updated_survey

    return await asyncio.to_thread(remove)


async def reset_survey_votes(survey_id):
    def reset():
        with survey_db_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM surveys WHERE survey_id = ?",
                (survey_id,),
            ).fetchone()
            if row is None:
                return "missing", None
            if row["ended"]:
                return "ended", _survey_from_row(connection, row)
            if row["end_time"] <= discord.utils.utcnow().timestamp():
                return "expired", _survey_from_row(connection, row)

            previous_counts = _survey_from_row(connection, row)["counts"]
            cursor = connection.execute(
                "DELETE FROM survey_votes WHERE survey_id = ?",
                (survey_id,),
            )
            updated = connection.execute(
                "SELECT * FROM surveys WHERE survey_id = ?",
                (survey_id,),
            ).fetchone()
            updated_survey = _survey_from_row(connection, updated)
            updated_survey["previous_counts"] = previous_counts
            return "reset", (updated_survey, cursor.rowcount)

    return await asyncio.to_thread(reset)


async def finish_survey(survey_id):
    def finish():
        with survey_db_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM surveys WHERE survey_id = ?",
                (survey_id,),
            ).fetchone()
            if row is None:
                return "missing", None
            if row["ended"]:
                return "ended", _survey_from_row(connection, row)
            connection.execute(
                "UPDATE surveys SET ended = 1 WHERE survey_id = ? AND ended = 0",
                (survey_id,),
            )
            updated = connection.execute(
                "SELECT * FROM surveys WHERE survey_id = ?",
                (survey_id,),
            ).fetchone()
            return "finished", _survey_from_row(connection, updated)

    return await asyncio.to_thread(finish)


def get_drop_channel(guild):
    return get_configured_channel(guild, config.DROP_CHANNEL_ID, config.DROP_CHANNEL_NAME)


def is_drop_channel(guild, channel_id):
    channel = get_drop_channel(guild)
    return channel is not None and channel.id == channel_id


def can_manage_drop(member):
    guild = member.guild
    if member.id == guild.owner_id or member.guild_permissions.administrator:
        return True

    authorized_role_ids = {config.ADMIN_ROLE_ID, config.SUPPORT_ROLE_ID}
    if any(role.id in authorized_role_ids for role in member.roles if role.id in authorized_role_ids):
        return True

    co_admin_role = get_co_admin_role(guild)
    if co_admin_role is not None and co_admin_role in member.roles:
        return True

    allowed_role_names = {
        "admin", "administrator", "staff", "moderator",
        "founder", "founders", "creator", "creators", "owner",
    }
    return any(
        re.sub(r"[^a-z0-9]", "", role.name.casefold()) in allowed_role_names
        for role in member.roles
    )


def can_view_drop_participants(drop, member):
    guild = member.guild
    if drop.get("creator_id") == member.id or member.id == guild.owner_id:
        return True
    if member.guild_permissions.administrator:
        return True

    co_admin_role = get_co_admin_role(guild)
    if co_admin_role is not None and co_admin_role in member.roles:
        return True
    admin_role = guild.get_role(config.ADMIN_ROLE_ID) if config.ADMIN_ROLE_ID else None
    return admin_role is not None and admin_role in member.roles


async def initialize_drop_store():
    if reputation_pool is None:
        return

    async with reputation_pool.acquire() as connection:
        await connection.execute(
            """
            CREATE TABLE IF NOT EXISTS nexus_drops (
                message_id BIGINT PRIMARY KEY,
                guild_id BIGINT NOT NULL,
                channel_id BIGINT NOT NULL,
                creator_id BIGINT,
                prize TEXT NOT NULL,
                description TEXT NOT NULL,
                image_url TEXT,
                winners_count INTEGER NOT NULL,
                participants JSONB NOT NULL DEFAULT '[]'::jsonb,
                winner_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
                end_time DOUBLE PRECISION NOT NULL,
                ended BOOLEAN NOT NULL DEFAULT FALSE,
                result_published BOOLEAN NOT NULL DEFAULT FALSE
            )
            """
        )
        await connection.execute(
            """
            ALTER TABLE nexus_drops
            ADD COLUMN IF NOT EXISTS result_published BOOLEAN NOT NULL DEFAULT FALSE
            """
        )
        await connection.execute(
            """
            ALTER TABLE nexus_drops
            ADD COLUMN IF NOT EXISTS creator_id BIGINT
            """
        )


def _read_drop_file():
    if not os.path.exists(DROP_FILE):
        return []
    with open(DROP_FILE, "r", encoding="utf-8") as file:
        records = json.load(file)
    if not isinstance(records, list):
        raise ValueError(f"{DROP_FILE} debe contener una lista JSON")
    return records


def _write_drop_file(records):
    directory = os.path.dirname(os.path.abspath(DROP_FILE))
    os.makedirs(directory, exist_ok=True)
    temporary_file = f"{DROP_FILE}.tmp"
    with open(temporary_file, "w", encoding="utf-8") as file:
        json.dump(records, file, indent=4, ensure_ascii=False)
        file.flush()
        os.fsync(file.fileno())
    os.replace(temporary_file, DROP_FILE)


def _drop_from_row(row):
    return {
        "message_id": row["message_id"],
        "guild_id": row["guild_id"],
        "channel_id": row["channel_id"],
        "creator_id": row["creator_id"],
        "prize": row["prize"],
        "description": row["description"],
        "image_url": row["image_url"],
        "winners_count": row["winners_count"],
        "participants": json.loads(row["participants"]),
        "winner_ids": json.loads(row["winner_ids"]),
        "end_time": row["end_time"],
        "ended": row["ended"],
        "result_published": row["result_published"],
    }


async def create_drop_record(drop):
    if reputation_pool is not None:
        async with reputation_pool.acquire() as connection:
            await connection.execute(
                """
                INSERT INTO nexus_drops (
                    message_id, guild_id, channel_id, creator_id, prize, description, image_url,
                    winners_count, participants, winner_ids, end_time, ended
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9::jsonb, $10::jsonb, $11, FALSE)
                """,
                drop["message_id"],
                drop["guild_id"],
                drop["channel_id"],
                drop["creator_id"],
                drop["prize"],
                drop["description"],
                drop["image_url"],
                drop["winners_count"],
                json.dumps(drop["participants"]),
                json.dumps(drop["winner_ids"]),
                drop["end_time"],
            )
        return

    async with drop_store_lock:
        records = _read_drop_file()
        records.append(drop)
        _write_drop_file(records)


async def list_active_drops():
    if reputation_pool is not None:
        async with reputation_pool.acquire() as connection:
            rows = await connection.fetch(
                """
                SELECT message_id, guild_id, channel_id, creator_id, prize, description, image_url,
                       winners_count, participants::text AS participants,
                       winner_ids::text AS winner_ids, end_time, ended, result_published
                FROM nexus_drops
                WHERE ended = FALSE
                """
            )
        return [_drop_from_row(row) for row in rows]

    async with drop_store_lock:
        return [drop for drop in _read_drop_file() if not drop.get("ended", False)]


async def get_drop_record(message_id):
    if reputation_pool is not None:
        async with reputation_pool.acquire() as connection:
            row = await connection.fetchrow(
                """
                SELECT message_id, guild_id, channel_id, creator_id, prize, description, image_url,
                       winners_count, participants::text AS participants,
                       winner_ids::text AS winner_ids, end_time, ended, result_published
                FROM nexus_drops
                WHERE message_id = $1
                """,
                message_id,
            )
        return _drop_from_row(row) if row is not None else None

    async with drop_store_lock:
        return next(
            (drop for drop in _read_drop_file() if drop["message_id"] == message_id),
            None,
        )


async def list_pending_drop_results():
    if reputation_pool is not None:
        async with reputation_pool.acquire() as connection:
            rows = await connection.fetch(
                """
                SELECT message_id, guild_id, channel_id, creator_id, prize, description, image_url,
                       winners_count, participants::text AS participants,
                       winner_ids::text AS winner_ids, end_time, ended, result_published
                FROM nexus_drops
                WHERE ended = TRUE AND result_published = FALSE
                """
            )
        return [_drop_from_row(row) for row in rows]

    async with drop_store_lock:
        return [
            drop for drop in _read_drop_file()
            if drop.get("ended", False) and not drop.get("result_published", False)
        ]


async def mark_drop_result_published(message_id):
    if reputation_pool is not None:
        async with reputation_pool.acquire() as connection:
            await connection.execute(
                "UPDATE nexus_drops SET result_published = TRUE WHERE message_id = $1",
                message_id,
            )
        return

    async with drop_store_lock:
        records = _read_drop_file()
        drop = next((item for item in records if item["message_id"] == message_id), None)
        if drop is not None:
            drop["result_published"] = True
            _write_drop_file(records)


async def add_drop_participant(message_id, user_id):
    if reputation_pool is not None:
        async with reputation_pool.acquire() as connection:
            async with connection.transaction():
                row = await connection.fetchrow(
                    """
                    SELECT message_id, guild_id, channel_id, creator_id, prize, description, image_url,
                           winners_count, participants::text AS participants,
                           winner_ids::text AS winner_ids, end_time, ended, result_published
                    FROM nexus_drops
                    WHERE message_id = $1
                    FOR UPDATE
                    """,
                    message_id,
                )
                if row is None:
                    return "missing", None
                drop = _drop_from_row(row)
                if drop["ended"] or drop["end_time"] <= discord.utils.utcnow().timestamp():
                    return "ended", drop
                user_key = str(user_id)
                if user_key in drop["participants"]:
                    return "already_joined", drop
                drop["participants"].append(user_key)
                await connection.execute(
                    "UPDATE nexus_drops SET participants = $2::jsonb WHERE message_id = $1",
                    message_id,
                    json.dumps(drop["participants"]),
                )
                return "joined", drop

    async with drop_store_lock:
        records = _read_drop_file()
        drop = next((item for item in records if item["message_id"] == message_id), None)
        if drop is None:
            return "missing", None
        if drop.get("ended") or drop["end_time"] <= discord.utils.utcnow().timestamp():
            return "ended", drop
        user_key = str(user_id)
        if user_key in drop["participants"]:
            return "already_joined", drop
        drop["participants"].append(user_key)
        _write_drop_file(records)
        return "joined", drop


async def finish_drop_record(message_id):
    if reputation_pool is not None:
        async with reputation_pool.acquire() as connection:
            async with connection.transaction():
                row = await connection.fetchrow(
                    """
                    SELECT message_id, guild_id, channel_id, creator_id, prize, description, image_url,
                           winners_count, participants::text AS participants,
                           winner_ids::text AS winner_ids, end_time, ended, result_published
                    FROM nexus_drops
                    WHERE message_id = $1
                    FOR UPDATE
                    """,
                    message_id,
                )
                if row is None:
                    return "missing", None
                drop = _drop_from_row(row)
                if drop["ended"]:
                    return "ended", drop
                participant_ids = drop["participants"]
                winners_count = min(len(participant_ids), drop["winners_count"])
                drop["winner_ids"] = random.sample(participant_ids, winners_count) if winners_count else []
                drop["ended"] = True
                await connection.execute(
                    """
                    UPDATE nexus_drops
                    SET winner_ids = $2::jsonb, ended = TRUE
                    WHERE message_id = $1
                    """,
                    message_id,
                    json.dumps(drop["winner_ids"]),
                )
                return "finished", drop

    async with drop_store_lock:
        records = _read_drop_file()
        drop = next((item for item in records if item["message_id"] == message_id), None)
        if drop is None:
            return "missing", None
        if drop.get("ended"):
            return "ended", drop
        participant_ids = drop["participants"]
        winners_count = min(len(participant_ids), drop["winners_count"])
        drop["winner_ids"] = random.sample(participant_ids, winners_count) if winners_count else []
        drop["ended"] = True
        _write_drop_file(records)
        return "finished", drop


def build_drop_embed(drop):
    is_ended = drop["ended"]
    status = "🔒 **FINALIZADO**" if is_ended else "🟢 **ACTIVO**"
    description = f"{status}\n\n**¡NUEVO DROP DISPONIBLE!**\n\n{drop['description']}"
    embed = discord.Embed(title="🎁 NEXUS DROP", description=description, color=DROP_COLOR)
    embed.add_field(name="🎁 Premio", value=drop["prize"], inline=True)
    embed.add_field(name="🏆 Ganadores", value=str(drop["winners_count"]), inline=True)
    embed.add_field(
        name="⏳ Finaliza en",
        value="Drop finalizado" if is_ended else f"<t:{int(drop['end_time'])}:R>",
        inline=True,
    )
    embed.add_field(name="👥 Participantes", value=str(len(drop["participants"])), inline=True)
    if is_ended:
        winners = ", ".join(f"<@{user_id}>" for user_id in drop["winner_ids"]) or "Ninguno"
        embed.add_field(name="🎉 Resultado", value=winners, inline=False)
    if drop["image_url"]:
        embed.set_image(url=drop["image_url"])
    embed.set_footer(text="NEXUS STOCK • OFFICIAL DROP")
    embed.timestamp = discord.utils.utcnow()
    return embed


async def publish_drop_result(drop):
    async with drop_publish_lock:
        pending = await list_pending_drop_results()
        drop = next((item for item in pending if item["message_id"] == drop["message_id"]), None)
        if drop is None:
            return

        channel = bot.get_channel(drop["channel_id"])
        if channel is None:
            channel = await bot.fetch_channel(drop["channel_id"])
        message = await channel.fetch_message(drop["message_id"])
        await message.edit(
            embed=build_drop_embed(drop),
            view=None,
        )

        if drop["winner_ids"]:
            winners = ", ".join(f"<@{user_id}>" for user_id in drop["winner_ids"])
            ticket_channel = bot.get_channel(config.TICKET_OPEN_CHANNEL_ID)
            ticket_mention = (
                ticket_channel.mention
                if ticket_channel is not None
                else f"<#{config.TICKET_OPEN_CHANNEL_ID}>"
            )
            if len(drop["winner_ids"]) == 1:
                content = (
                    f"🎉 ¡Felicidades {winners}! Ganaste **{drop['prize']}**. "
                    f"Abre un ticket en {ticket_mention} para reclamarlo."
                )
            else:
                content = (
                    f"🎉 ¡Felicidades {winners}! Ganaron **{drop['prize']}**. "
                    f"Abran un ticket en {ticket_mention} para reclamarlo."
                )
            allowed_mentions = discord.AllowedMentions(users=True, roles=False, everyone=False)
        else:
            content = f"El Drop de **{drop['prize']}** terminó sin participantes."
            allowed_mentions = discord.AllowedMentions.none()
        await channel.send(content, allowed_mentions=allowed_mentions)
        await mark_drop_result_published(drop["message_id"])

async def get_next_vouch_number(channel) -> int:
    """Guarda el contador de vouches en el topic del canal para que sobreviva a reinicios de Render."""
    import re
    channel_key = None
    normalized_channel_name = re.sub(r"[^a-z0-9]", "", channel.name.casefold())
    for seller_key, channel_config in config.VOUCHES_CHANNELS.items():
        configured_id = channel_config.get("id")
        configured_name = re.sub(r"[^a-z0-9]", "", channel_config["name"].casefold())
        if (configured_id and channel.id == configured_id) or normalized_channel_name == configured_name:
            channel_key = seller_key
            break

    topic = channel.topic or ""
    reset_marker = f"VOUCH_BASELINE_V1:{channel_key}" if channel_key else None
    if channel_key and reset_marker not in topic:
        current = config.VOUCH_COUNTER_STARTS.get(channel_key, 0)
        topic = f"{topic + ' ' if topic else ''}{reset_marker}"
    else:
        current = 0
        match = re.search(r'VOUCH_COUNT:(\d+)', topic)
        if match:
            current = int(match.group(1))
    new_count = current + 1
    tag = f"VOUCH_COUNT:{new_count}"
    if topic and re.search(r'VOUCH_COUNT:\d+', topic):
        new_topic = re.sub(r'VOUCH_COUNT:\d+', tag, topic)
    else:
        new_topic = f"{topic + ' ' if topic else ''}{tag}"
    try:
        await channel.edit(topic=new_topic)
    except discord.Forbidden:
        logger.warning("No tengo permisos para editar el topic del canal de vouches")
    return new_count

def parse_duration(duration_str: str) -> Optional[int]:
    """Convierte una cadena de duración (ej. 10s, 5m, 2h, 1d) a segundos."""
    import re
    pattern = r'^(\d+)([smhd])$'
    match = re.match(pattern, duration_str.lower())
    if not match:
        return None
    
    amount = int(match.group(1))
    unit = match.group(2)
    
    if unit == 's':
        return amount
    elif unit == 'm':
        return amount * 60
    elif unit == 'h':
        return amount * 3600
    elif unit == 'd':
        return amount * 86400
    return None

def load_giveaways():
    import os
    if not os.path.exists(GIVEAWAYS_FILE):
        return []
    try:
        with open(GIVEAWAYS_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        logger.error(f"Error cargando sorteos: {e}")
        return []

def save_giveaways(data):
    try:
        with open(GIVEAWAYS_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=4, ensure_ascii=False)
    except Exception as e:
        logger.error(f"Error guardando sorteos: {e}")

REPUTATION_FILE = os.getenv("REPUTATION_FILE", "reputation.json")
REPUTATION_DATABASE_URL = os.getenv("DATABASE_URL")
ACCOUNT_LISTINGS_DB_PATH = os.getenv("ACCOUNT_LISTINGS_DB_PATH", "account_listings.sqlite3")
reputation_pool = None


class AccountListingPersistenceError(Exception):
    pass


def _ensure_account_listings_sqlite(connection):
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS nexus_account_listings (
            message_id INTEGER PRIMARY KEY,
            guild_id INTEGER NOT NULL,
            channel_id INTEGER NOT NULL,
            publisher_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            price TEXT NOT NULL,
            delivery_method TEXT NOT NULL,
            guarantee INTEGER NOT NULL,
            guarantee_duration TEXT NOT NULL DEFAULT '',
            characteristics TEXT NOT NULL
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS nexus_account_listing_pages (
            message_id INTEGER NOT NULL,
            page_index INTEGER NOT NULL,
            image_data BLOB NOT NULL,
            PRIMARY KEY (message_id, page_index)
        )
        """
    )
    listing_columns = {
        row[1]
        for row in connection.execute("PRAGMA table_info(nexus_account_listings)")
    }
    if "guarantee_duration" not in listing_columns:
        connection.execute(
            """
            ALTER TABLE nexus_account_listings
            ADD COLUMN guarantee_duration TEXT NOT NULL DEFAULT ''
            """
        )


def _save_account_listing_sqlite(record, page_images):
    directory = os.path.dirname(os.path.abspath(ACCOUNT_LISTINGS_DB_PATH))
    os.makedirs(directory, exist_ok=True)
    with sqlite3.connect(ACCOUNT_LISTINGS_DB_PATH, timeout=15) as connection:
        _ensure_account_listings_sqlite(connection)
        connection.execute(
            """
            INSERT INTO nexus_account_listings (
                message_id, guild_id, channel_id, publisher_id, title,
                description, price, delivery_method, guarantee,
                guarantee_duration, characteristics
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(message_id) DO UPDATE SET
                guild_id = excluded.guild_id,
                channel_id = excluded.channel_id,
                publisher_id = excluded.publisher_id,
                title = excluded.title,
                description = excluded.description,
                price = excluded.price,
                delivery_method = excluded.delivery_method,
                guarantee = excluded.guarantee,
                guarantee_duration = excluded.guarantee_duration,
                characteristics = excluded.characteristics
            """,
            (
                record["message_id"],
                record["guild_id"],
                record["channel_id"],
                record["publisher_id"],
                record["title"],
                record["description"],
                record["price"],
                record["delivery_method"],
                record["guarantee"],
                record["guarantee_duration"],
                record["characteristics"],
            ),
        )
        connection.execute(
            "DELETE FROM nexus_account_listing_pages WHERE message_id = ?",
            (record["message_id"],),
        )
        connection.executemany(
            """
            INSERT INTO nexus_account_listing_pages (message_id, page_index, image_data)
            VALUES (?, ?, ?)
            """,
            (
                (record["message_id"], page_index, page_image)
                for page_index, page_image in enumerate(page_images)
            ),
        )


def _load_account_listing_sqlite(message_id):
    directory = os.path.dirname(os.path.abspath(ACCOUNT_LISTINGS_DB_PATH))
    os.makedirs(directory, exist_ok=True)
    with sqlite3.connect(ACCOUNT_LISTINGS_DB_PATH, timeout=15) as connection:
        connection.row_factory = sqlite3.Row
        _ensure_account_listings_sqlite(connection)
        row = connection.execute(
            "SELECT * FROM nexus_account_listings WHERE message_id = ?",
            (message_id,),
        ).fetchone()
    return dict(row) if row is not None else None


def _load_account_listing_pages_sqlite(message_id):
    directory = os.path.dirname(os.path.abspath(ACCOUNT_LISTINGS_DB_PATH))
    os.makedirs(directory, exist_ok=True)
    with sqlite3.connect(ACCOUNT_LISTINGS_DB_PATH, timeout=15) as connection:
        _ensure_account_listings_sqlite(connection)
        rows = connection.execute(
            """
            SELECT image_data
            FROM nexus_account_listing_pages
            WHERE message_id = ?
            ORDER BY page_index
            """,
            (message_id,),
        ).fetchall()
    return [bytes(row[0]) for row in rows]


async def save_account_listing(record, page_images):
    page_images = [bytes(page_image) for page_image in page_images]
    if not page_images:
        raise ValueError("Una publicación de cuenta requiere al menos una imagen.")

    try:
        if reputation_pool is None:
            await asyncio.to_thread(_save_account_listing_sqlite, record, page_images)
            return

        async with reputation_pool.acquire() as connection:
            async with connection.transaction():
                await connection.execute(
                    """
                    INSERT INTO nexus_account_listings (
                        message_id, guild_id, channel_id, publisher_id, title,
                        description, price, delivery_method, guarantee,
                        guarantee_duration, characteristics
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
                    ON CONFLICT (message_id) DO UPDATE SET
                        guild_id = EXCLUDED.guild_id,
                        channel_id = EXCLUDED.channel_id,
                        publisher_id = EXCLUDED.publisher_id,
                        title = EXCLUDED.title,
                        description = EXCLUDED.description,
                        price = EXCLUDED.price,
                        delivery_method = EXCLUDED.delivery_method,
                        guarantee = EXCLUDED.guarantee,
                        guarantee_duration = EXCLUDED.guarantee_duration,
                        characteristics = EXCLUDED.characteristics
                    """,
                    record["message_id"],
                    record["guild_id"],
                    record["channel_id"],
                    record["publisher_id"],
                    record["title"],
                    record["description"],
                    record["price"],
                    record["delivery_method"],
                    record["guarantee"],
                    record["guarantee_duration"],
                    record["characteristics"],
                )
                await connection.execute(
                    "DELETE FROM nexus_account_listing_pages WHERE message_id = $1",
                    record["message_id"],
                )
                await connection.executemany(
                    """
                    INSERT INTO nexus_account_listing_pages (message_id, page_index, image_data)
                    VALUES ($1, $2, $3)
                    """,
                    [
                        (record["message_id"], page_index, page_image)
                        for page_index, page_image in enumerate(page_images)
                    ],
                )
    except (asyncpg.PostgresError, asyncpg.InterfaceError, sqlite3.Error, OSError, TimeoutError) as error:
        raise AccountListingPersistenceError(
            f"No se pudo guardar la publicación {record['message_id']}."
        ) from error


async def load_account_listing(message_id):
    try:
        if reputation_pool is None:
            return await asyncio.to_thread(_load_account_listing_sqlite, message_id)

        async with reputation_pool.acquire() as connection:
            row = await connection.fetchrow(
                """
                SELECT message_id, guild_id, channel_id, publisher_id, title,
                       description, price, delivery_method, guarantee,
                       guarantee_duration, characteristics
                FROM nexus_account_listings
                WHERE message_id = $1
                """,
                message_id,
            )
        return dict(row) if row is not None else None
    except (asyncpg.PostgresError, asyncpg.InterfaceError, sqlite3.Error, OSError, TimeoutError) as error:
        raise AccountListingPersistenceError(
            f"No se pudo cargar la publicación {message_id}."
        ) from error


async def load_account_listing_pages(message_id):
    try:
        if reputation_pool is None:
            return await asyncio.to_thread(_load_account_listing_pages_sqlite, message_id)

        async with reputation_pool.acquire() as connection:
            rows = await connection.fetch(
                """
                SELECT image_data
                FROM nexus_account_listing_pages
                WHERE message_id = $1
                ORDER BY page_index
                """,
                message_id,
            )
        return [bytes(row["image_data"]) for row in rows]
    except (asyncpg.PostgresError, asyncpg.InterfaceError, sqlite3.Error, OSError, TimeoutError) as error:
        raise AccountListingPersistenceError(
            f"No se pudieron cargar las imágenes de la publicación {message_id}."
        ) from error

def _read_reputation_file():
    if not os.path.exists(REPUTATION_FILE):
        return {}
    with open(REPUTATION_FILE, "r", encoding="utf-8") as file:
        data = json.load(file)
    if not isinstance(data, dict):
        raise ValueError(f"{REPUTATION_FILE} debe contener un objeto JSON")
    return data

def _write_reputation_file(data):
    directory = os.path.dirname(os.path.abspath(REPUTATION_FILE))
    os.makedirs(directory, exist_ok=True)
    temporary_file = f"{REPUTATION_FILE}.tmp"
    with open(temporary_file, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=4, ensure_ascii=False)
        file.flush()
        os.fsync(file.fileno())
    os.replace(temporary_file, REPUTATION_FILE)

async def initialize_reputation_store():
    global reputation_pool
    if not REPUTATION_DATABASE_URL:
        if os.getenv("RENDER") or os.getenv("RENDER_SERVICE_ID"):
            raise RuntimeError(
                "DATABASE_URL es obligatorio en Render para guardar reputación "
                "sin perderla en reinicios o despliegues."
            )
        return

    from urllib.parse import urlsplit, urlunsplit

    parsed_url = urlsplit(REPUTATION_DATABASE_URL)
    if parsed_url.scheme == "postgres":
        parsed_url = parsed_url._replace(scheme="postgresql")
    query = "&".join(
        item for item in parsed_url.query.split("&")
        if item and item.split("=", 1)[0] not in {"sslmode", "channel_binding"}
    )
    database_url = urlunsplit(parsed_url._replace(query=query))
    ssl = "require" if parsed_url.hostname not in {"localhost", "127.0.0.1"} else None
    reputation_pool = await asyncpg.create_pool(
        dsn=database_url,
        ssl=ssl,
        statement_cache_size=0,
        min_size=1,
        max_size=3,
    )
    async with reputation_pool.acquire() as connection:
        await connection.execute(
            """
            CREATE TABLE IF NOT EXISTS nexus_reputation (
                id SMALLINT PRIMARY KEY CHECK (id = 1),
                data JSONB NOT NULL
            )
            """
        )
        await connection.execute(
            """
            CREATE TABLE IF NOT EXISTS nexus_account_listings (
                message_id BIGINT PRIMARY KEY,
                guild_id BIGINT NOT NULL,
                channel_id BIGINT NOT NULL,
                publisher_id BIGINT NOT NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                price TEXT NOT NULL,
                delivery_method TEXT NOT NULL,
                guarantee BOOLEAN NOT NULL,
                guarantee_duration TEXT NOT NULL DEFAULT '',
                characteristics TEXT NOT NULL
            )
            """
        )
        await connection.execute(
            """
            ALTER TABLE nexus_account_listings
            ADD COLUMN IF NOT EXISTS guarantee_duration TEXT NOT NULL DEFAULT ''
            """
        )
        await connection.execute(
            """
            CREATE TABLE IF NOT EXISTS nexus_account_listing_pages (
                message_id BIGINT NOT NULL
                    REFERENCES nexus_account_listings(message_id) ON DELETE CASCADE,
                page_index INTEGER NOT NULL,
                image_data BYTEA NOT NULL,
                PRIMARY KEY (message_id, page_index)
            )
            """
        )
        stored_data = await connection.fetchval(
            "SELECT data::text FROM nexus_reputation WHERE id = 1"
        )
        if stored_data is None and os.path.exists(REPUTATION_FILE):
            local_data = _read_reputation_file()
            await connection.execute(
                """
                INSERT INTO nexus_reputation (id, data)
                VALUES (1, $1::jsonb)
                ON CONFLICT (id) DO NOTHING
                """,
                json.dumps(local_data, ensure_ascii=False),
            )
    logger.info("Almacenamiento persistente de reputación conectado")

async def load_reputation():
    if reputation_pool:
        async with reputation_pool.acquire() as connection:
            data = await connection.fetchval(
                "SELECT data::text FROM nexus_reputation WHERE id = 1"
            )
        return json.loads(data) if data else {}
    return _read_reputation_file()

async def save_reputation(data):
    if not isinstance(data, dict):
        raise ValueError("Los datos de reputación deben ser un objeto")
    if reputation_pool:
        async with reputation_pool.acquire() as connection:
            await connection.execute(
                """
                INSERT INTO nexus_reputation (id, data)
                VALUES (1, $1::jsonb)
                ON CONFLICT (id) DO UPDATE SET data = EXCLUDED.data
                """,
                json.dumps(data, ensure_ascii=False),
            )
        return
    _write_reputation_file(data)

async def seed_initial_purchase_counts(guild, reputation=None):
    reputation = dict(reputation if reputation is not None else await load_reputation())
    if reputation.get("_initial_purchase_seed_version") == 1:
        return reputation

    members = list(guild.members)
    normalized_members = {
        re.sub(r"[^a-z0-9]", "", name.casefold()): member
        for member in members
        for name in {member.name, member.display_name, getattr(member, "global_name", None) or ""}
        if name
    }
    resolved = {}
    for username, count in config.INITIAL_PURCHASE_COUNTS.items():
        normalized_username = re.sub(r"[^a-z0-9]", "", username.casefold())
        member = normalized_members.get(normalized_username)
        if member:
            resolved[str(member.id)] = count

    if len(resolved) != len(config.INITIAL_PURCHASE_COUNTS):
        try:
            async for member in guild.fetch_members(limit=None):
                names = {member.name, member.display_name, getattr(member, "global_name", None) or ""}
                for username, count in config.INITIAL_PURCHASE_COUNTS.items():
                    normalized_username = re.sub(r"[^a-z0-9]", "", username.casefold())
                    if any(re.sub(r"[^a-z0-9]", "", name.casefold()) == normalized_username for name in names if name):
                        resolved[str(member.id)] = count
        except (discord.Forbidden, discord.HTTPException) as e:
            logger.warning(f"No pude buscar todos los miembros para inicializar el Top: {e}")

    if len(resolved) != len(config.INITIAL_PURCHASE_COUNTS):
        missing = set(config.INITIAL_PURCHASE_COUNTS) - {
            username for username in config.INITIAL_PURCHASE_COUNTS
            if re.sub(r"[^a-z0-9]", "", username.casefold()) in normalized_members
        }
        logger.warning(f"No se resolvieron todos los usuarios iniciales del Top: {', '.join(sorted(missing))}")
        return reputation

    for user_id, count in resolved.items():
        reputation[user_id] = max(reputation.get(user_id, 0), count)
    reputation["_initial_purchase_seed_version"] = 1
    await save_reputation(reputation)
    return reputation

async def apply_purchase_rank(guild, member, total: int):
    """Asigna el rol de rango más alto alcanzado según el total de compras."""
    tiers = sorted(config.PURCHASE_RANK_ROLES.items())
    achieved_name = None
    for threshold, role_name in tiers:
        if total >= threshold:
            achieved_name = role_name
    if not achieved_name:
        return

    all_tier_names = {name for _, name in tiers}
    target_role = discord.utils.get(guild.roles, name=achieved_name)
    if not target_role:
        logger.warning(f"No se encontró el rol de rango '{achieved_name}' en {guild.name}")
        return

    roles_to_remove = [role for role in member.roles if role.name in all_tier_names and role.name != achieved_name]
    try:
        if roles_to_remove:
            await member.remove_roles(*roles_to_remove, reason="Actualización de rango por compras")
        if target_role not in member.roles:
            await member.add_roles(target_role, reason="Rango alcanzado por compras")
    except discord.Forbidden:
        logger.warning(f"No tengo permisos para asignar rangos por compras a {member}")

def _top_purchasers(reputation: dict, limit: int):
    buyer_counts = ((uid, count) for uid, count in reputation.items() if uid.isdigit())
    return sorted(buyer_counts, key=lambda item: item[1], reverse=True)[:limit]

async def _get_member_for_leaderboard(guild, user_id: int):
    member = guild.get_member(user_id)
    if member:
        return member
    try:
        return await guild.fetch_member(user_id)
    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
        return None

async def maybe_announce_leaderboard(
    guild,
    channel,
    reputation_before: dict,
    reputation_after: dict,
    allowed_mentions: Optional[discord.AllowedMentions] = None,
):
    if not config.LEADERBOARD_ENABLED:
        return
    limit = config.LEADERBOARD_SIZE
    before_ids = [uid for uid, _ in _top_purchasers(reputation_before, limit)]
    after_top = _top_purchasers(reputation_after, limit)
    after_ids = [uid for uid, _ in after_top]
    if before_ids == after_ids:
        return

    medals = ["🥇", "🥈", "🥉"]
    lines = []
    for index, (uid, count) in enumerate(after_top, start=1):
        member = await _get_member_for_leaderboard(guild, int(uid))
        display = member.mention if member else f"Usuario fuera del servidor (`{uid}`)"
        rank_icon = medals[index - 1] if index <= 3 else f"`#{index}`"
        lines.append(f"{rank_icon} {display} — **{count}** cuentas")

    embed = discord.Embed(
        title="🏆 TOP COMPRADORES — NEXUS STOCK",
        description="\n".join(lines) if lines else "Aún no hay compras registradas.",
        color=config.COLOR_EMBED
    )
    embed.set_footer(text="Nexus Stock © Todos los derechos reservados")
    embed.timestamp = discord.utils.utcnow()
    await channel.send(
        embed=embed,
        allowed_mentions=(
            allowed_mentions
            if allowed_mentions is not None
            else discord.AllowedMentions(users=True)
        ),
    )

def counts_as_account_purchase(product: str, extra_text: str = "") -> bool:
    """Una compra cuenta para reputación solo si el producto es una cuenta y hay signo $."""
    product_text = (product or "").casefold()
    is_account = bool(re.search(r"\b(cuentas?|accounts?)\b", product_text))
    has_price = "$" in product_text or "$" in (extra_text or "")
    return is_account and has_price

async def register_purchase(guild, user, amount: int = 1, seller: str = "Nexus", credited_member=None):
    """Registra las compras del cliente y las ventas del vendedor por separado."""
    if not config.REPUTATION_ENABLED:
        return
    credited_member = credited_member or user
    reputation_before = await seed_initial_purchase_counts(guild)
    reputation = dict(reputation_before)
    buyer_key = str(user.id)
    seller_key = f"seller:{credited_member.id}"
    reputation[buyer_key] = reputation.get(buyer_key, 0) + amount
    reputation[seller_key] = reputation.get(seller_key, 0) + amount
    await save_reputation(reputation)

    channel = get_configured_channel(guild, config.REPUTATION_CHANNEL_ID, config.REPUTATION_CHANNEL_NAME)
    if not channel:
        logger.warning(f"No se encontró el canal de reputación en {guild.name}")
        return

    buyer_total = reputation[buyer_key]
    seller_total = reputation[seller_key]
    embed = discord.Embed(
        title="🛒 COMPRA REGISTRADA",
        description=(
            f"🛒 **{user.mention}** compró una cuenta a **{credited_member.mention}**.\n\n"
            f"📦 **Cuentas compradas por el cliente:** `{buyer_total}`\n"
            f"🏪 **Ventas registradas del vendedor:** `{seller_total}`\n\n"
            "⭐ Gracias por confiar en **Nexus Stock**.\n"
            "La venta ha sido registrada correctamente en nuestro sistema.\n\n"
            "🔴 **Nexus Stock • Trusted Stock**"
        ),
        color=config.COLOR_EMBED
    )
    embed.set_thumbnail(url=user.display_avatar.url)
    embed.timestamp = discord.utils.utcnow()
    await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions(users=True))

    if isinstance(user, discord.Member):
        await apply_purchase_rank(guild, user, buyer_total)

    await maybe_announce_leaderboard(guild, channel, reputation_before, reputation)

async def recover_reputation_from_history(guild):
    channel = get_configured_channel(guild, config.REPUTATION_CHANNEL_ID, config.REPUTATION_CHANNEL_NAME)
    if not channel:
        raise ValueError("No encontré el canal de reputación configurado.")

    recovered = {}
    previous_totals = {}
    recognized_messages = 0
    async for message in channel.history(limit=None, oldest_first=True):
        for embed in message.embeds:
            if embed.title != "🛒 COMPRA REGISTRADA" or not embed.description:
                continue
            participants = re.search(
                r"<@!?(\d+)>\*{0,2}\s+compr[oó]\s+una cuenta a\s+\*{0,2}<@!?(\d+)>",
                embed.description,
                re.IGNORECASE,
            )
            buyer_total = re.search(
                r"Cuentas compradas por el cliente:\*{0,2}\s*`(\d+)`",
                embed.description,
            )
            seller_total = re.search(
                r"Ventas registradas del vendedor:\*{0,2}\s*`(\d+)`",
                embed.description,
            )
            if not participants or not buyer_total or not seller_total:
                continue

            recognized_messages += 1
            entries = (
                (participants.group(1), int(buyer_total.group(1))),
                (f"seller:{participants.group(2)}", int(seller_total.group(1))),
            )
            for key, total in entries:
                previous = previous_totals.get(key)
                recovered[key] = recovered.get(key, 0) + (
                    total if previous is None or total < previous else total - previous
                )
                previous_totals[key] = total

    if not recognized_messages:
        return 0, 0, None

    reputation = await load_reputation()
    for key, count in recovered.items():
        reputation[key] = max(int(reputation.get(key, 0)), count)
    await save_reputation(reputation)
    return recognized_messages, len(recovered), reputation

class GiveawayView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        
    @discord.ui.button(label="Participar", style=discord.ButtonStyle.primary, custom_id="giveaway_participate")
    async def participate(self, interaction: discord.Interaction, button: discord.ui.Button):
        message_id = interaction.message.id
        giveaways = load_giveaways()
        giveaway = next((g for g in giveaways if g["message_id"] == message_id), None)
        if not giveaway:
            await interaction.response.send_message("Este sorteo no existe o no está registrado.", ephemeral=True)
            return
            
        if giveaway.get("ended", False):
            await interaction.response.send_message("Este sorteo ya ha finalizado.", ephemeral=True)
            return
            
        user_id = interaction.user.id
        if user_id in giveaway["participants"]:
            giveaway["participants"].remove(user_id)
            save_giveaways(giveaways)
            
            embed = interaction.message.embeds[0]
            embed.description = f"Pulsa el botón de abajo para participar.\n\n**Premio:** {giveaway['prize']}\n**Ganadores:** {giveaway['winners_count']}\n**Participantes:** {len(giveaway['participants'])}\n**Finaliza:** <t:{int(giveaway['end_time'])}:R>"
            await interaction.message.edit(embed=embed)
            await interaction.response.send_message("Has salido del sorteo.", ephemeral=True)
        else:
            giveaway["participants"].append(user_id)
            save_giveaways(giveaways)
            
            embed = interaction.message.embeds[0]
            embed.description = f"Pulsa el botón de abajo para participar.\n\n**Premio:** {giveaway['prize']}\n**Ganadores:** {giveaway['winners_count']}\n**Participantes:** {len(giveaway['participants'])}\n**Finaliza:** <t:{int(giveaway['end_time'])}:R>"
            await interaction.message.edit(embed=embed)
            await interaction.response.send_message("¡Te has registrado en el sorteo con éxito!", ephemeral=True)

    @discord.ui.button(
        label="PARTICIPANTES",
        style=discord.ButtonStyle.secondary,
        emoji="👥",
        custom_id="giveaway_participants",
    )
    async def participants(self, interaction: discord.Interaction, button: discord.ui.Button):
        giveaways = load_giveaways()
        giveaway = next((g for g in giveaways if g["message_id"] == interaction.message.id), None)
        if giveaway is None:
            await interaction.response.send_message(
                "Este sorteo no existe o no está registrado.",
                ephemeral=True,
            )
            return

        if (
            interaction.guild is None
            or (
                giveaway.get("creator_id") != interaction.user.id
                and not can_manage_drop(interaction.user)
            )
        ):
            await interaction.response.send_message(
                "Solo quien creó el sorteo o el Staff autorizado puede ver los participantes.",
                ephemeral=True,
            )
            return

        participant_ids = giveaway.get("participants", [])
        if not participant_ids:
            await interaction.response.send_message(
                "Todavía no hay participantes.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        batches = [
            participant_ids[index:index + 50]
            for index in range(0, len(participant_ids), 50)
        ]
        for index, batch in enumerate(batches, start=1):
            participants = "\n".join(f"• <@{user_id}>" for user_id in batch)
            header = f"👥 **Participantes ({len(participant_ids)})**"
            if len(batches) > 1:
                header += f" — página {index}/{len(batches)}"
            await interaction.followup.send(
                f"{header}\n{participants}",
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )

async def end_giveaway(message_id: int):
    giveaways = load_giveaways()
    giveaway = next((g for g in giveaways if g["message_id"] == message_id), None)
    if not giveaway or giveaway.get("ended", False):
        return
        
    giveaway["ended"] = True
    save_giveaways(giveaways)
    
    try:
        guild = bot.get_guild(giveaway["guild_id"])
        if not guild:
            guild = await bot.fetch_guild(giveaway["guild_id"])
        channel = guild.get_channel(giveaway["channel_id"])
        if not channel:
            channel = await bot.fetch_channel(giveaway["channel_id"])
        message = await channel.fetch_message(message_id)
    except Exception as e:
        logger.error(f"Error recuperando mensaje del sorteo {message_id}: {e}")
        return
        
    participants = giveaway["participants"]
    winners_count = giveaway["winners_count"]
    prize = giveaway["prize"]
    
    if not participants:
        embed = message.embeds[0]
        embed.description = f"**Premio:** {prize}\n**Ganadores:** Ninguno (no hubo participantes)\n\nEl sorteo ha finalizado."
        embed.color=config.COLOR_EMBED
        await message.edit(embed=embed, view=None)
        await channel.send(f"El sorteo por **{prize}** ha terminado sin participantes.")
        return
        
    actual_winners_count = min(len(participants), winners_count)
    
    import random
    winners_ids = random.sample(participants, actual_winners_count)
    winners_mentions = ", ".join([f"<@{uid}>" for uid in winners_ids])
    
    embed = message.embeds[0]
    embed.description = f"**Premio:** {prize}\n**Ganadores:** {winners_mentions}\n**Participantes:** {len(participants)}\n\nEl sorteo ha finalizado."
    embed.color=config.COLOR_EMBED
    await message.edit(embed=embed, view=None)
    ticket_channel = bot.get_channel(config.TICKET_OPEN_CHANNEL_ID)
    ticket_mention = (
        ticket_channel.mention
        if ticket_channel is not None
        else f"<#{config.TICKET_OPEN_CHANNEL_ID}>"
    )
    await channel.send(
        f"🎉 ¡Felicidades {winners_mentions}! Ganaste **{prize}**. "
        f"Abre un ticket en {ticket_mention} para reclamar tu premio.",
        allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False),
    )

async def check_giveaways_loop():
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            current_time = discord.utils.utcnow().timestamp()
            giveaways = load_giveaways()
            for giveaway in giveaways:
                if not giveaway.get("ended", False) and current_time >= giveaway["end_time"]:
                    await end_giveaway(giveaway["message_id"])
            drops = await list_active_drops()
            for drop in drops:
                if current_time >= drop["end_time"]:
                    await finish_drop_record(drop["message_id"])
            for drop in await list_pending_drop_results():
                try:
                    await publish_drop_result(drop)
                except Exception as error:
                    logger.exception(f"No pude publicar el resultado del Drop {drop['message_id']}: {error}")
        except Exception as e:
            logger.error(f"Error en el bucle de sorteos: {e}")
        await asyncio.sleep(10)


class DropView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="PARTICIPAR",
        style=discord.ButtonStyle.success,
        emoji="🎉",
        custom_id="nexus_drop_participate",
        row=0,
    )
    async def participate(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        try:
            status, drop = await add_drop_participant(interaction.message.id, interaction.user.id)
            if status == "missing":
                await interaction.followup.send("Este Drop ya no está registrado.", ephemeral=True)
                return
            if status == "ended":
                await interaction.followup.send("Este Drop ya finalizó.", ephemeral=True)
                if not drop["ended"]:
                    finish_status, finished_drop = await finish_drop_record(interaction.message.id)
                    if finish_status == "finished":
                        await publish_drop_result(finished_drop)
                return
            if status == "already_joined":
                await interaction.followup.send("Ya estás participando en este Drop.", ephemeral=True)
                return

            await interaction.message.edit(
                embed=build_drop_embed(drop),
                view=self,
            )
            await interaction.followup.send("¡Ya estás participando en el Drop!", ephemeral=True)
        except Exception as error:
            logger.exception(f"Error registrando participante en Drop {interaction.message.id}: {error}")
            await interaction.followup.send(
                "No pude registrar tu participación. Inténtalo de nuevo en un momento.",
                ephemeral=True,
            )

    @discord.ui.button(
        label="FINALIZAR",
        style=discord.ButtonStyle.secondary,
        emoji="🔒",
        custom_id="nexus_drop_finish",
        row=1,
    )
    async def finish(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.guild is None or not can_manage_drop(interaction.user):
            await interaction.response.send_message(
                "❌ Solo el dueño o el Staff autorizado puede finalizar este Drop.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        try:
            status, drop = await finish_drop_record(interaction.message.id)
            if status == "missing":
                await interaction.followup.send("Este Drop ya no está registrado.", ephemeral=True)
                return
            if status == "ended":
                await interaction.followup.send("Este Drop ya había finalizado.", ephemeral=True)
                return
            await publish_drop_result(drop)
            await interaction.followup.send("✅ Drop finalizado.", ephemeral=True)
        except Exception as error:
            logger.exception(f"Error finalizando Drop {interaction.message.id}: {error}")
            await interaction.followup.send(
                "El Drop no pudo finalizarse correctamente. Revisa los logs del bot.",
                ephemeral=True,
            )

    @discord.ui.button(
        label="PARTICIPANTES",
        style=discord.ButtonStyle.secondary,
        emoji="👥",
        custom_id="nexus_drop_participants",
        row=1,
    )
    async def participants(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.guild is None:
            await interaction.response.send_message(
                "Este botón solo funciona dentro del servidor.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        try:
            drop = await get_drop_record(interaction.message.id)
            if drop is None:
                await interaction.followup.send("Este Drop ya no está registrado.", ephemeral=True)
                return
            if not can_view_drop_participants(drop, interaction.user):
                await interaction.followup.send(
                    "❌ Solo quien creó el Drop o el Staff autorizado puede ver los participantes.",
                    ephemeral=True,
                )
                return

            participant_ids = drop["participants"]
            if not participant_ids:
                await interaction.followup.send("Todavía no hay participantes.", ephemeral=True)
                return

            batches = [
                participant_ids[index:index + 50]
                for index in range(0, len(participant_ids), 50)
            ]
            for index, batch in enumerate(batches, start=1):
                participants = "\n".join(f"• <@{user_id}>" for user_id in batch)
                header = f"👥 **Participantes ({len(participant_ids)})**"
                if len(batches) > 1:
                    header += f" — página {index}/{len(batches)}"
                await interaction.followup.send(
                    f"{header}\n{participants}",
                    ephemeral=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
        except Exception as error:
            logger.exception(f"Error mostrando participantes del Drop {interaction.message.id}: {error}")
            await interaction.followup.send(
                "No pude cargar la lista de participantes.",
                ephemeral=True,
            )


class TicketControlView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        # Buscar emojis personalizados
        logo_emoji = None
        close_emoji = None
        for e in bot.emojis:
            if e.name.lower() == "logo":
                logo_emoji = e
            elif e.name == "13":
                close_emoji = e
        self.claim_ticket.emoji = logo_emoji
        self.close_ticket.emoji = close_emoji

    @discord.ui.button(label="Reclamar Ticket", style=discord.ButtonStyle.primary, custom_id="ticket_claim")
    async def claim_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        # Solo staff puede reclamar
        staff_role = interaction.guild.get_role(config.SUPPORT_ROLE_ID) if config.SUPPORT_ROLE_ID else None
        admin_role = interaction.guild.get_role(config.ADMIN_ROLE_ID) if config.ADMIN_ROLE_ID else None
        co_admin_role = get_co_admin_role(interaction.guild)
        is_staff = (
            (staff_role and staff_role in interaction.user.roles)
            or (admin_role and admin_role in interaction.user.roles)
            or (co_admin_role and co_admin_role in interaction.user.roles)
            or interaction.user.guild_permissions.administrator
            or interaction.user.id == interaction.guild.owner_id
        )
        if not is_staff:
            await interaction.response.send_message("❌ Solo el staff puede reclamar tickets.", ephemeral=True)
            return
        button.disabled = True
        button.label = f"Reclamado por {interaction.user.display_name}"
        button.style = discord.ButtonStyle.secondary
        await interaction.response.edit_message(view=self)
        await interaction.channel.send(f"✅ {interaction.user.mention} ha reclamado este ticket y te atenderá.")

    @discord.ui.button(label="Cerrar Ticket", style=discord.ButtonStyle.primary, custom_id="ticket_close")
    async def close_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        allowed_role_names = {"founder", "creator", "admin", "bots", "staff"}
        user_role_names = {
            re.sub(r"[^a-z0-9]", "", role.name.lower())
            for role in interaction.user.roles
        }
        can_close_ticket = (
            interaction.user.id == interaction.guild.owner_id
            or interaction.user.guild_permissions.administrator
            or any(
                allowed_name in role_name
                for role_name in user_role_names
                for allowed_name in allowed_role_names
            )
        )
        if not can_close_ticket:
            await interaction.response.send_message("❌ Solo Owner, Founder, Creator, Admin, Bots o Staff puede cerrar tickets.", ephemeral=True)
            return
        await interaction.response.send_message("🔒 El ticket se cerrará y este canal se eliminará en 5 segundos...")
        # Embed de cierre
        close_embed = discord.Embed(
            title="Ticket Cerrado | Nexus Store",
            description=(
                f"**Este ticket ha sido cerrado por {interaction.user.mention}.**\n\n"
                f"Gracias por contactar con el equipo de Nexus Store.\n"
                f"Si necesitas ayuda nuevamente, no dudes en abrir un nuevo ticket.\n\n"
                f"*Nexus Store — Manteniendo la comunidad segura y organizada.*"
            ),
            color=config.COLOR_EMBED
        )
        close_embed.set_footer(text="NexusStore © Todos los derechos reservados")
        close_embed.timestamp = discord.utils.utcnow()
        await interaction.channel.send(embed=close_embed)
        await asyncio.sleep(5)
        try:
            await interaction.channel.delete()
        except Exception as e:
            await interaction.followup.send(f"Error al eliminar el canal: {e}", ephemeral=True)

def _get_next_ticket_channel_name(guild, base_name: str) -> str:
    existing_names = {
        channel.name.lower()
        for channel in guild.text_channels
        if channel.category and channel.category.name.upper() == "TICKETS"
    }

    if base_name.lower() not in existing_names:
        return base_name

    number = 2
    while True:
        candidate = f"{base_name}-{number}"
        if candidate.lower() not in existing_names:
            return candidate
        number += 1

async def _create_ticket_channel(
    interaction: discord.Interaction,
    category_key: str,
    account_name: Optional[str] = None,
    account_price: Optional[str] = None,
):
    await interaction.response.defer(ephemeral=True)

    guild = interaction.guild
    category_name = "TICKETS"
    category = discord.utils.get(guild.categories, name=category_name)
    if not category:
        try:
            category = await guild.create_category(category_name)
        except discord.Forbidden:
            category = None

    # Un solo ticket abierto por persona
    if category:
        owner_marker = f"ticket_owner_id:{interaction.user.id}"
        for existing_channel in category.text_channels:
            if existing_channel.topic and owner_marker in existing_channel.topic:
                await interaction.followup.send(
                    f"⚠️ Ya tienes un ticket abierto en {existing_channel.mention}. Ciérralo antes de abrir otro.",
                    ephemeral=True
                )
                return

    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        interaction.user: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, manage_channels=True)
    }

    support_role = None
    if config.SUPPORT_ROLE_ID:
        support_role = guild.get_role(config.SUPPORT_ROLE_ID)
        if support_role:
            overwrites[support_role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)
    admin_role = guild.get_role(config.ADMIN_ROLE_ID) if config.ADMIN_ROLE_ID else None
    if admin_role:
        overwrites[admin_role] = discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            read_message_history=True,
        )
    co_admin_role = get_co_admin_role(guild)
    if co_admin_role:
        overwrites[co_admin_role] = discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            read_message_history=True,
        )

    prefix_map = {
        "comprar_cuenta": "Comprar",
        "reclamar_drop": "Reclamar",
        "dudas": "Soporte",
        "partners": "Partner",
        "otra_consulta": "Otro"
    }
    prefix = prefix_map.get(category_key, "Ticket")

    raw_name_parts = interaction.user.display_name.strip().split()
    sanitized_name = re.sub(r"[^A-Za-z0-9]", "", raw_name_parts[0]) if raw_name_parts else ""
    sanitized_name = sanitized_name.capitalize() if sanitized_name else "Usuario"

    base_channel_name = f"{prefix}-{sanitized_name}"
    channel_name = _get_next_ticket_channel_name(guild, base_channel_name)

    ticket_topic = (
        f"Ticket de {interaction.user.name} - Tipo: {category_key} "
        f"- ticket_owner_id:{interaction.user.id}"
    )
    if category_key == "comprar_cuenta" and account_name:
        ticket_topic += f" - Cuenta: {account_name} - Precio: {account_price or 'No indicado'}"

    try:
        ticket_channel = await guild.create_text_channel(
            name=channel_name,
            category=category,
            overwrites=overwrites,
            topic=ticket_topic[:1024],
        )
    except Exception as e:
        await interaction.followup.send(f"No se pudo crear el canal de ticket: {e}", ephemeral=True)
        return

    ticket_messages = {
        "reclamar_drop": (
            "🔴 **NEXUS STOCK — DROP**\n\n"
            f"> 👤 **{interaction.user.mention}** viene a reclamar su **drop**.\n"
            "🎁 Por favor, espera a que un miembro del Staff atienda tu ticket.\n\n"
            "📌 Ten preparado cualquier información necesaria para verificar tu reclamo.\n\n"
            "**Nexus Stock — Ticket System**"
        ),
        "comprar_cuenta": (
            "🔴 **NEXUS STOCK — COMPRA**\n\n"
            f"> 👤 **{interaction.user.mention}** ha abierto un ticket relacionado con una **compra**.\n"
            "🛒 Un miembro del Staff revisará tu solicitud lo antes posible.\n\n"
            "📌 Mantén toda la información relacionada con tu compra dentro del ticket.\n\n"
            "**Nexus Stock — Ticket System**"
        ),
        "dudas": (
            "🔴 **NEXUS STOCK — SOPORTE**\n\n"
            f"> 🔧 **{interaction.user.mention}** viene a solicitar **soporte**.\n"
            "📌 **Información**\n"
            "Explica detalladamente el problema que estás teniendo para que un miembro del Staff pueda ayudarte.\n\n"
            "⏳ **Estado:** Esperando atención del Staff.\n\n"
            "⚠️ Evita hacer spam o mencionar repetidamente al Staff. Serás atendido cuando esté disponible.\n\n"
            "**Nexus Stock — Ticket System**"
        ),
        "otra_consulta": (
            "🔴 **NEXUS STOCK — OTRO**\n\n"
            f"> 📩 **{interaction.user.mention}** ha abierto un ticket para una **consulta o asunto diferente**.\n"
            "📌 **Información**\n"
            "Explica claramente el motivo de tu ticket para que un miembro del Staff pueda ayudarte.\n\n"
            "⏳ **Estado:** Esperando atención del Staff.\n\n"
            "⚠️ Evita abrir tickets innecesarios o hacer spam.\n\n"
            "**Nexus Stock — Ticket System**"
        )
    }
    if category_key == "comprar_cuenta" and account_name:
        ticket_messages["comprar_cuenta"] = (
            "🔴 **NEXUS STOCK — COMPRA**\n\n"
            f"> 👤 **{interaction.user.mention}** quiere comprar **{account_name}**.\n"
            f"💰 **Precio publicado:** {account_price or 'No indicado'}\n\n"
            "Un miembro del Staff atenderá la compra dentro de este ticket.\n"
            "Abrir el ticket no completa ni confirma ningún pago.\n\n"
            "**Nexus Stock — Ticket System**"
        )
    embed = discord.Embed(
        description=ticket_messages.get(category_key, ticket_messages["otra_consulta"]),
        color=config.COLOR_EMBED
    )
    embed.set_thumbnail(url=interaction.user.display_avatar.url)
    embed.set_footer(text="NexusStore © Todos los derechos reservados")
    embed.timestamp = discord.utils.utcnow()

    view = TicketControlView()
    await ticket_channel.send(embed=embed, view=view)

    mention_str = interaction.user.mention
    if support_role:
        mention_str += f" {support_role.mention}"
    await ticket_channel.send(f"{mention_str} Nuevo ticket creado.")

    await interaction.followup.send(f"Tu ticket ha sido creado en {ticket_channel.mention}", ephemeral=True)

def get_custom_emoji(name: str, fallback: str):
    for emoji in bot.emojis:
        if emoji.name and emoji.name.lower() == name.lower():
            return emoji
    return fallback

@bot.tree.command(name="paymethods", description="Muestra los métodos de pago disponibles")
@has_admin_role()
async def paymethods(interaction: discord.Interaction):
    """Envía los métodos de pago con emojis personalizados y texto configurable."""
    emoji_paypal = get_custom_emoji("paypal", "💰")
    emoji_bank = get_custom_emoji("bank", "🪙")
    emoji_ltc = get_custom_emoji("ltc", "🏦")
    emoji_bitcoin = get_custom_emoji("bitcoin", "🏦")

    message_text = config.PAY_METHODS_MESSAGE.format(
        paypal=emoji_paypal,
        bank=emoji_bank,
        ltc=emoji_ltc,
        bitcoin=emoji_bitcoin,
    )

    embed = discord.Embed(
        title=config.PAY_METHODS_TITLE,
        description=message_text,
        color=config.COLOR_EMBED
    )
    embed.set_footer(text="NexusStore © Todos los derechos reservados")
    embed.timestamp = discord.utils.utcnow()

    await interaction.response.send_message(embed=embed)

class TicketDropdown(discord.ui.Select):
    def __init__(self):
        def get_emoji(name, fallback):
            for e in bot.emojis:
                if e.name.lower() == name.lower():
                    return e
            return fallback

        emoji_compras = get_emoji("moneyspreead", "💰")
        emoji_drop = get_emoji("drop", "🎁")
        emoji_dudas = get_emoji("support", "❓")
        emoji_partners = get_emoji("partners", "🤝")

        options = [
            discord.SelectOption(
                label="COMPRAR UNA CUENTA",
                description="Abre un ticket para comprar una cuenta.",
                value="comprar_cuenta",
                emoji=emoji_compras
            ),
            discord.SelectOption(
                label="RECLAMAR UN DROP",
                description="Abre un ticket para reclamar un drop.",
                value="reclamar_drop",
                emoji=emoji_drop
            ),
            discord.SelectOption(
                label="DUDAS O PREGUNTAS",
                description="Abre un ticket si tienes dudas o preguntas.",
                value="dudas",
                emoji=emoji_dudas
            ),
            discord.SelectOption(
                label="PARTNERS",
                description="Abre un ticket para hablar de partnerships.",
                value="partners",
                emoji=emoji_partners
            )
        ]
        super().__init__(
            placeholder="Selecciona una opción...",
            min_values=1,
            max_values=1,
            options=options,
            custom_id="ticket_department_select"
        )

    async def callback(self, interaction: discord.Interaction):
        value = self.values[0]
        await _create_ticket_channel(interaction, value)

class TicketDropdownView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(TicketDropdown())

class TicketPanelSelect(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(
                label="COMPRAR CUENTA",
                description="Abrir un ticket para comprar una cuenta.",
                value="comprar_cuenta",
                emoji="🛒"
            ),
            discord.SelectOption(
                label="DUDAS O PREGUNTAS",
                description="Solicitar soporte o resolver una duda.",
                value="dudas",
                emoji="❓"
            ),
            discord.SelectOption(
                label="RECLAMAR UN DROP",
                description="Abrir un ticket para reclamar un drop.",
                value="reclamar_drop",
                emoji="🎁"
            ),
            discord.SelectOption(
                label="OTRO",
                description="Otra consulta o asunto diferente.",
                value="otra_consulta",
                emoji="🛠️"
            )
        ]
        super().__init__(
            placeholder="Selecciona el motivo de tu ticket...",
            min_values=1,
            max_values=1,
            options=options,
            custom_id="ticket_panel_select"
        )

    async def callback(self, interaction: discord.Interaction):
        await _create_ticket_channel(interaction, self.values[0])

class TicketPanelSelectView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(TicketPanelSelect())

class TicketOpenView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(TicketPanelSelect())

def _wrap_account_text(draw, text, font, max_width):
    lines = []
    for paragraph in str(text).splitlines() or [""]:
        if not paragraph:
            lines.append("")
            continue
        line = ""
        for word in paragraph.split():
            chunks = []
            while draw.textlength(word, font=font) > max_width:
                split_at = 1
                while split_at < len(word) and draw.textlength(word[:split_at + 1], font=font) <= max_width:
                    split_at += 1
                chunks.append(word[:split_at])
                word = word[split_at:]
            chunks.append(word)
            for chunk in chunks:
                candidate = f"{line} {chunk}".strip()
                if line and draw.textlength(candidate, font=font) > max_width:
                    lines.append(line)
                    line = chunk
                else:
                    line = candidate
        if line:
            lines.append(line)
    return lines or [""]


def _draw_account_card(draw, x, y, width, label, value, label_font, value_font):
    horizontal_padding = 36
    vertical_padding = 28
    label_height = 44
    value_line_height = 56
    lines = _wrap_account_text(
        draw,
        value,
        value_font,
        width - horizontal_padding * 2,
    )
    height = (
        vertical_padding * 2
        + label_height
        + len(lines) * value_line_height
    )
    draw.rounded_rectangle(
        (x, y, x + width, y + height),
        radius=14,
        fill=(15, 15, 19),
        outline=(195, 22, 36),
        width=3,
    )
    draw.text(
        (x + horizontal_padding, y + vertical_padding),
        label.upper(),
        fill=(232, 40, 54),
        font=label_font,
    )
    value_y = y + vertical_padding + label_height
    for line in lines:
        draw.text(
            (x + horizontal_padding, value_y),
            line,
            fill=(245, 245, 248),
            font=value_font,
        )
        value_y += value_line_height
    return height


def build_account_gallery_pages(
    photo_contents,
    title,
    description,
    price,
    delivery_method,
    guarantee,
    guarantee_duration,
):
    images = []
    for photo_content in photo_contents:
        with Image.open(io.BytesIO(photo_content)) as source:
            images.append(ImageOps.exif_transpose(source).convert("RGB"))

    page_images = []
    width = 2560
    horizontal_margin = 64
    content_width = width - horizontal_margin * 2
    hero_box_height = 1060
    thumbnail_height = 172
    title_font = _survey_font(72, bold=True)
    subtitle_font = _survey_font(40, bold=True)
    card_label_font = _survey_font(32, bold=True)
    card_value_font = _survey_font(42)
    footer_font = _survey_font(32, bold=True)

    for selected_index, selected_image in enumerate(images):
        hero = ImageOps.contain(
            selected_image,
            (content_width - 40, hero_box_height - 40),
            method=Image.Resampling.LANCZOS,
        )
        canvas = Image.new("RGB", (width, 3200), (9, 9, 13))
        draw = ImageDraw.Draw(canvas)

        brand = "NEXUS STOCK"
        brand_width = draw.textlength(brand, font=title_font)
        draw.text(
            ((width - brand_width) / 2, 28),
            brand,
            fill=(245, 245, 248),
            font=title_font,
        )
        subtitle = "¡NUEVA CUENTA DISPONIBLE!"
        subtitle_width = draw.textlength(subtitle, font=subtitle_font)
        draw.text(
            ((width - subtitle_width) / 2, 116),
            subtitle,
            fill=(235, 38, 50),
            font=subtitle_font,
        )

        title_y = 182
        title_height = _draw_account_card(
            draw,
            horizontal_margin,
            title_y,
            content_width,
            "Título de la cuenta",
            title,
            card_label_font,
            card_value_font,
        )
        body_y = title_y + title_height + 32

        hero_x = horizontal_margin
        draw.rounded_rectangle(
            (
                hero_x,
                body_y,
                hero_x + content_width,
                body_y + hero_box_height,
            ),
            radius=20,
            fill=(10, 10, 14),
            outline=(220, 20, 38),
            width=6,
        )
        hero_x_centered = hero_x + (content_width - hero.width) // 2
        hero_y_centered = body_y + (hero_box_height - hero.height) // 2
        canvas.paste(hero, (hero_x_centered, hero_y_centered))

        thumbnail_gap = 20
        thumbnail_width = (
            content_width - thumbnail_gap * (len(images) - 1)
        ) // len(images)
        thumbnails_y = body_y + hero_box_height + 28
        for thumbnail_index, thumbnail_image in enumerate(images):
            thumbnail_x = hero_x + thumbnail_index * (thumbnail_width + thumbnail_gap)
            draw.rounded_rectangle(
                (
                    thumbnail_x,
                    thumbnails_y,
                    thumbnail_x + thumbnail_width,
                    thumbnails_y + thumbnail_height,
                ),
                radius=16,
                fill=(10, 10, 13),
                outline=(235, 28, 42) if thumbnail_index == selected_index else (80, 80, 88),
                width=6 if thumbnail_index == selected_index else 3,
            )
            thumbnail = ImageOps.contain(
                thumbnail_image,
                (thumbnail_width - 28, thumbnail_height - 28),
                method=Image.Resampling.LANCZOS,
            )
            thumbnail_x_centered = thumbnail_x + (thumbnail_width - thumbnail.width) // 2
            thumbnail_y_centered = thumbnails_y + (thumbnail_height - thumbnail.height) // 2
            canvas.paste(thumbnail, (thumbnail_x_centered, thumbnail_y_centered))

        description_y = thumbnails_y + thumbnail_height + 32
        description_height = _draw_account_card(
            draw,
            horizontal_margin,
            description_y,
            content_width,
            "Descripción",
            description,
            card_label_font,
            card_value_font,
        )
        account_details = [
            ("Precio", price),
            ("Método de entrega", delivery_method),
            (
                "Garantía",
                f"Duración: {guarantee_duration}" if guarantee else "No",
            ),
        ]
        detail_gap = 24
        detail_width = (content_width - detail_gap * (len(account_details) - 1)) // len(account_details)
        details_y = description_y + description_height + 24
        detail_heights = []
        for detail_index, (label, value) in enumerate(account_details):
            detail_x = horizontal_margin + detail_index * (detail_width + detail_gap)
            detail_heights.append(_draw_account_card(
                draw,
                detail_x,
                details_y,
                detail_width,
                label,
                value,
                card_label_font,
                card_value_font,
            ))

        footer_text = "NEXUS STOCK • CALIDAD Y CONFIANZA"
        footer_width = draw.textlength(footer_text, font=footer_font)
        content_bottom = details_y + max(detail_heights)
        footer_y = content_bottom + 48
        draw.line(
            (horizontal_margin, footer_y, (width - footer_width) / 2 - 20, footer_y),
            fill=(205, 24, 38),
            width=3,
        )
        draw.line(
            ((width + footer_width) / 2 + 20, footer_y, width - horizontal_margin, footer_y),
            fill=(205, 24, 38),
            width=3,
        )
        draw.text(
            ((width - footer_width) / 2, footer_y - 12),
            footer_text,
            fill=(235, 235, 239),
            font=footer_font,
        )
        height = footer_y + 64

        draw.rectangle(
            (10, 10, width - 11, height - 11),
            outline=(190, 18, 30),
            width=4,
        )
        output = io.BytesIO()
        canvas.crop((0, 0, width, height)).save(
            output,
            format="JPEG",
            quality=88,
            optimize=True,
        )
        page_images.append(output.getvalue())

    return page_images


class AccountListingView(discord.ui.View):
    def __init__(self, page=0, total=1):
        super().__init__(timeout=None)
        self.page_button.label = f"{page + 1} / {total}"
        self.previous_button.disabled = total <= 1
        self.next_button.disabled = total <= 1

    async def change_photo(self, interaction: discord.Interaction, step: int):
        current_page = 0
        for row in interaction.message.components:
            for component in row.children:
                if component.custom_id == "account_listing_page":
                    match = re.fullmatch(r"(\d+)\s*/\s*(\d+)", component.label or "")
                    if match:
                        current_page = int(match.group(1)) - 1
                    break

        try:
            page_images = await load_account_listing_pages(interaction.message.id)
        except AccountListingPersistenceError as error:
            logger.exception(
                f"No pude cargar la galería de la cuenta {interaction.message.id}: {error}"
            )
            await interaction.response.send_message(
                "No pude cargar las imágenes de esta publicación. Avísale al staff.",
                ephemeral=True,
            )
            return

        if page_images:
            next_page = (current_page + step) % len(page_images)
            image_extension = os.path.splitext(photos[next_page].filename)[1] or ".jpg"
            filename = f"account-page-{next_page + 1}{image_extension}"
            embed = interaction.message.embeds[0].copy()
            embed.set_image(url=f"attachment://{filename}")
            await interaction.response.edit_message(
                embed=embed,
                attachments=[
                    discord.File(
                        io.BytesIO(page_images[next_page]),
                        filename=filename,
                    )
                ],
                view=AccountListingView(page=next_page, total=len(page_images)),
            )
            return

        photos = [
            attachment for attachment in interaction.message.attachments
            if attachment.filename.startswith(("account-page-", "account-photo-"))
        ]
        if not photos:
            await interaction.response.send_message(
                "No pude encontrar las fotos de esta publicación.",
                ephemeral=True,
            )
            return

        next_page = (current_page + step) % len(photos)
        try:
            page_image = await photos[next_page].read()
        except discord.HTTPException as error:
            logger.exception(
                f"No pude leer la imagen {next_page + 1} de la publicación antigua "
                f"{interaction.message.id}: {error}"
            )
            await interaction.response.send_message(
                "No pude leer esa imagen. Avísale al staff.",
                ephemeral=True,
            )
            return

        filename = f"account-page-{next_page + 1}.jpg"
        embed = interaction.message.embeds[0].copy()
        embed.set_image(url=f"attachment://{filename}")
        await interaction.response.edit_message(
            embed=embed,
            attachments=[
                discord.File(
                    io.BytesIO(page_image),
                    filename=filename,
                )
            ],
            view=AccountListingView(page=next_page, total=len(photos)),
        )

    @discord.ui.button(
        label="◀",
        style=discord.ButtonStyle.secondary,
        custom_id="account_listing_previous",
        row=0,
    )
    async def previous_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.change_photo(interaction, -1)

    @discord.ui.button(
        label="1 / 1",
        style=discord.ButtonStyle.secondary,
        custom_id="account_listing_page",
        disabled=True,
        row=0,
    )
    async def page_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        return

    @discord.ui.button(
        label="▶",
        style=discord.ButtonStyle.secondary,
        custom_id="account_listing_next",
        row=0,
    )
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.change_photo(interaction, 1)

    @discord.ui.button(
        label="🛒 Comprar Cuenta",
        style=discord.ButtonStyle.danger,
        custom_id="account_listing_purchase",
        row=0,
    )
    async def purchase_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        try:
            account = await load_account_listing(interaction.message.id)
        except AccountListingPersistenceError as error:
            logger.exception(f"No pude cargar los datos de la cuenta {interaction.message.id}: {error}")
            await interaction.response.send_message(
                "No pude cargar los datos de esta cuenta. Avísale al staff.",
                ephemeral=True,
            )
            return

        if account is None and interaction.message.embeds:
            listing_embed = interaction.message.embeds[0]
            legacy_price = next(
                (
                    field.value
                    for field in listing_embed.fields
                    if field.name == "💰 Precio"
                ),
                None,
            )
            if listing_embed.title and legacy_price:
                account = {
                    "title": listing_embed.title,
                    "price": legacy_price,
                }

        if account is None or not account.get("title") or not account.get("price"):
            await interaction.response.send_message(
                "No encontré los datos de esta publicación. Avísale al staff.",
                ephemeral=True,
            )
            return

        await _create_ticket_channel(
            interaction,
            "comprar_cuenta",
            account_name=account["title"],
            account_price=account["price"],
        )


class AccountPublishPreviewView(discord.ui.View):
    def __init__(self, publisher_id, target_channel, embed, page_images, listing_data):
        super().__init__(timeout=300)
        self.publisher_id = publisher_id
        self.target_channel = target_channel
        self.embed = embed
        self.page_images = page_images
        self.listing_data = listing_data

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.publisher_id:
            return True
        await interaction.response.send_message(
            "Solo quien preparó esta publicación puede confirmarla o cancelarla.",
            ephemeral=True,
        )
        return False

    @discord.ui.button(label="Publicar en el canal", style=discord.ButtonStyle.danger, row=0)
    async def publish_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        first_page_file = discord.File(
            io.BytesIO(self.page_images[0]),
            filename="account-page-1.jpg",
        )
        listing_embed = self.embed.copy()
        listing_embed.set_image(url="attachment://account-page-1.jpg")
        try:
            listing = await self.target_channel.send(
                embed=listing_embed,
                file=first_page_file,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException as error:
            logger.exception(f"No pude publicar la cuenta en #{self.target_channel.name}: {error}")
            await interaction.followup.send(
                "No pude publicar la cuenta. Revisa los permisos del canal y vuelve a intentarlo.",
                ephemeral=True,
            )
            return

        record = dict(self.listing_data)
        record["message_id"] = listing.id
        try:
            await save_account_listing(record, self.page_images)
        except AccountListingPersistenceError as error:
            logger.exception(f"No pude guardar los datos de la cuenta {listing.id}: {error}")
            try:
                await listing.delete(reason="No se pudo guardar la publicación de cuenta")
            except discord.HTTPException as delete_error:
                logger.exception(
                    f"No pude borrar la publicación incompleta {listing.id}: {delete_error}"
                )
                await interaction.followup.send(
                    "No pude guardar los datos y tampoco retirar el anuncio incompleto. "
                    "Avísale al staff para quitarlo.",
                    ephemeral=True,
                )
                return
            await interaction.followup.send(
                "No se guardaron los datos de la cuenta; no publiqué el anuncio.",
                ephemeral=True,
            )
            return

        try:
            await listing.edit(view=AccountListingView(total=len(self.page_images)))
        except discord.HTTPException as error:
            logger.exception(f"No pude activar los controles de la cuenta {listing.id}: {error}")
            await interaction.followup.send(
                "La cuenta se publicó, pero no pude activar la galería y el botón de compra. "
                "Avísale al staff antes de volver a publicarla.",
                ephemeral=True,
            )
            return

        await interaction.edit_original_response(
            content=f"✅ Cuenta publicada en {self.target_channel.mention}: {listing.jump_url}",
            embed=None,
            attachments=[],
            view=None,
        )

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.secondary, row=0)
    async def cancel_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(
            content="Publicación cancelada. No se envió nada al canal.",
            embed=None,
            attachments=[],
            view=None,
        )

async def sync_co_admin_ticket_access(guild):
    role = get_co_admin_role(guild)
    category = discord.utils.get(guild.categories, name="TICKETS")
    if not role or not category:
        return

    for channel in category.text_channels:
        current = channel.overwrites_for(role)
        if (
            current.view_channel is True
            and current.send_messages is True
            and current.read_message_history is True
        ):
            continue
        overwrites = channel.overwrites
        overwrites[role] = discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            read_message_history=True,
        )
        try:
            await channel.edit(
                overwrites=overwrites,
                reason="Acceso al rol Admin limitado",
            )
        except discord.Forbidden:
            logger.error(f"No pude dar acceso al rol Admin al ticket #{channel.name}")
        except discord.HTTPException as error:
            logger.error(f"Error actualizando permisos de #{channel.name}: {error}")

@bot.event
async def on_ready():
    print(f'Bot conectado como {bot.user}')
    print(f'ID del Bot: {bot.user.id}')
    print('------')
    # Registrar vistas persistentes antes de hacer llamadas de sincronización.
    bot.add_view(GiveawayView())
    bot.add_view(DropView())
    bot.add_view(TicketDropdownView())
    bot.add_view(TicketOpenView())
    bot.add_view(TicketControlView())
    bot.add_view(AccountListingView())

    await bot.tree.sync()
    print("Comandos slash sincronizados")
    for guild in bot.guilds:
        bot.tree.copy_global_to(guild=guild)
        await bot.tree.sync(guild=guild)
        print(f"Comandos slash sincronizados para: {guild.name}")
        await sync_co_admin_ticket_access(guild)
    
    # Conectar a canal de voz si está configurado
    if config.VOICE_CHANNEL_ID is not None:
        await connect_to_voice_channel()
    
    # Iniciar sistema de versículos diarios
    if config.VERSE_ENABLED:
        bot.loop.create_task(schedule_daily_verse())
    
    # Iniciar limpieza periódica de sets duplicados
    bot.loop.create_task(cleanup_duplicate_sets())
    
    await restore_active_survey_views()
    survey_task = getattr(bot, "_survey_task", None)
    if survey_task is None or survey_task.done():
        bot._survey_task = bot.loop.create_task(check_surveys_loop())
    
    # Iniciar el bucle de verificación de sorteos
    bot.loop.create_task(check_giveaways_loop())
    if config.TICKET_INACTIVITY_ENABLED:
        bot.loop.create_task(ticket_inactivity_loop())

async def safe_disconnect_voice_client(guild) -> bool:
    """Desconexión segura del cliente de voz con cleanup completo y sin errores"""
    try:
        if guild.voice_client:
            # Desconexión silenciosa sin logging
            try:
                await asyncio.wait_for(guild.voice_client.disconnect(), timeout=3.0)
            except:
                # Silenciosamente forzar desconexión si hay cualquier error
                try:
                    guild.voice_client.stop()
                    await guild.voice_client.disconnect(force=True)
                except:
                    pass
            
            # Esperar un momento para limpieza
            await asyncio.sleep(0.5)
            return True
        return False
    except:
        # Capturar y silenciar absolutamente todos los errores
        return False

async def connect_to_voice_channel():
    """Conecta el bot al canal de voz configurado con manejo silencioso de errores"""
    if config.VOICE_CHANNEL_ID is None:
        return False
        
    try:
        # Buscar el canal de voz en todos los servidores
        for guild in bot.guilds:
            voice_channel = guild.get_channel(config.VOICE_CHANNEL_ID)
            
            if voice_channel and isinstance(voice_channel, discord.VoiceChannel):
                guild_id = guild.id
                
                # Verificar límite de reintentos por guild
                if guild_id not in bot.voice_reconnect_attempts:
                    bot.voice_reconnect_attempts[guild_id] = 0
                
                if bot.voice_reconnect_attempts[guild_id] >= 10:
                    # Resetear después de una hora
                    if time.time() - bot.last_voice_error.get(guild_id, 0) > 3600:
                        bot.voice_reconnect_attempts[guild_id] = 0
                    else:
                        return False
                
                # Si ya está conectado, verificar si está en el canal correcto
                if guild.voice_client:
                    if guild.voice_client.channel.id == voice_channel.id and guild.voice_client.is_connected():
                        return True
                    else:
                        await safe_disconnect_voice_client(guild)
                        await asyncio.sleep(1)
                
                # Intentar conectar con manejo silencioso de errores
                for attempt in range(3):  # Reducido a 3 intentos para menos errores
                    try:
                        # Limpiar cualquier conexión residual
                        if guild.voice_client:
                            await safe_disconnect_voice_client(guild)
                            await asyncio.sleep(0.5)
                        
                        # Conectar con timeout corto
                        voice_client = await asyncio.wait_for(
                            voice_channel.connect(
                                reconnect=True,
                                self_mute=False,
                                self_deaf=False
                            ),
                            timeout=10.0
                        )
                        
                        # Esperar un momento para estabilizar
                        await asyncio.sleep(2)
                        
                        # Verificación de conexión
                        if voice_client and voice_client.is_connected():
                            # Resetear contador
                            bot.voice_reconnect_attempts[guild_id] = 0
                            
                            # Iniciar mantenimiento silencioso
                            try:
                                bot.loop.create_task(play_silent_audio(voice_client))
                            except:
                                pass  # Silenciar cualquier error en el mantenimiento
                            return True
                        else:
                            if voice_client:
                                await safe_disconnect_voice_client(guild)
                        
                    except Exception:
                        # Capturar absolutamente todos los errores silenciosamente
                        bot.voice_reconnect_attempts[guild_id] += 1
                        bot.last_voice_error[guild_id] = time.time()
                        
                        # Espera exponencial silenciosa
                        if attempt < 2:
                            await asyncio.sleep(3 + (attempt * 2))
                        continue
                
                return False
        
        return False
        
    except Exception:
        # Capturar y silenciar absolutamente todos los errores
        return False

async def play_silent_audio(voice_client):
    """Mantiene la conexión activa con verificación silenciosa y reconexión automática"""
    consecutive_failures = 0
    max_failures = 2  # Reducido para menos errores
    maintenance_active = True
    
    try:
        # Mantenimiento completamente silencioso
        while maintenance_active and voice_client and consecutive_failures < max_failures:
            try:
                # Verificación silenciosa de estado
                if not voice_client or not voice_client.is_connected():
                    consecutive_failures += 1
                    if consecutive_failures < max_failures:
                        await asyncio.sleep(15)
                        continue
                    else:
                        break
                
                # Verificación silenciosa del canal
                if not voice_client.channel:
                    consecutive_failures += 1
                    await asyncio.sleep(10)
                    continue
                
                # Verificación periódica más espaciada
                await asyncio.sleep(30)  # Verificar cada 30 segundos
                
                # Reiniciar contador si está estable
                if consecutive_failures > 0:
                    consecutive_failures = 0
                    
            except Exception:
                # Capturar todos los errores silenciosamente
                consecutive_failures += 1
                if consecutive_failures < max_failures:
                    await asyncio.sleep(20)
                else:
                    break
        
        # Manejo silencioso de fallos
        if consecutive_failures >= max_failures:
            # Desconexión silenciosa
            try:
                if voice_client:
                    guild = voice_client.channel.guild
                    await safe_disconnect_voice_client(guild)
            except:
                pass
            
            # Esperar y reconectar silenciosamente
            await asyncio.sleep(45)
            try:
                bot.loop.create_task(connect_to_voice_channel())
            except:
                pass
            
    except Exception:
        # Capturar y silenciar absolutamente todos los errores críticos
        try:
            if voice_client:
                guild = voice_client.channel.guild
                await safe_disconnect_voice_client(guild)
        except:
            pass
        
        # Esperar y reconectar silenciosamente
        await asyncio.sleep(60)
        try:
            bot.loop.create_task(connect_to_voice_channel())
        except:
            pass

# Sistema de Versículos Diarios
class VerseSource:
    """Clase para manejar diferentes fuentes de versículos"""
    
    @staticmethod
    async def get_daily_verse_from_bible_api() -> Optional[dict]:
        """Obtener versículo diario desde API en español"""
        try:
            async with aiohttp.ClientSession() as session:
                # Usar API que devuelve versículos en español
                url = "https://bible-api.com/es/random"
                async with session.get(url, timeout=10) as response:
                    if response.status == 200:
                        data = await response.json()
                        if data and 'text' in data and 'reference' in data:
                            return {
                                "reference": data['reference'],
                                "text": data['text'],
                                "source": "Bible API Español"
                            }
        except Exception as e:
            logger.error(f"Error obteniendo versículo de Bible API Español: {e}")
        return None
    
    @staticmethod
    async def get_verse_from_elversiculodeldia() -> Optional[dict]:
        """Obtener versículo desde elversiculodeldia.com"""
        try:
            async with aiohttp.ClientSession() as session:
                headers = {
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
                }
                url = "https://www.elversiculodeldia.com/"
                async with session.get(url, headers=headers, timeout=10) as response:
                    if response.status == 200:
                        html = await response.text()
                        # Extraer versículo del HTML (simplificado)
                        import re
                        # Buscar el versículo principal
                        verse_match = re.search(r'<div class="verse-text[^>]*>(.*?)</div>', html, re.DOTALL)
                        ref_match = re.search(r'<div class="verse-reference[^>]*>(.*?)</div>', html, re.DOTALL)
                        
                        if verse_match and ref_match:
                            text = re.sub(r'<[^>]+>', '', verse_match.group(1)).strip()
                            reference = re.sub(r'<[^>]+>', '', ref_match.group(1)).strip()
                            
                            if text and reference:
                                return {
                                    "reference": reference,
                                    "text": text,
                                    "source": "ElVersiculoDelDia.com"
                                }
        except Exception as e:
            logger.error(f"Error obteniendo versículo de ElVersiculoDelDia: {e}")
        return None
    
    @staticmethod
    async def get_random_bible_verse() -> Optional[dict]:
        """Obtener versículo aleatorio desde una lista predefinida en español"""
        verses = [
            {"reference": "Isaías 53:6", "text": "Todos nosotros nos descarriamos como ovejas, cada cual se apartó por su camino; mas Jehová cargó en él el pecado de todos nosotros.", "source": "Isaías"},
            {"reference": "Juan 3:16", "text": "Porque de tal manera amó Dios al mundo, que ha dado a su Hijo unigénito, para que todo aquel que en él cree, no se pierda, mas tenga vida eterna.", "source": "Juan"},
            {"reference": "Filipenses 4:13", "text": "Todo lo puedo en Cristo que me fortalece.", "source": "Filipenses"},
            {"reference": "Romanos 8:28", "text": "Y sabemos que a los que aman a Dios, todas las cosas les ayudan a bien, esto es, a los que conforme a su propósito son llamados.", "source": "Romanos"},
            {"reference": "Proverbios 3:5-6", "text": "Confía en Jehová con todo tu corazón, y no te apoyes en tu propia prudencia. Reconócelo en todos tus caminos, y él enderezará tus veredas.", "source": "Proverbios"},
            {"reference": "Salmos 23:1", "text": "Jehová es mi pastor; nada me faltará.", "source": "Salmos"},
            {"reference": "Mateo 11:28", "text": "Venid a mí todos los que estáis trabajados y cargados, y yo os haré descansar.", "source": "Mateo"},
            {"reference": "Jeremías 29:11", "text": "Porque yo sé los pensamientos que tengo acerca de vosotros, dice Jehová, pensamientos de paz, y no de mal, para daros el fin que esperáis.", "source": "Jeremías"},
            {"reference": "Isaías 41:10", "text": "No temas, porque yo estoy contigo; no desmayes, porque yo soy tu Dios que te esfuerzo; siempre te ayudaré, siempre te sustentaré con la diestra de mi justicia.", "source": "Isaías"},
            {"reference": "Efesios 2:8-9", "text": "Porque por gracia sois salvos por medio de la fe; y esto no de vosotros, pues es don de Dios; no por obras, para que nadie se gloríe.", "source": "Efesios"},
            {"reference": "Gálatas 5:22-23", "text": "Mas el fruto del Espíritu es amor, gozo, paz, paciencia, benignidad, fe, mansedumbre, templanza; contra tales cosas no hay ley.", "source": "Gálatas"},
            {"reference": "1 Corintios 13:4-5", "text": "El amor es sufrido, es benigno; el amor no tiene envidia, el amor no es jactancioso, no se envanece.", "source": "1 Corintios"},
            {"reference": "2 Timoteo 3:16-17", "text": "Toda la Escritura es inspirada por Dios, y útil para enseñar, para redargüir, para corregir, para instruir en justicia.", "source": "2 Timoteo"},
            {"reference": "Josué 1:9", "text": "Mira que te mando que te esfuerces y seas valiente; no temas ni desmayes, porque Jehová tu Dios estará contigo en dondequiera que vayas.", "source": "Josué"},
            {"reference": "Salmos 46:1", "text": "Dios es nuestro refugio y fortaleza, nuestro pronto auxilio en las tribulaciones.", "source": "Salmos"},
            {"reference": "Proverbios 31:30", "text": "Engañosa es la gracia, y vana la hermosura; la mujer que teme a Jehová, ésta será alabada.", "source": "Proverbios"},
            {"reference": "Mateo 6:33", "text": "Mas buscad primeramente el reino de Dios y su justicia, y todas estas cosas os serán añadidas.", "source": "Mateo"},
            {"reference": "Lucas 1:37", "text": "Porque nada hay imposible para Dios.", "source": "Lucas"},
            {"reference": "Hechos 20:35", "text": "En todo he os mostrado que trabajando así, se debe ayudar a los necesitados, y recordar las palabras del Señor Jesús, que dijo: Más bienaventurado es dar que recibir.", "source": "Hechos"},
            {"reference": "Romanos 12:2", "text": "No os conforméis a este siglo, sino transformaos por medio de la renovación de vuestro entendimiento, para que comprobéis cuál sea la buena voluntad de Dios, agradable y perfecta.", "source": "Romanos"},
            {"reference": "1 Pedro 5:7", "text": "echando toda vuestra ansiedad sobre él, porque él tiene cuidado de vosotros.", "source": "1 Pedro"},
            {"reference": "1 Juan 4:8", "text": "El que no ama, no ha conocido a Dios; porque Dios es amor.", "source": "1 Juan"},
            {"reference": "Apocalipsis 21:4", "text": "Enjugará Dios toda lágrima de los ojos de ellos; y ya no habrá muerte, ni habrá más llanto, ni clamor, ni dolor; porque las primeras cosas ya pasaron.", "source": "Apocalipsis"}
        ]
        
        return random.choice(verses)

async def get_daily_verse() -> Optional[dict]:
    """Obtener versículo diario intentando múltiples fuentes"""
    # Intentar diferentes fuentes en orden de preferencia
    sources = [
        VerseSource.get_daily_verse_from_bible_api,
        VerseSource.get_verse_from_elversiculodeldia,
        VerseSource.get_random_bible_verse
    ]
    
    for source_func in sources:
        try:
            verse = await source_func()
            if verse and verse.get("text") and verse.get("reference"):
                logger.info(f"Versículo obtenido desde {verse.get('source', 'Fuente desconocida')}")
                return verse
        except Exception as e:
            logger.warning(f"Error en fuente {source_func.__name__}: {e}")
            continue
    
    logger.error("No se pudo obtener versículo de ninguna fuente")
    return None

def create_verse_embed(verse_data: dict) -> discord.Embed:
    """Crear embed para versículo diario con estilo NexusStore"""
    embed = discord.Embed(
        title="Versículo del Día",
        description=f"**{verse_data['reference']}**\n\n*{verse_data['text']}*",
        color=config.COLOR_EMBED  # Color personalizado de NexusStore
    )
    
    # Añadir reflexión
    reflection = get_reflection_for_verse(verse_data['reference'])
    if reflection:
        embed.add_field(
            name="Reflexión",
            value=reflection,
            inline=False
        )
    
    # Añadir oración
    prayer = get_prayer_for_verse(verse_data['reference'])
    if prayer:
        embed.add_field(
            name="Oración",
            value=prayer,
            inline=False
        )
    
    # Usar la imagen del panel como thumbnail
    embed.set_thumbnail(url=config.TICKET_PANEL_IMAGE)
    embed.set_footer(text=f"Fuente: {verse_data.get('source', 'Biblia')} | NexusStore © Todos los derechos reservados")
    embed.timestamp = discord.utils.utcnow()
    
    return embed

def get_reflection_for_verse(reference: str) -> str:
    """Obtener reflexión personalizada según el versículo"""
    reflections = {
        "Isaías 53:6": "Este versículo nos recuerda que, aunque cada persona puede alejarse de la voluntad de Dios, Él ha provisto un camino de reconciliación a través del sacrificio de su Hijo. La imagen de las ovejas muestra nuestra vulnerabilidad y la necesidad de un pastor que nos guíe y proteja.",
        "Juan 3:16": "El amor de Dios es tan grande que dio a su único Hijo para que todos tengamos la oportunidad de la vida eterna. Este es el corazón del evangelio y la máxima expresión del amor divino.",
        "Filipenses 4:13": "Nuestra fuerza no viene de nosotros mismos, sino de Cristo. Cuando confiamos en Él, encontramos la fortaleza para superar cualquier desafío que la vida nos presente.",
        "Romanos 8:28": "Dios trabaja en todas las circunstancias de nuestra vida, incluso en las difíciles, para cumplir sus buenos propósitos. Podemos confiar que su plan es perfecto.",
        "Proverbios 3:5-6": "Confiar plenamente en Dios requiere dejar nuestra sabiduría limitada y depender de Su infinita sabiduría. Cuando Él guía nuestros pasos, nunca nos desviaremos.",
        "Salmos 23:1": "Cuando Dios es nuestro pastor, tenemos todo lo que necesitamos. Su provisión, protección y guía son completas y suficientes para cada día.",
        "Mateo 11:28": "Jesús nos invita a encontrar descanso en Él cuando estamos agobiados. No debemos cargar solos nuestras cargas, sino entregarlas a Aquel que nos da paz.",
        "Jeremías 29:11": "Dios tiene planes de esperanza y futuro para cada uno de nosotros. Aunque no entendamos el presente, podemos confiar en Su propósito perfecto.",
        "Isaías 41:10": "La presencia de Dios es nuestra garantía de fortaleza y ayuda. No necesitamos temer, porque el Creador del universo está con nosotros siempre.",
        "Efesios 2:8-9": "La salvación es un regalo gratuito de Dios, no algo que podamos ganar por nuestros méritos. Su gracia es infinita y su amor inmerecido.",
        "Gálatas 5:22-23": "El fruto del Espíritu no es algo que producimos por nosotros mismos, sino el resultado natural de vivir en comunión con Dios. Estas virtudes transforman nuestro carácter y testimonian Su obra en nosotros.",
        "1 Corintios 13:4-5": "El verdadero amor, según Dios, es desinteresado y humilde. Nos desafía a amar como Cristo nos amó, sacrificando nuestro ego y buscando el bien de los demás.",
        "2 Timoteo 3:16-17": "La Biblia no es solo un libro antiguo, sino la palabra viva de Dios que nos guía, corrige y prepara para toda buena obra. Es nuestra brújula espiritual en un mundo confundido.",
        "Josué 1:9": "Dios nos llama a la valentía no porque seamos fuertes, porque Él está con nosotros. Su presencia es nuestra garantía de victoria en cualquier batalla que enfrentemos.",
        "Salmos 46:1": "En medio de las tormentas de la vida, Dios es nuestro refugio seguro. No solo nos protege, sino que nos fortalece y está siempre disponible cuando más lo necesitamos.",
        "Proverbios 31:30": "La verdadera belleza no está en la apariencia externa, sino en el carácter forjado por el temor a Dios. La sabiduría y el temor del Señor son los adornos más valiosos.",
        "Mateo 6:33": "Cuando priorizamos el reino de Dios, todas las demás cosas encuentran su lugar correcto. La ansiedad por el futuro se disuelve cuando confiamos en Su provisión soberana.",
        "Lucas 1:37": "No hay situación demasiado difícil para Dios. Lo que parece imposible para nosotros es completamente posible para Aquel que creó el universo con su palabra.",
        "Hechos 20:35": "Jesús nos enseñó que la verdadera bendición está en dar. Cuando servimos a otros con generosidad, experimentamos la alegría y el propósito que el mundo no puede ofrecer.",
        "Romanos 12:2": "Dios no quiere que nos adaptemos a los patrones del mundo, sino que nos transforme desde dentro. La renovación de nuestra mente nos permite discernir Su voluntad perfecta.",
        "1 Pedro 5:7": "Dios se preocupa personalmente por nosotros. Cada ansiedad, cada preocupación, puede ser entregada a Aquel que nos ama infinitamente y tiene el poder para intervenir.",
        "1 Juan 4:8": "El amor no es solo un atributo de Dios, es Su esencia misma. Conocer a Dios es experimentar Su amor y ser transformados para amar como Él ama.",
        "Apocalipsis 21:4": "La esperanza cristiana va más allá de esta vida. Dios promete un futuro donde no habrá más dolor, lágrimas o sufrimiento. Esta esperanza nos sustenta en el presente."
    }
    
    return reflections.get(reference, "Medita en cómo esta palabra de Dios puede transformar tu vida hoy. Permite que el Espíritu Santo hable a tu corazón a través de estas palabras eternas.")

def get_prayer_for_verse(reference: str) -> str:
    """Obtener oración personalizada según el versículo"""
    prayers = {
        "Isaías 53:6": "Padre Celestial, gracias por cargar con nuestros pecados en la cruz a través de tu Hijo Jesús. Ayúdanos a recordar siempre que necesitamos tu guía y protección en nuestra vida diaria. Permítenos seguir tus caminos y hacer tu voluntad en todo momento. En el nombre de Jesús, Amén.",
        "Juan 3:16": "Dios omnipotente, gracias por el regalo inmerecido de la salvación a través de tu Hijo. Ayúdanos a vivir cada día en gratitud por este gran amor y a compartir esta buena nueva con otros. En el nombre de Cristo, Amén.",
        "Filipenses 4:13": "Señor Jesús, reconozco que toda mi fuerza viene de ti. Ayúdame a depender completamente de ti en cada situación y a glorificarte con mi vida. Fortaléceme para hacer tu voluntad. Amén.",
        "Romanos 8:28": "Padre celestial, confío en tu soberanía y en tu buen plan para mi vida. Ayúdame a ver tu mano obra en todas las circunstancias y a descansar en tu providencia perfecta. En el nombre de Jesús, Amén.",
        "Proverbios 3:5-6": "Señor, quiero confiar en ti con todo mi corazón. Ayúdame a no depender de mi propia sabiduría sino a buscar tu guía en cada decisión. Endereza mis caminos según tu voluntad. Amén.",
        "Salmos 23:1": "Buen Pastor, gracias por ser mi guía y mi provisión. Ayúdame a descansar en tu cuidado y a confiar que nunca me faltará nada bueno cuando sigo tus pasos. En el nombre de Jesús, Amén.",
        "Mateo 11:28": "Jesús, vengo a ti con mis cargas y fatigas. Te entrego todas mis preocupaciones y te pido que me des tu paz y descanso. Renueva mis fuerzas cada día. Amén.",
        "Jeremías 29:11": "Dios de esperanza, gracias por tus planes de bien para mi vida. Aunque a veces no entiendo tu camino, confío en que tus propósitos son perfectos. Ayúdame a esperar en ti con fe. Amén.",
        "Isaías 41:10": "Dios todopoderoso, gracias por tu promesa de estar siempre conmigo. Quita todo temor de mi corazón y llena mi vida con tu fortaleza y paz. Sé mi ayuda y sustento cada día. Amén.",
        "Efesios 2:8-9": "Padre celestial, gracias por el regalo gratuito de la salvación. Ayúdame a nunca depender de mis obras sino siempre de tu gracia. Que mi vida refleje gratitud por tu inmenso amor. En el nombre de Jesús, Amén.",
        "Gálatas 5:22-23": "Espíritu Santo, te pido que produzcas en mí tu fruto. Ayúdame a crecer en amor, gozo, paz, paciencia y todas las virtudes que honran a Dios. Que mi vida refleje tu carácter. En el nombre de Jesús, Amén.",
        "1 Corintios 13:4-5": "Dios de amor, enséñame a amar como tú amas. Quita de mi corazón todo egoísmo y orgullo. Ayúdame a ser paciente, bondoso y humilde en mis relaciones. En el nombre de Cristo, Amén.",
        "2 Timoteo 3:16-17": "Señor, gracias por tu palabra inspirada. Ayúdame a estudiarla, meditar en ella y dejar que me transforme. Prepárame para toda buena obra según tu propósito. Amén.",
        "Josué 1:9": "Dios fuerte y valiente, te pido que me llenes de valor para enfrentar los desafíos de cada día. Recuérdame que estás siempre conmigo y que tu presencia me garantiza la victoria. Amén.",
        "Salmos 46:1": "Dios mi refugio y fortaleza, gracias por ser mi auxilio en tiempos de tribulación. Cuando me sienta débil o asustado, ayúdame a correr a ti y encontrar seguridad en tu presencia. Amén.",
        "Proverbios 31:30": "Padre celestial, ayúdame a valorar la verdadera belleza que viene del temor a ti. Cultiva en mí un carácter que te honre y refleje tu sabiduría. En el nombre de Jesús, Amén.",
        "Mateo 6:33": "Señor Jesús, ayúdame a buscarte primero en todo. Que tu reino y tu justicia sean mi prioridad máxima. Confío en que todas las demás cosas serán añadidas a su debido tiempo. Amén.",
        "Lucas 1:37": "Dios todopoderoso, gracias por recordarme que contigo todo es posible. Fortalece mi fe cuando enfrento situaciones imposibles. Ayúdame a confiar en tu poder ilimitado. Amén.",
        "Hechos 20:35": "Señor generoso, ayúdame a vivir el principio de que más bendito es dar que recibir. Abre mis ojos a las necesidades de otros y dame un corazón servicial como el tuyo. Amén.",
        "Romanos 12:2": "Dios transformador, renueva mi mente según tu palabra. Ayúdame a no conformarme a este mundo sino a ser transformado para discernir tu voluntad perfecta. En el nombre de Cristo, Amén.",
        "1 Pedro 5:7": "Padre amoroso, te entrego todas mis ansiedades y preocupaciones. Gracias por tu promesa de que tienes cuidado de mí. Ayúdame a descansar en tu providencia fiel. Amén.",
        "1 Juan 4:8": "Dios de amor, ayúdame a conocerte más profundamente para poder amar como tú amas. Que tu amor fluya a través de mí hacia los demás. En el nombre de Jesús, Amén.",
        "Apocalipsis 21:4": "Dios de esperanza, gracias por la promesa de un futuro sin dolor ni lágrimas. Mientras espero ese día, ayúdame a vivir con la esperanza y la alegría de tu promesa. Amén."
    }
    
    return prayers.get(reference, "Señor, ayúdame a entender y aplicar esta verdad en mi vida hoy. Que tu palabra transforme mi corazón y mis acciones. En el nombre de Jesús, Amén.")

async def send_daily_verse():
    """Enviar versículo diario a todos los servidores"""
    if not config.VERSE_ENABLED or config.VERSE_CHANNEL_ID is None:
        return
    
    try:
        # Obtener versículo del día
        verse_data = await get_daily_verse()
        if not verse_data:
            logger.error("No se pudo obtener versículo diario")
            return
        
        # Crear embed
        embed = create_verse_embed(verse_data)
        
        # Enviar a todos los servidores donde está el bot
        sent_count = 0
        for guild in bot.guilds:
            try:
                channel = guild.get_channel(config.VERSE_CHANNEL_ID)
                if channel and isinstance(channel, discord.TextChannel):
                    await channel.send(embed=embed)
                    sent_count += 1
                    logger.info(f"Versículo enviado a {guild.name} en #{channel.name}")
                else:
                    logger.warning(f"No se encontró el canal de versículos en {guild.name}")
            except discord.Forbidden:
                logger.error(f"No tengo permisos para enviar mensajes en {guild.name}")
            except Exception as e:
                logger.error(f"Error enviando versículo a {guild.name}: {e}")
        
        logger.info(f"Versículo diario enviado a {sent_count} servidores")
        
    except Exception as e:
        logger.error(f"Error crítico enviando versículo diario: {e}")

async def schedule_daily_verse():
    """Programar envío diario de versículos"""
    while True:
        try:
            # Esperar a que el bot esté completamente listo
            await asyncio.sleep(10)
            
            # Obtener zona horaria configurada
            try:
                timezone = pytz.timezone(config.VERSE_TIMEZONE)
            except:
                timezone = pytz.timezone('America/Mexico_City')
                logger.warning(f"Zona horaria no válida, usando America/Mexico_City")
            
            # Parsear hora configurada
            try:
                hour, minute = map(int, config.VERSE_TIME.split(':'))
            except:
                hour, minute = 8, 0  # Por defecto 8:00 AM
                logger.warning(f"Hora no válida, usando 08:00")
            
            # Bucle infinito para programación diaria
            while True:
                # Obtener hora actual en la zona horaria configurada
                now = datetime.now(timezone)
                
                # Calcular próxima hora de envío
                next_send = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
                
                # Si ya pasó la hora de hoy, programar para mañana
                if now >= next_send:
                    next_send += timedelta(days=1)
                
                # Calcular segundos hasta el próximo envío
                wait_seconds = (next_send - now).total_seconds()
                
                logger.info(f"Próximo versículo programado para: {next_send.strftime('%Y-%m-%d %H:%M:%S')} (en {wait_seconds/3600:.1f} horas)")
                
                # Esperar hasta la hora programada
                await asyncio.sleep(wait_seconds)
                
                # Enviar versículo
                await send_daily_verse()
                
                # Esperar un poco después del envío para evitar duplicados
                await asyncio.sleep(60)
                
        except Exception as e:
            logger.error(f"Error en programación de versículos: {e}")
            # Esperar 1 hora antes de reintentar
            await asyncio.sleep(3600)

async def cleanup_duplicate_sets():
    """Limpia periódicamente los sets para evitar crecimiento infinito"""
    while True:
        try:
            # Esperar 1 hora antes de cada limpieza
            await asyncio.sleep(3600)
            
            # Limpiar miembros que ya no están en los servidores
            current_members = set()
            for guild in bot.guilds:
                for member in guild.members:
                    current_members.add(f"{guild.id}_{member.id}")
            
            # Mantener solo los miembros actuales
            bot.welcome_sent.intersection_update(current_members)
            
            # Limpiar invites antiguos (mantener solo los últimos 1000)
            if len(bot.invite_sent) > 1000:
                # Convertir a lista y mantener los más recientes
                invite_list = list(bot.invite_sent)
                bot.invite_sent = set(invite_list[-1000:])
            
            logger.info(f"Limpieza completada: {len(bot.welcome_sent)} bienvenidas, {len(bot.invite_sent)} invites")
            
        except Exception as e:
            logger.error(f"Error en limpieza de sets duplicados: {e}")
            await asyncio.sleep(300)  # Esperar 5 minutos si hay error

def get_configured_channel(guild, channel_id, channel_name):
    if channel_id is not None:
        channel = guild.get_channel(channel_id)
        if channel:
            return channel
    channel = discord.utils.get(guild.text_channels, name=channel_name)
    if channel:
        return channel
    normalized_name = re.sub(r"[^a-z0-9]", "", channel_name.lower())
    exact = None
    partial = None
    for candidate in guild.text_channels:
        normalized_candidate = re.sub(r"[^a-z0-9]", "", candidate.name.lower())
        if normalized_name == normalized_candidate:
            exact = candidate
            break
        if len(normalized_name) >= 6 and normalized_name in normalized_candidate and partial is None:
            partial = candidate
    return exact or partial

def build_member_info_embed(member, title="Información del miembro"):
    embed = discord.Embed(title=title, color=config.COLOR_EMBED)
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.add_field(name="Usuario", value=f"{member.mention}\n`{member}`", inline=True)
    embed.add_field(name="ID de Discord", value=f"`{member.id}`", inline=True)
    embed.add_field(name="Cuenta creada", value=discord.utils.format_dt(member.created_at, "F"), inline=False)
    if member.joined_at is not None:
        embed.add_field(name="Se unió al servidor", value=discord.utils.format_dt(member.joined_at, "F"), inline=False)
    embed.add_field(name="Cuenta de bot", value="Sí" if member.bot else "No", inline=True)

    roles = [role.mention for role in member.roles if role != member.guild.default_role]
    roles_value = ", ".join(roles) if roles else "Sin roles adicionales"
    if len(roles_value) > 1024:
        roles_value = roles_value[:1021] + "..."
    embed.add_field(name="Roles", value=roles_value, inline=False)
    embed.timestamp = discord.utils.utcnow()
    return embed

async def send_member_join_log(member):
    channel = get_configured_channel(
        member.guild,
        config.MOD_LOG_CHANNEL_ID,
        config.MOD_LOG_CHANNEL_NAME,
    )
    if channel is None:
        return

    try:
        await channel.send(
            embed=build_member_info_embed(member, "Nuevo miembro"),
            allowed_mentions=discord.AllowedMentions.none(),
        )
    except discord.Forbidden:
        logger.warning(f"No tengo permiso para publicar entradas de miembros en #{channel.name}")
    except discord.HTTPException as error:
        logger.error(f"No se pudo publicar la entrada de {member} en el registro de miembros: {error}")

def _faq_normalize(text: str) -> str:
    text = (text or "").casefold()
    for src, dst in (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u"), ("ü", "u"), ("ñ", "n")):
        text = text.replace(src, dst)
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()

def _faq_keyword_matches(content: str, keyword: str) -> bool:
    haystack = _faq_normalize(content)
    needle = _faq_normalize(keyword)
    if not haystack or not needle:
        return False
    if " " in needle:
        return needle in haystack
    return bool(re.search(rf"(^|\s){re.escape(needle)}s?(\s|$)", haystack))

async def maybe_send_faq(message) -> bool:
    if not config.FAQ_ENABLED or not message.guild:
        return False
    content = message.content or message.clean_content or ""
    if not content.strip():
        return False
    for topic in config.FAQ_TOPICS:
        if not any(_faq_keyword_matches(content, keyword) for keyword in topic["keywords"]):
            continue
        cooldown_key = (message.channel.id, topic["key"])
        now = discord.utils.utcnow().timestamp()
        last_sent = bot.faq_cooldown.get(cooldown_key, 0)
        cooldown_seconds = topic.get("cooldown_seconds", config.FAQ_COOLDOWN_SECONDS)
        if cooldown_seconds and now - last_sent < cooldown_seconds:
            return True
        if cooldown_seconds:
            bot.faq_cooldown[cooldown_key] = now
        faq_message = topic["message"]
        if topic["key"] == "stock_disponible":
            stock_channel = get_configured_channel(message.guild, None, "nexus-stock")
            if stock_channel is None:
                logger.warning("No se encontró el canal #nexus-stock para la FAQ de stock.")
            else:
                faq_message = faq_message.replace("**#nexus-stock**", stock_channel.mention)
        faq_embed = discord.Embed(
            description=faq_message,
            color=config.COLOR_EMBED
        )
        faq_embed.set_footer(text="Nexus AI Help • NexusStore © Todos los derechos reservados")
        await message.channel.send(embed=faq_embed)
        logger.info(f"FAQ '{topic['key']}' enviado en #{getattr(message.channel, 'name', message.channel.id)}")
        return True
    return False

async def ticket_inactivity_loop():
    await bot.wait_until_ready()
    while not bot.is_closed():
        for guild in bot.guilds:
            category = discord.utils.get(guild.categories, name="TICKETS")
            if not category:
                continue
            for channel in category.text_channels:
                latest = [message async for message in channel.history(limit=1)]
                if not latest:
                    continue
                age_hours = (discord.utils.utcnow() - latest[0].created_at).total_seconds() / 3600
                if age_hours >= config.TICKET_CLOSE_HOURS:
                    await channel.delete(reason="Ticket cerrado por inactividad")
                    continue
                if age_hours >= config.TICKET_WARNING_HOURS and channel.id not in bot.ticket_warning_sent:
                    await channel.send("⚠️ Este ticket lleva 15 horas sin actividad y se cerrará automáticamente al cumplir 20 horas.")
                    bot.ticket_warning_sent.add(channel.id)
        await asyncio.sleep(600)

async def send_mod_log(guild, user, action, reason, message_content=None, message_label="🚫 Palabras prohibidas"):
    channel = get_configured_channel(guild, config.MOD_LOG_CHANNEL_ID, config.MOD_LOG_CHANNEL_NAME)
    if not channel:
        return
    embed = discord.Embed(title="🛡️・MOD-LOGS", color=config.COLOR_EMBED)
    embed.add_field(name="👤 Usuario", value=user.mention, inline=False)
    if message_content is not None:
        for start in range(0, len(message_content), 1024):
            part = message_content[start:start + 1024]
            field_name = message_label if start == 0 else f"{message_label} (continuación)"
            embed.add_field(name=field_name, value=part, inline=False)
    embed.add_field(name="📄 Acción", value=action, inline=True)
    embed.add_field(name="🔎 Motivo", value=reason, inline=True)
    embed.add_field(name="🕐 Hora", value=discord.utils.format_dt(discord.utils.utcnow(), "t"), inline=True)
    await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())

def is_unauthorized_promotion(content: str) -> bool:
    content = content.casefold()
    has_link = bool(re.search(r"(?:https?://|www\.)\S+", content))
    if any(pattern in content for pattern in config.PROMOTION_INVITE_PATTERNS):
        return True

    if any(phrase in content for phrase in config.PROMOTION_DIRECT_PHRASES):
        return True

    has_discord = "discord" in content or "servidor" in content or "server" in content
    has_dm = bool(re.search(r"\bdm\b|mensaje directo|por privado", content))
    link_context = any(term in content for term in config.PROMOTION_LINK_CONTEXT_TERMS)
    discord_context = any(term in content for term in config.PROMOTION_DISCORD_CONTEXT_TERMS)
    dm_context = any(term in content for term in config.PROMOTION_DM_CONTEXT_TERMS)

    return (has_link and link_context) or (has_discord and discord_context) or (has_dm and dm_context)

def find_prohibited_word(content: str):
    content_without_urls = re.sub(r"(?:https?://|www\.)\S+", " ", content, flags=re.IGNORECASE)
    content_without_urls = content_without_urls.casefold()
    return next(
        (
            word for word in config.PROHIBITED_WORDS
            if re.search(rf"(?<!\w){re.escape(word.casefold())}(?!\w)", content_without_urls)
        ),
        None,
    )

async def moderate_message(message):
    if not config.MODERATION_ENABLED or not message.guild:
        return False
    if message.author.id == message.guild.owner_id:
        return False
    co_admin_role = get_co_admin_role(message.guild)
    is_co_admin = co_admin_role is not None and co_admin_role in message.author.roles
    if not is_co_admin and (
        message.author.guild_permissions.manage_messages
        or message.author.guild_permissions.administrator
    ):
        return False
    content = message.content.lower()
    matched_bad_word = find_prohibited_word(content)
    matched_promotion = is_unauthorized_promotion(content)
    if matched_bad_word:
        try:
            await message.delete()
        except discord.HTTPException:
            pass
        try:
            await message.author.timeout(
                timedelta(minutes=config.BAD_WORD_TIMEOUT_MINUTES),
                reason=f"Palabra prohibida detectada: {matched_bad_word}",
            )
            action = "TIMEOUT 10 MIN"
        except discord.Forbidden:
            action = "WARN (sin permiso para timeout)"
        sanction_embed = discord.Embed(
            title="🚫 NEXUS STOCK — SANCIÓN",
            description=(
                f"> **{message.author.mention}**, tu mensaje ha sido eliminado por utilizar lenguaje prohibido.\n"
                f"⚠️ **Sanción aplicada:** `{action}`\n\n"
                "Mantén el respeto dentro de la comunidad. La reincidencia puede aumentar la sanción.\n\n"
                "🔴 **Nexus Stock Staff**"
            ),
            color=config.COLOR_EMBED
        )
        sanction_embed.set_thumbnail(url=message.author.display_avatar.url)
        sanction_embed.set_footer(text="NexusStore © Todos los derechos reservados")
        sanction_embed.timestamp = discord.utils.utcnow()
        await message.channel.send(
            embed=sanction_embed,
            allowed_mentions=discord.AllowedMentions(users=True)
        )
        await send_mod_log(
            message.guild,
            message.author,
            action,
            f"Palabra prohibida detectada: {matched_bad_word}",
            message_content=message.content,
        )
        return True
    if matched_promotion and not is_co_admin:
        try:
            await message.delete()
        except discord.HTTPException:
            pass
        key = (message.guild.id, message.author.id)
        warnings = bot.moderation_warnings.get(key, 0) + 1
        bot.moderation_warnings[key] = warnings
        if warnings >= config.PROMOTION_WARNINGS_BEFORE_BAN:
            try:
                await message.author.ban(reason="Promoción no autorizada: cuarta infracción")
                action = "BAN PERMANENTE"
            except discord.Forbidden:
                action = "BAN FALLIDO (sin permiso para banear)"
        elif warnings == 1:
            action = "ADVERTENCIA"
        else:
            timeout_minutes = config.PROMOTION_FIRST_TIMEOUT_MINUTES if warnings == 2 else config.PROMOTION_SECOND_TIMEOUT_MINUTES
            try:
                await message.author.timeout(
                    timedelta(minutes=timeout_minutes),
                    reason=f"Promoción no autorizada: infracción {warnings}/4"
                )
                action = f"TIMEOUT {timeout_minutes} MIN"
            except discord.Forbidden:
                action = f"TIMEOUT FALLIDO {timeout_minutes} MIN (sin permiso)"

        action_notice = (
            "⚠️ **Advertencia — Promoción no permitida.**"
            if warnings == 1
            else f"⚠️ **Sanción aplicada:** `{action}`"
        )
        sanction_embed = discord.Embed(
            title="⚠️ NEXUS STOCK — ADVERTENCIA" if warnings == 1 else "🚫 NEXUS STOCK — SANCIÓN",
            description=(
                f"> **{message.author.mention}**, tu mensaje ha sido eliminado automáticamente.\n"
                "La **venta, promoción o publicidad no autorizada** de cuentas, servidores de Discord, "
                "productos o servicios está **PROHIBIDA** dentro de Nexus Stock.\n\n"
                f"{action_notice}\n\n"
                "Primera infracción: advertencia; segunda: 5 minutos; tercera: 10 minutos; cuarta: baneo permanente.\n\n"
                "🔴 No promociones cuentas, servidores ni servicios sin autorización del Staff.\n\n"
                "**Reincidir puede resultar en sanciones más severas.**"
            ),
            color=config.COLOR_EMBED
        )
        sanction_embed.set_thumbnail(url=message.author.display_avatar.url)
        sanction_embed.set_footer(text="NexusStore © Todos los derechos reservados")
        sanction_embed.timestamp = discord.utils.utcnow()
        await message.channel.send(
            embed=sanction_embed,
            allowed_mentions=discord.AllowedMentions(users=True)
        )
        await send_mod_log(
            message.guild,
            message.author,
            action,
            "Promoción no autorizada",
            message_content=message.content,
            message_label="📣 Mensaje de promoción",
        )
        return True
    return False

@bot.event
async def on_message(message):
    """Sistema anti-link, anti-spam y anti-flood y notificaciones de boost"""
    # Detectar notificaciones de boost del servidor
    if message.type in (
        discord.MessageType.premium_guild_subscription,
        discord.MessageType.premium_guild_tier_1,
        discord.MessageType.premium_guild_tier_2,
        discord.MessageType.premium_guild_tier_3
    ):
        try:
            boost_channel = message.guild.get_channel(config.BOOST_CHANNEL_ID)
            if boost_channel:
                embed = discord.Embed(
                    title="Nuevo Boost en el Servidor",
                    description=f"Muchas gracias a {message.author.mention} por mejorar el servidor con su Boost. ¡Tu apoyo nos ayuda a seguir creciendo!",
                    color=config.COLOR_EMBED
                )
                embed.set_thumbnail(url=message.author.display_avatar.url if message.author.display_avatar else None)
                embed.set_footer(text="NexusStore © Todos los derechos reservados")
                embed.timestamp = discord.utils.utcnow()
                await boost_channel.send(embed=embed)
        except Exception as e:
            logger.error(f"Error al enviar notificacion de boost: {e}")
        return

    # Ignorar mensajes del bot
    if message.author.bot:
        return

    try:
        await maybe_send_faq(message)
    except Exception as e:
        logger.error(f"Error enviando FAQ automático: {e}")

    if message.guild and config.REPUTATION_ENABLED and message.author.id != message.guild.owner_id:
        reputation_channel = get_configured_channel(message.guild, config.REPUTATION_CHANNEL_ID, config.REPUTATION_CHANNEL_NAME)
        if reputation_channel and message.channel.id == reputation_channel.id:
            try:
                await message.delete()
            except discord.HTTPException:
                pass
            return

    # Sistema de vouches automáticos para Mayer y Noxy (solo detectar $)
    if message.guild and config.REPUTATION_ENABLED:
        # Verificar si el mensaje está en canales de vouches de amigos (excluir nexus)
        is_friend_vouch_channel = False
        for seller_name, channel_config in config.VOUCHES_CHANNELS.items():
            if seller_name == "nexus":
                continue  # Saltar canal de nexus (owner usa comando manual)
            vouch_channel = get_configured_channel(message.guild, channel_config["id"], channel_config["name"])
            if vouch_channel and message.channel.id == vouch_channel.id:
                is_friend_vouch_channel = True
                break
        
        if is_friend_vouch_channel and counts_as_account_purchase(message.content):
            # Extraer el cliente mencionado en el vouch
            mentioned_users = message.mentions
            if mentioned_users:
                client = mentioned_users[0]  # Usar el primer usuario mencionado como cliente
                await register_purchase(
                    message.guild,
                    client,
                    seller=seller_name.capitalize(),
                    credited_member=message.author
                )
                logger.info(f"Vouch con $ detectado en canal de {seller_name}, compra registrada para {client.name} (ID: {client.id})")
            else:
                # Si no hay menciones, intentar registrar al autor del mensaje como cliente
                await register_purchase(
                    message.guild,
                    message.author,
                    seller=seller_name.capitalize(),
                    credited_member=message.author
                )
                logger.info(f"Vouch con $ detectado sin mención en canal de {seller_name}, compra registrada para autor {message.author.name} (ID: {message.author.id})")

    if message.guild and message.guild.owner_id in message.raw_mentions and message.author.id != message.guild.owner_id:
        try:
            mention_count = await record_owner_mention(
                message.guild.id,
                message.guild.owner_id,
                message.author.id,
            )
        except (OSError, sqlite3.Error):
            logger.exception(
                f"No pude registrar las menciones al Owner de {message.author.id} "
                f"en el servidor {message.guild.id}"
            )
            mention_count = None

        if mention_count == 2 or (mention_count is not None and mention_count >= 3):
            sanction_text = ""
            timeout_minutes = None
            if mention_count >= 3:
                timeout_minutes = owner_mention_timeout_minutes(mention_count)
                try:
                    await message.author.timeout(
                        timedelta(minutes=timeout_minutes),
                        reason=f"Menciones repetidas al Owner: {mention_count} en 48 horas",
                    )
                    sanction_text = f"\n🚨 **Sanción aplicada:** `TIMEOUT {timeout_minutes} MIN`\n"
                    try:
                        await send_mod_log(
                            message.guild,
                            message.author,
                            f"TIMEOUT {timeout_minutes} MIN",
                            f"Menciones repetidas al Owner ({mention_count} en 48 horas)",
                        )
                    except discord.HTTPException:
                        logger.exception(
                            f"No pude publicar el mod-log de menciones para {message.author.id}"
                        )
                except discord.Forbidden:
                    sanction_text = "\n🚨 **Sanción fallida:** el bot no tiene permiso para aplicar timeout.\n"
                except discord.HTTPException:
                    logger.exception(f"No pude aplicar timeout por menciones a {message.author.id}")
                    sanction_text = "\n🚨 **Sanción fallida:** Discord rechazó el timeout.\n"

            if mention_count == 2:
                alert_title = "⚠️ NEXUS STOCK — ADVERTENCIA"
                alert_detail = (
                    "Ya acumulaste **2 menciones en 48 horas**. "
                    "Si llegas a 3 dentro de ese período, recibirás **5 minutos** de timeout."
                )
            else:
                alert_title = "🚫 NEXUS STOCK — SANCIÓN"
                alert_detail = (
                    f"Esta es tu **mención {mention_count} en 48 horas**. "
                    f"La sanción correspondiente es **{timeout_minutes} minutos**."
                )

            warning_embed = discord.Embed(
                title=alert_title,
                description=(
                    f"> **{message.author.mention}**, has mencionado al Owner varias veces.\n"
                    "📌 El **Owner revisará tu mensaje cuando pueda**.\n"
                    "🔔 **Mencionarlo una sola vez es más que suficiente.**\n\n"
                    f"⚠️ {alert_detail}\n"
                    f"{sanction_text}\n"
                    "🔴 **Nexus Stock Staff**"
                ),
                color=config.COLOR_EMBED,
            )
            warning_embed.set_thumbnail(url=message.author.display_avatar.url)
            warning_embed.set_footer(text="NexusStore © Todos los derechos reservados")
            warning_embed.timestamp = discord.utils.utcnow()
            await message.channel.send(
                embed=warning_embed,
                allowed_mentions=discord.AllowedMentions(users=True),
            )

    if await moderate_message(message):
        return

    # Detectar respuesta de staff en canales de ticket
    if message.channel.name.startswith(("ticket-", "🎫")):
        staff_role = message.guild.get_role(config.SUPPORT_ROLE_ID) if config.SUPPORT_ROLE_ID else None
        admin_role = message.guild.get_role(config.ADMIN_ROLE_ID) if config.ADMIN_ROLE_ID else None
        co_admin_role = get_co_admin_role(message.guild)
        is_staff = (
            (staff_role and staff_role in message.author.roles)
            or (admin_role and admin_role in message.author.roles)
            or (co_admin_role and co_admin_role in message.author.roles)
        )
        if is_staff:
            staff_embed = discord.Embed(
                title="**¡NUEVA RESPUESTA DEL STAFF!**",
                description=(
                    f"Un miembro del equipo de Nexus Store ha respondido a tu solicitud.\n"
                    f"Por favor, revisa los mensajes de abajo para continuar con tu consulta o el proceso de tu pedido.\n\n"
                    f"**¿QUÉ HACER AHORA?**\n"
                    f"**Responde en este canal:** Lee con atención lo que ha indicado el staff y "
                    f"proporciona la información o capturas que te hayan solicitado.\n\n"
                    f"**¿Tu duda fue resuelta?:** Si ya finalizaste tu compra o se solucionó tu problema, "
                    f"puedes usar el botón de Cerrar Ticket para mantener el orden.\n\n"
                    f"**Estamos aquí para ayudarte. Por favor, mantén el chat activo hasta terminar el proceso.**"
                ),
                color=config.COLOR_EMBED
            )
            staff_embed.set_footer(text="NexusStore © Todos los derechos reservados")
            staff_embed.timestamp = discord.utils.utcnow()
            
            # Enviar al DM del creador del ticket (el usuario que no es staff)
            ticket_creator = None
            for target in message.channel.overwrites:
                if isinstance(target, discord.Member) and not target.bot:
                    ticket_creator = target
                    break
            
            if ticket_creator:
                try:
                    await ticket_creator.send(embed=staff_embed)
                except discord.Forbidden:
                    # Fallback si tiene los DMs cerrados
                    await message.channel.send(f"⚠️ {ticket_creator.mention}, tienes los mensajes directos desactivados, por lo que te notifico por aquí:", embed=staff_embed)
                except Exception as e:
                    logger.error(f"Error enviando DM de ticket a {ticket_creator}: {e}")
            else:
                # Si por alguna razón no se encuentra, enviarlo al canal
                await message.channel.send(embed=staff_embed)
    
    # Verificar si el sistema anti-link está activado
    if not config.ANTI_LINK_ENABLED:
        await bot.process_commands(message)
        return
    
    # Verificar si el usuario tiene permiso para enviar enlaces
    allowed_role = message.guild.get_role(config.ALLOWED_LINK_ROLE_ID)
    has_link_permission = allowed_role and allowed_role in message.author.roles
    
    # Sistema anti-flood - tracking de mensajes
    user_id = message.author.id
    current_time = discord.utils.utcnow().timestamp()
    
    # Inicializar tracking de usuario si no existe
    if user_id not in bot.user_messages:
        bot.user_messages[user_id] = []
    
    # Limpiar mensajes antiguos (más de 10 segundos)
    bot.user_messages[user_id] = [
        msg_time for msg_time in bot.user_messages[user_id] 
        if current_time - msg_time < 10
    ]
    
    # Añadir mensaje actual
    bot.user_messages[user_id].append(current_time)
    
    # Detectar flood (más de 5 mensajes en 10 segundos)
    if len(bot.user_messages[user_id]) > 5:
        try:
            await message.delete()
            
            # Evitar advertencias duplicadas de flood
            flood_key = f"flood_{user_id}_{message.channel.id}"
            if flood_key not in bot.flood_warnings:
                bot.flood_warnings.add(flood_key)
                
                warning_embed = discord.Embed(
                    title="Flood Detectado",
                    description=f"**{message.author.mention}**, estás enviando mensajes demasiado rápido.\n\nPor favor, reduce la velocidad de envío de mensajes.\n\nEste mensaje se eliminará en 5 segundos.",
                    color=config.COLOR_EMBED
                )
                warning_embed.set_footer(text="NexusStore © Todos los derechos reservados")
                warning_embed.timestamp = discord.utils.utcnow()
                
                warning_msg = await message.channel.send(embed=warning_embed)
                
                # Eliminar advertencia después de 5 segundos
                await asyncio.sleep(5)
                try:
                    await warning_msg.delete()
                    bot.flood_warnings.discard(flood_key)
                except:
                    pass
            
            logger.info(f"Flood detectado de {message.author.name} en #{message.channel.name}")
            return
            
        except discord.Forbidden:
            logger.warning(f"No tengo permisos para eliminar mensajes en #{message.channel.name}")
            return
        except Exception as e:
            logger.error(f"Error en sistema anti-flood: {e}")
            return
    
    # Detectar imágenes y adjuntos
    has_media = len(message.attachments) > 0 or len(message.embeds) > 0
    
    # Lista de patrones de enlaces a detectar
    link_patterns = [
        'http://', 'https://', 'www.', '.com', '.net', '.org', '.io', '.gg',
        '.xyz', '.tk', '.ml', '.ga', '.cf', '.gq', '.ddns.net', '.discord.gg',
        'discord.com/', 'discord.gg/', 't.me/', 'telegram.me/', 'bit.ly/',
        'tinyurl.com/', 'goo.gl/', 'cutt.ly/', 'short.link/', '.png', '.jpg',
        '.jpeg', '.gif', '.webp', '.mp4', '.avi', '.mov', '.zip', '.rar',
        '.exe', '.bat', '.scr', '.php', '.html', '.js', '.css', '.xml'
    ]
    
    # Verificar si el mensaje contiene enlaces o patrones de spam
    message_content = message.content.lower()
    contains_link = any(pattern in message_content for pattern in link_patterns)
    
    # Detectar spam repetido (mismo mensaje 3+ veces)
    if user_id in bot.user_messages and len(bot.user_messages[user_id]) >= 3:
        recent_messages = bot.user_messages[user_id][-3:]
        # Aquí podríamos implementar detección de contenido duplicado si guardamos los mensajes
    
    # También verificar si hay URLs usando regex básico
    import re
    url_pattern = r'https?://(?:[-\w.])+(?:[:\d]+)?(?:/(?:[\w/_.])*(?:\?(?:[\w&=%.])*)?(?:#(?:\w*))?)?'
    if re.search(url_pattern, message_content, re.IGNORECASE):
        contains_link = True
    
    # Sistema Anti-Phishing - Detectar enlaces maliciosos
    is_phishing = False
    is_ip_logger = False
    is_invite_spam = False
    
    if config.ANTI_PHISHING_ENABLED:
        # Verificar enlaces de phishing
        for domain in bot.phishing_links:
            if domain in message_content:
                is_phishing = True
                break
    
    if config.ANTI_IP_LOGGER_ENABLED:
        # Verificar IP loggers
        for domain in bot.ip_logger_links:
            if domain in message_content:
                is_ip_logger = True
                break
    
    if config.ANTI_INVITE_SPAM_ENABLED:
        # Verificar spam de invitaciones de otros servidores
        import re
        # Detectar invitaciones que no sean del servidor actual
        invite_pattern = r'(discord\.(gg|com/invite|io)|dsc\.gg|dis\.gd|invite\.gg)/[a-zA-Z0-9]+'
        invites = re.findall(invite_pattern, message_content)
        
        if invites:
            # Verificar si las invitaciones son de otros servidores
            for invite_code in re.findall(r'discord\.(gg|com/invite|io)/([a-zA-Z0-9]+)', message_content):
                try:
                    # Intentar resolver la invitación para ver si es de otro servidor
                    invite = await bot.fetch_invite(invite_code[1])
                    if invite.guild.id != message.guild.id:
                        is_invite_spam = True
                        break
                except:
                    # Si no podemos resolver, asumimos que es spam
                    is_invite_spam = True
                    break
    
    # Detectar patrones de spam tradicionales
    spam_patterns = [
        'free nitro', 'nitro gratis', 'regalo nitro', 'gift nitro',
        'steam gift', 'regalo steam', 'free steam', 'steam gratis',
        'discord nitro', 'nitro free', 'get nitro', 'claim nitro',
        'click here', 'haz clic', 'click agora', 'clique aqui',
        'win money', 'gana dinero', 'ganhe dinheiro', 'earn money',
        'crypto', 'bitcoin', 'ethereum', 'criptomoneda'
    ]
    
    contains_spam = any(pattern in message_content for pattern in spam_patterns)
    
    # Si se detecta cualquier tipo de amenaza y el usuario no tiene permiso
    violation_detected = (
        contains_link or has_media or contains_spam or 
        is_phishing or is_ip_logger or is_invite_spam
    ) and not has_link_permission
    
    if violation_detected:
        try:
            # Eliminar el mensaje
            await message.delete()
            
            # Determinar tipo de violación y mensaje específico
            if is_phishing:
                violation_type = "Phishing Detectado"
                description = f"**{message.author.mention}**, se ha detectado un enlace de phishing en tu mensaje.\n\nPeligro: Este enlace intenta robar tu información personal.\n\nEste tipo de contenido está estrictamente prohibido y puede resultar en baneo permanente.\n\nSi crees que esto es un error, contacta inmediatamente a un administrador."
                embed_color=config.COLOR_EMBED
            elif is_ip_logger:
                violation_type = "IP Logger Detectado"
                description = f"**{message.author.mention}**, se ha detectado un IP logger en tu mensaje.\n\nPeligro: Este enlace intenta rastrear tu ubicación y dirección IP.\n\nEste tipo de contenido está estrictamente prohibido y puede resultar en baneo permanente.\n\nSi crees que esto es un error, contacta inmediatamente a un administrador."
                embed_color=config.COLOR_EMBED
            elif is_invite_spam:
                violation_type = "Spam de Invitaciones"
                description = f"**{message.author.mention}**, se ha detectado spam de invitaciones a otros servidores.\n\nNo está permitido promocionar otros servidores de Discord.\n\nSi quieres promocionar un servidor, contacta a un administrador para obtener permiso."
                embed_color=config.COLOR_EMBED
            elif contains_spam:
                violation_type = "Spam Detectado"
                description = f"**{message.author.mention}**, se ha detectado contenido de spam en tu mensaje.\n\nEste tipo de contenido no está permitido en el servidor.\nSi crees que esto es un error, contacta a un administrador."
                embed_color=config.COLOR_EMBED
            elif has_media:
                violation_type = "Archivo/Imagen Detectado"
                description = f"**{message.author.mention}**, no tienes permiso para enviar archivos o imágenes.\n\nPara poder enviar archivos, necesitas el rol **<@&{config.ALLOWED_LINK_ROLE_ID}>**.\nSi crees que esto es un error, contacta a un administrador."
                embed_color=config.COLOR_EMBED
            else:
                violation_type = "Enlace Detectado | Nexus Store"
                description = f"**{message.author.mention}**, **No Peudes Enviar Enlaces En Este Servidor.**\nPara poder enviar enlaces, necesitas Autorizacion.\n\nSi crees que esto es un error, contacta a un administrador."
                embed_color=config.COLOR_EMBED
            
            # Enviar advertencia al usuario
            warning_embed = discord.Embed(
                title=violation_type,
                description=description,
                color=embed_color
            )
            warning_embed.set_footer(text="NexusStore © Todos los derechos reservados")
            warning_embed.timestamp = discord.utils.utcnow()
            
            # Enviar advertencia temporal que se autoelimina
            warning_msg = await message.channel.send(embed=warning_embed)
            
            # Eliminar la advertencia después de 10 segundos
            await asyncio.sleep(10)
            try:
                await warning_msg.delete()
            except:
                pass
            
            violation_type_log = "spam" if contains_spam else ("media" if has_media else "enlace")
            logger.info(f"{violation_type_log} eliminado de {message.author.name} en #{message.channel.name}")
            
        except discord.Forbidden:
            logger.warning(f"No tengo permisos para eliminar mensajes en #{message.channel.name}")
        except Exception as e:
            logger.error(f"Error en sistema anti-spam: {e}")
    else:
        await bot.process_commands(message)

@bot.event
async def on_member_join(member):
    """Sistema anti-raid y bienvenida - protege contra ataques coordinados"""
    try:
        await send_member_join_log(member)

        # Sistema Anti-Raid - Verificar edad de cuenta
        if config.ANTI_RAID_ENABLED:
            account_age = discord.utils.utcnow() - member.created_at
            min_age_days = config.MIN_ACCOUNT_AGE_DAYS
            
            if account_age.days < min_age_days:
                # Cuenta demasiado nueva, posible raid
                try:
                    await member.kick(reason=f"Cuenta demasiado nueva ({account_age.days} días < {min_age_days} días requeridos)")
                    logger.warning(f"Cuenta nueva expulsada: {member.name} ({account_age.days} días)")
                    
                    # Notificar al canal de logs si existe
                    log_channel = member.guild.get_channel(1497697455695724564)  # ID del canal de logs
                    if log_channel:
                        embed = discord.Embed(
                            title="Cuenta Nueva Expulsada",
                            description=f"**{member.name}** ha sido expulsado automáticamente.\n\n**Edad de cuenta:** {account_age.days} días\n**Requerido:** {min_age_days} días",
                            color=config.COLOR_EMBED
                        )
                        embed.set_thumbnail(url=member.display_avatar.url if member.display_avatar else None)
                        embed.set_footer(text="Sistema Anti-Raid NexusStore")
                        await log_channel.send(embed=embed)
                    return
                except discord.Forbidden:
                    logger.error(f"No pude expulsar a {member.name} - falta permisos")
            
            # Tracking de joins para detectar raid
            current_time = discord.utils.utcnow().timestamp()
            bot.raid_tracking.append((member.id, current_time))
            
            # Limpiar joins antiguos (más de la ventana de tiempo)
            bot.raid_tracking = [
                (uid, time) for uid, time in bot.raid_tracking 
                if current_time - time < config.RAID_TIME_WINDOW
            ]
            
            # Detectar posible raid
            if len(bot.raid_tracking) >= config.RAID_THRESHOLD_USERS:
                logger.warning(f"RAID DETECTADO: {len(bot.raid_tracking)} usuarios entraron en {config.RAID_TIME_WINDOW} segundos")
                
                # Activar modo raid - podría incluir lockdown automático
                log_channel = member.guild.get_channel(1497697455695764)
                if log_channel:
                    embed = discord.Embed(
                        title="RAID DETECTADO",
                        description=f"Se han detectado **{len(bot.raid_tracking)}** nuevos usuarios entrando en **{config.RAID_TIME_WINDOW}** segundos.\n\n**Posible ataque coordinado** en curso.\n\n**Acciones recomendadas:**\n• Activar modo lockdown\n• Verificar nuevos miembros\n• Considerar verificación manual",
                        color=config.COLOR_EMBED
                    )
                    embed.add_field(name="Usuarios Recientes", value=f"Últimos {config.RAID_THRESHOLD_USERS} joins", inline=True)
                    embed.add_field(name="Ventana de Tiempo", value=f"{config.RAID_TIME_WINDOW} segundos", inline=True)
                    embed.set_footer(text="Sistema Anti-Raid NexusStore")
                    await log_channel.send(embed=embed)
        
        # Continuar con la bienvenida normal si pasó la verificación anti-raid
        # Crear ID único para este miembro en este servidor
        member_key = f"{member.guild.id}_{member.id}"
        
        # Verificar si ya se envió el mensaje de bienvenida (duplicado estricto)
        if member_key in bot.welcome_sent:
            return  # Ya se procesó, evitar duplicados
        
        # Marcar como procesado inmediatamente para evitar race conditions
        bot.welcome_sent.add(member_key)
        
        # Pequeña espera para asegurar que Discord procese el evento
        await asyncio.sleep(0.5)
        
        # Intentar múltiples variaciones del nombre del rol
        role_variations = [
            config.AUTO_ROLE_NAME,
            "MIEMBROS", 
            "MIEMBRO", 
            "MEMBER", 
            "MEMBERS",
            "Miembros",
            "Miembro"
        ]
        
        role = member.guild.get_role(config.AUTO_ROLE_ID) if config.AUTO_ROLE_ID is not None else None
        
        if role is None:
            # Buscar rol por nombre con múltiples variaciones
            for variation in role_variations:
                role = discord.utils.find(
                    lambda candidate: candidate.name.strip().casefold() == variation.casefold(),
                    member.guild.roles
                )
                if role:
                    logger.info(f"Rol encontrado con variación: {variation} -> {role.name}")
                    break
        
        if role:
            try:
                await member.add_roles(role, reason="Rol automático al entrar al servidor")
                logger.info(f"Rol '{role.name}' asignado a {member.name} al unirse")
            except discord.Forbidden:
                logger.error(f"No tengo permisos para asignar el rol {role.name} a {member}. Verifica que el bot tenga el permiso 'Manage Roles'.")
        else:
            logger.error(
                f"No se encontró ningún rol automático en {member.guild.name}. Buscando: {role_variations}. Roles disponibles: {[r.name for r in member.guild.roles[:10]]}"
            )

        welcome_channel = get_configured_channel(member.guild, config.WELCOME_CHANNEL_ID, config.WELCOME_CHANNEL_NAME)
        if welcome_channel:
            rules_channel = get_configured_channel(member.guild, config.RULES_CHANNEL_ID, config.RULES_CHANNEL_NAME)
            chat_channel = get_configured_channel(member.guild, config.CHAT_CHANNEL_ID, config.CHAT_CHANNEL_NAME)
            vouches_channel = get_configured_channel(member.guild, config.VOUCHES_CHANNEL_ID, config.VOUCHES_CHANNEL_NAME)
            rules_mention = rules_channel.mention if rules_channel else "#reglas"
            chat_mention = chat_channel.mention if chat_channel else "#chat"
            vouches_mention = vouches_channel.mention if vouches_channel else "#vouches"
            embed = discord.Embed(
                title="🔴 NEXUS STOCK",
                description=(
                    f"> Bienvenido/a a **Nexus Stock**, {member.mention}.\n"
                    "> Has entrado a nuestra comunidad oficial.\n"
                    f"📌 Lee las reglas: {rules_mention}\n"
                    f"💬 Respeta a los demás miembros en {chat_mention}.\n\n"
                    "⚠️ **Recuerda:** el incumplimiento de las reglas puede resultar en una sanción.\n\n"
                    f"⭐ Después de comprar, deja tu vouch en {vouches_mention}.\n\n"
                    "**Disfruta tu estadía en Nexus Stock.**"
                ),
                color=config.COLOR_EMBED
            )
            embed.set_thumbnail(url=member.display_avatar.url)
            embed.set_footer(text="NexusStore © Todos los derechos reservados")
            embed.timestamp = discord.utils.utcnow()
            await welcome_channel.send(
                embed=embed,
                allowed_mentions=discord.AllowedMentions(users=True)
            )
        else:
            logger.warning(
                f"No se encontró el canal de bienvenida en {member.guild.name}. "
                f"Nombre configurado: {config.WELCOME_CHANNEL_NAME}"
            )
        
        # Mensaje de invitaciones desactivado
        # try:
        #     inviter = await get_inviter(member)
        #     
        #     # Enviar mensaje de invitación si hay un inviter y canal configurado
        #     if inviter and config.INVITE_LOG_CHANNEL_ID is not None:
        #         await send_invite_log(member, inviter)
        # except Exception as e:
        #     logger.warning(f"Error obteniendo información de invitación: {e}")
        
    except Exception as e:
        logger.error(f"Error crítico procesando entrada de {member.name}: {type(e).__name__}: {e}")

@bot.event
async def on_member_remove(member):
    goodbye_channel = get_configured_channel(member.guild, config.GOODBYE_CHANNEL_ID, config.GOODBYE_CHANNEL_NAME)
    if goodbye_channel:
        ban_data = bot.recent_bans.pop((member.guild.id, member.id), None)
        if ban_data:
            embed = discord.Embed(
                title="🔨 USUARIO BANEADO",
                description=(
                    f"> **Usuario:** `{member}`\n"
                    f"> **ID:** `{member.id}`\n"
                    f"> **Razón:** `{ban_data['reason']}`\n"
                    f"> **Moderador:** `{ban_data['moderator']}`\n\n"
                    "⛔ El usuario ha sido **baneado permanentemente** del servidor.\n\n"
                    "**NEXUS STOCK** • Sistema de Moderación"
                ),
                color=config.COLOR_EMBED
            )
            embed.set_thumbnail(url=member.display_avatar.url)
            embed.set_footer(text="Nexus Stock © Todos los derechos reservados")
        else:
            embed = discord.Embed(
                title="🔻 NEXUS STOCK",
                description=(
                    f"**{member.display_name}** ha abandonado nuestra comunidad.\n\n"
                    "🖤 Gracias por haber formado parte de **Nexus Stock**.\n\n"
                    "Esperamos volver a verte pronto.\n\n"
                    "📩 ¿Necesitas volver a comprar o solicitar soporte?\n\n"
                    "Nuestras puertas siempre estarán abiertas.\n\n"
                    "**— NEXUS STOCK**\n\n"
                    "🔴 *Quality Services • Trusted Community*"
                ),
                color=config.COLOR_EMBED
            )
            embed.set_thumbnail(url=member.display_avatar.url)
            embed.set_footer(text="Nexus Stock © Todos los derechos reservados")
        embed.timestamp = discord.utils.utcnow()
        await goodbye_channel.send(embed=embed)
    else:
        logger.warning(
            f"No se encontró el canal de despedidas en {member.guild.name}. "
            f"Nombre configurado: {config.GOODBYE_CHANNEL_NAME}"
        )

async def get_inviter(member):
    """Obtiene información sobre quién invitó al miembro"""
    try:
        # Obtener todas las invitaciones del servidor
        invites = await member.guild.invites()
        
        # Guardar los usos actuales de cada invitación
        if not hasattr(bot, 'invite_uses'):
            bot.invite_uses = {}
        
        inviter = None
        
        # Comparar con los usos guardados para encontrar cuál se usó
        for invite in invites:
            if invite.inviter.id not in bot.invite_uses:
                bot.invite_uses[invite.inviter.id] = invite.uses
            
            if invite.uses > bot.invite_uses[invite.inviter.id]:
                inviter = invite.inviter
                bot.invite_uses[invite.inviter.id] = invite.uses
                break
        
        # Actualizar todos los usos
        for invite in invites:
            bot.invite_uses[invite.inviter.id] = invite.uses
        
        return inviter
        
    except discord.Forbidden:
        print("No tengo permisos para ver las invitaciones del servidor")
        return None
    except Exception as e:
        print(f"Error al obtener inviter: {e}")
        return None

async def send_invite_log(member, inviter):
    """Envía un mensaje al canal de logs cuando alguien invita a un nuevo miembro"""
    try:
        # Crear ID único para esta invitación
        invite_key = f"{member.guild.id}_{member.id}_{inviter.id}"
        
        # Verificar si ya se envió el mensaje de invitación
        if invite_key in bot.invite_sent:
            return  # Ya se procesó, evitar duplicados
        
        # Marcar como procesado inmediatamente
        bot.invite_sent.add(invite_key)
        
        invite_channel = member.guild.get_channel(config.INVITE_LOG_CHANNEL_ID)
        
        if invite_channel is None:
            print(f"No se encontró el canal de logs de invitaciones con ID {config.INVITE_LOG_CHANNEL_ID}")
            return
        
        # Crear embed de invitación
        embed = discord.Embed(
            title="Nueva Invitación",
            description=f"**{inviter.mention}** ha invitado a **{member.mention}** al servidor.",
            color=config.COLOR_EMBED
        )
        
        embed.add_field(
            name="Información de la Invitación",
            value=f"**Invitado por:** {inviter.name}#{inviter.discriminator}\n**Nuevo miembro:** {member.name}#{member.discriminator}\n**Total de miembros:** {member.guild.member_count}",
            inline=False
        )
        
        embed.add_field(
            name="Estadísticas del Invitador",
            value=f"**ID del invitador:** {inviter.id}\n**Se unió el:** {inviter.joined_at.strftime('%d/%m/%Y') if hasattr(inviter, 'joined_at') and inviter.joined_at else 'N/A'}",
            inline=True
        )
        
        embed.add_field(
            name="Rol del Invitador",
            value=f"**Roles:** {len(inviter.roles)} roles\n**Rol principal:** {inviter.top_role.name}",
            inline=True
        )
        
        embed.set_thumbnail(url=member.display_avatar.url)
        embed.set_footer(text=f"NexusStore © Todos los derechos reservados")
        embed.timestamp = discord.utils.utcnow()
        
        await invite_channel.send(embed=embed)
        print(f"Log de invitación enviado: {inviter.name} invitó a {member.name}")
        
    except discord.Forbidden:
        print(f"No tengo permisos para enviar mensajes al canal de logs de invitaciones")
    except Exception as e:
        print(f"Error al enviar log de invitación: {type(e).__name__}: {e}")

@bot.tree.command(name="panel_tickets", description="Muestra el panel de soporte para abrir tickets")
@has_admin_role()
async def panel_tickets(interaction: discord.Interaction):
    """Muestra el panel de soporte para abrir tickets"""
    await interaction.response.defer(ephemeral=True)
    print(f"Ejecutando panel_tickets por: {interaction.user.name}")
    
    # Crear el embed con el color personalizado
    embed = discord.Embed(
        title="Nexus Stock • Tienda Oficial",
        description=config.TICKET_PANEL_MESSAGE,
        color=config.COLOR_EMBED
    )
    embed.set_thumbnail(url=config.TICKET_PANEL_IMAGE)
    embed.set_image(url=config.TICKET_PANEL_BANNER)
    
    # Añadir footer
    embed.set_footer(text=config.TICKET_PANEL_FOOTER)
    
    view = TicketPanelSelectView()
    
    # Enviar el mensaje al canal
    await interaction.channel.send(embed=embed, view=view)
    await interaction.followup.send("Panel de tickets enviado correctamente", ephemeral=True)

async def send_account_publish_preview(
    interaction,
    publisher_id,
    guild_id,
    target_channel,
    photos,
    title,
    description,
    price,
    delivery_method,
    guarantee,
    guarantee_duration,
):
    try:
        photo_contents = [await photo.read() for photo in photos]
        page_images = await asyncio.to_thread(
            build_account_gallery_pages,
            photo_contents,
            title,
            description,
            price,
            delivery_method,
            guarantee,
            guarantee_duration,
        )
    except (discord.HTTPException, OSError, ValueError, Image.DecompressionBombError) as error:
        logger.exception(f"No pude preparar las imágenes de la cuenta '{title}': {error}")
        await interaction.followup.send(
            "No pude procesar una de las imágenes. Verifica que sean imágenes válidas y vuelve a intentarlo.",
            ephemeral=True,
        )
        return

    embed = discord.Embed(color=config.COLOR_EMBED)
    embed.set_image(url="attachment://account-page-1.jpg")
    listing_data = {
        "guild_id": guild_id,
        "channel_id": target_channel.id,
        "publisher_id": publisher_id,
        "title": title,
        "description": description,
        "price": price,
        "delivery_method": delivery_method,
        "guarantee": guarantee,
        "guarantee_duration": guarantee_duration,
        "characteristics": "",
    }

    await interaction.followup.send(
        content=(
            f"Previsualiza la publicación en {target_channel.mention}. "
            "Confírmala para publicarla o cancélala para descartarla."
        ),
        embed=embed,
        view=AccountPublishPreviewView(
            publisher_id,
            target_channel,
            embed,
            page_images,
            listing_data,
        ),
        file=discord.File(
            io.BytesIO(page_images[0]),
            filename="account-page-1.jpg",
        ),
        ephemeral=True,
    )


class AccountGuaranteeDurationModal(discord.ui.Modal):
    def __init__(
        self,
        publisher_id,
        guild_id,
        target_channel,
        photos,
        title,
        description,
        price,
        delivery_method,
    ):
        super().__init__(title="Duración de la garantía", timeout=300)
        self.duration_input = discord.ui.TextInput(
            label="¿De cuánto tiempo?",
            placeholder="Ejemplo: una semana o 3 días",
            max_length=100,
        )
        self.add_item(self.duration_input)
        self.publisher_id = publisher_id
        self.guild_id = guild_id
        self.target_channel = target_channel
        self.photos = photos
        self.account_title = title
        self.account_description = description
        self.account_price = price
        self.delivery_method = delivery_method

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.user.id != self.publisher_id:
            await interaction.response.send_message(
                "Solo quien inició la publicación puede continuar.",
                ephemeral=True,
            )
            return

        guarantee_duration = self.duration_input.value.strip()
        if not guarantee_duration:
            await interaction.response.send_message(
                "Escribe cuánto dura la garantía.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        await send_account_publish_preview(
            interaction,
            publisher_id=self.publisher_id,
            guild_id=self.guild_id,
            target_channel=self.target_channel,
            photos=self.photos,
            title=self.account_title,
            description=self.account_description,
            price=self.account_price,
            delivery_method=self.delivery_method,
            guarantee=True,
            guarantee_duration=guarantee_duration,
        )


@bot.tree.command(name="publicar_cuenta", description="Publica una cuenta disponible para comprar")
@app_commands.guild_only()
@has_account_publish_permission()
@app_commands.choices(
    garantia=[
        app_commands.Choice(name="Sí", value="si"),
        app_commands.Choice(name="No", value="no"),
    ]
)
@app_commands.describe(
    titulo="Nombre de la cuenta o producto",
    precio="Precio, por ejemplo $5 USD",
    descripcion="Detalles de la cuenta",
    metodo_entrega="Cómo se realizará la entrega",
    garantia="Selecciona si esta cuenta incluye garantía",
    canal="Canal donde se publicará la cuenta",
    foto1="Foto principal (obligatoria)",
    foto2="Foto adicional (opcional)",
    foto3="Foto adicional (opcional)",
    foto4="Foto adicional (opcional)",
    foto5="Foto adicional (opcional)",
    foto6="Foto adicional (opcional)",
    foto7="Foto adicional (opcional)",
)
async def publicar_cuenta(
    interaction: discord.Interaction,
    titulo: str,
    precio: str,
    descripcion: str,
    metodo_entrega: str,
    garantia: app_commands.Choice[str],
    canal: discord.TextChannel,
    foto1: discord.Attachment,
    foto2: Optional[discord.Attachment] = None,
    foto3: Optional[discord.Attachment] = None,
    foto4: Optional[discord.Attachment] = None,
    foto5: Optional[discord.Attachment] = None,
    foto6: Optional[discord.Attachment] = None,
    foto7: Optional[discord.Attachment] = None,
):
    if not titulo.strip() or len(titulo) > 256:
        await interaction.response.send_message(
            "El título debe tener entre 1 y 256 caracteres.",
            ephemeral=True,
        )
        return
    if not precio.strip() or len(precio) > 100:
        await interaction.response.send_message(
            "El precio debe tener entre 1 y 100 caracteres.",
            ephemeral=True,
        )
        return
    if not descripcion.strip() or len(descripcion) > 1000:
        await interaction.response.send_message(
            "La descripción debe tener entre 1 y 1,000 caracteres.",
            ephemeral=True,
        )
        return
    if not metodo_entrega.strip() or len(metodo_entrega) > 200:
        await interaction.response.send_message(
            "El método de entrega debe tener entre 1 y 200 caracteres.",
            ephemeral=True,
        )
        return
    bot_member = interaction.guild.me
    permissions = canal.permissions_for(bot_member) if bot_member else None
    if (
        permissions is None
        or not permissions.view_channel
        or not permissions.send_messages
        or not permissions.embed_links
        or not permissions.attach_files
    ):
        await interaction.response.send_message(
            "Necesito permisos para ver el canal, enviar mensajes, insertar enlaces e incluir archivos.",
            ephemeral=True,
        )
        return

    photos = [
        photo
        for photo in (foto1, foto2, foto3, foto4, foto5, foto6, foto7)
        if photo is not None
    ]
    allowed_extensions = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
    for photo in photos:
        extension = os.path.splitext(photo.filename)[1].lower()
        if not (
            (photo.content_type and photo.content_type.startswith("image/"))
            or extension in allowed_extensions
        ):
            await interaction.response.send_message(
                f"`{photo.filename}` no parece ser una imagen compatible. Usa PNG, JPG, GIF o WEBP.",
                ephemeral=True,
            )
            return

    guarantee_value = garantia.value == "si"
    if guarantee_value:
        await interaction.response.send_modal(
            AccountGuaranteeDurationModal(
                publisher_id=interaction.user.id,
                guild_id=interaction.guild.id,
                target_channel=canal,
                photos=photos,
                title=titulo.strip(),
                description=descripcion.strip(),
                price=precio.strip(),
                delivery_method=metodo_entrega.strip(),
            )
        )
        return

    await interaction.response.defer(ephemeral=True, thinking=True)
    await send_account_publish_preview(
        interaction,
        publisher_id=interaction.user.id,
        guild_id=interaction.guild.id,
        target_channel=canal,
        photos=photos,
        title=titulo.strip(),
        description=descripcion.strip(),
        price=precio.strip(),
        delivery_method=metodo_entrega.strip(),
        guarantee=False,
        guarantee_duration="",
    )

@bot.tree.command(name="publicar_reglas", description="Publica las reglas oficiales en este canal")
@has_admin_role()
async def publicar_reglas(interaction: discord.Interaction):
    rules_embed = discord.Embed(
        description=config.RULES_MESSAGE,
        color=config.COLOR_EMBED
    )
    rules_embed.set_footer(text="NexusStore © Todos los derechos reservados")
    await interaction.channel.send(
        embed=rules_embed,
        allowed_mentions=discord.AllowedMentions(everyone=True)
    )
    await interaction.response.send_message("Reglas publicadas correctamente.", ephemeral=True)

@bot.tree.command(name="info_miembro", description="Muestra datos de perfil disponibles de un miembro")
@app_commands.guild_only()
@has_co_admin_access()
@app_commands.describe(usuario="Miembro del servidor que quieres consultar")
async def info_miembro(interaction: discord.Interaction, usuario: discord.Member):
    await interaction.response.send_message(
        embed=build_member_info_embed(usuario),
        ephemeral=True,
    )

@bot.tree.command(name="banear", description="Banea permanentemente a un usuario del servidor")
@has_co_admin_access()
@app_commands.describe(usuario="Usuario que será baneado", razon="Motivo del baneo")
async def banear(interaction: discord.Interaction, usuario: discord.Member, razon: str):
    """Banea a un miembro y prepara el aviso en el canal de despedidas."""
    if usuario == interaction.user:
        await interaction.response.send_message("No puedes banearte a ti mismo.", ephemeral=True)
        return

    if usuario == interaction.guild.owner:
        await interaction.response.send_message("No puedes banear al dueño del servidor.", ephemeral=True)
        return

    co_admin_role = get_co_admin_role(interaction.guild)
    if (
        interaction.user.id != interaction.guild.owner_id
        and co_admin_role is not None
        and co_admin_role in usuario.roles
    ):
        await interaction.response.send_message(
            "Solo el dueño del servidor puede banear a un miembro del rol Admin.",
            ephemeral=True,
        )
        return

    bot_member = interaction.guild.me
    if bot_member and usuario.top_role >= bot_member.top_role:
        await interaction.response.send_message(
            "No puedo banear a ese usuario porque su rol está igual o por encima del mío.",
            ephemeral=True
        )
        return

    bot.recent_bans[(interaction.guild.id, usuario.id)] = {
        "reason": razon,
        "moderator": interaction.user,
    }
    try:
        await usuario.ban(reason=f"{razon} | Moderador: {interaction.user}")
    except discord.Forbidden:
        bot.recent_bans.pop((interaction.guild.id, usuario.id), None)
        await interaction.response.send_message(
            "No tengo permisos para banear a ese usuario.",
            ephemeral=True
        )
        return

    await interaction.response.send_message(
        f"✅ {usuario} fue baneado permanentemente. El aviso se publicó en despedidas.",
        ephemeral=True
    )

@bot.tree.command(name="timeout", description="Silencia temporalmente a un usuario")
@has_co_admin_access()
@app_commands.describe(
    usuario="Usuario que recibirá el timeout",
    duracion="Duración del timeout (ej. 10m, 2h, 1d)",
    razon="Motivo del timeout (opcional)"
)
async def timeout_cmd(
    interaction: discord.Interaction,
    usuario: discord.Member,
    duracion: str,
    razon: Optional[str] = "No especificado"
):
    """Aplica un timeout temporal a un miembro."""
    if usuario == interaction.user:
        await interaction.response.send_message("No puedes ponerte timeout a ti mismo.", ephemeral=True)
        return

    if usuario == interaction.guild.owner:
        await interaction.response.send_message("No puedes ponerle timeout al dueño del servidor.", ephemeral=True)
        return

    co_admin_role = get_co_admin_role(interaction.guild)
    if (
        interaction.user.id != interaction.guild.owner_id
        and co_admin_role is not None
        and co_admin_role in usuario.roles
    ):
        await interaction.response.send_message(
            "Solo el dueño del servidor puede aplicar timeout a un miembro del rol Admin.",
            ephemeral=True,
        )
        return

    bot_member = interaction.guild.me
    if bot_member and usuario.top_role >= bot_member.top_role:
        await interaction.response.send_message(
            "No puedo aplicar timeout a ese usuario porque su rol está igual o por encima del mío.",
            ephemeral=True
        )
        return

    seconds = parse_duration(duracion)
    if not seconds:
        await interaction.response.send_message(
            "Formato de duración inválido. Usa s (segundos), m (minutos), h (horas) o d (días). Ej. `10m`, `2h`.",
            ephemeral=True
        )
        return

    if seconds > 28 * 86400:
        await interaction.response.send_message("El timeout máximo permitido por Discord es de 28 días.", ephemeral=True)
        return

    try:
        await usuario.timeout(
            timedelta(seconds=seconds),
            reason=f"{razon} | Moderador: {interaction.user}"
        )
    except discord.Forbidden:
        await interaction.response.send_message("No tengo permisos para aplicar timeout a ese usuario.", ephemeral=True)
        return

    await send_mod_log(interaction.guild, usuario, f"TIMEOUT {format_vote_duration(seconds)}", razon)
    await interaction.response.send_message(
        f"✅ {usuario} recibió timeout por `{format_vote_duration(seconds)}`. Razón: {razon}",
        ephemeral=True
    )

def is_protected_channel_for_co_admin(channel):
    if channel.category and channel.category.name.upper() == "TICKETS":
        return True
    if channel.topic and "ticket_owner_id:" in channel.topic:
        return True

    protected_names = {
        value
        for name, value in vars(config).items()
        if name.endswith("_CHANNEL_NAME") and isinstance(value, str) and value
    }
    protected_ids = {
        value
        for name, value in vars(config).items()
        if name.endswith("_CHANNEL_ID") and isinstance(value, int)
    }
    protected_names.update(
        channel_config["name"]
        for channel_config in config.VOUCHES_CHANNELS.values()
        if channel_config.get("name")
    )
    protected_ids.update(
        channel_config["id"]
        for channel_config in config.VOUCHES_CHANNELS.values()
        if isinstance(channel_config.get("id"), int)
    )
    return channel.name in protected_names or channel.id in protected_ids

@bot.tree.command(name="crear_canal", description="Crea un canal de texto")
@app_commands.describe(nombre="Nombre del nuevo canal de texto")
@has_co_admin_access()
async def crear_canal(interaction: discord.Interaction, nombre: str):
    if interaction.guild is None:
        await interaction.response.send_message(
            "Este comando solo puede usarse en el servidor.",
            ephemeral=True,
        )
        return
    if not nombre.strip() or len(nombre) > 100:
        await interaction.response.send_message(
            "El nombre debe tener entre 1 y 100 caracteres.",
            ephemeral=True,
        )
        return

    bot_member = interaction.guild.me
    if not bot_member:
        await interaction.response.send_message(
            "No pude verificar los permisos del bot.",
            ephemeral=True,
        )
        return
    if not bot_member.guild_permissions.manage_channels:
        await interaction.response.send_message(
            "El bot necesita el permiso Gestionar canales para crear canales.",
            ephemeral=True,
        )
        return

    try:
        channel = await interaction.guild.create_text_channel(
            name=nombre.strip(),
            reason=f"Canal creado por {interaction.user}",
        )
    except discord.Forbidden:
        await interaction.response.send_message(
            "Discord no permitió crear el canal. Revisa el permiso del bot.",
            ephemeral=True,
        )
        return
    except discord.HTTPException as error:
        await interaction.response.send_message(
            f"No se pudo crear el canal: {error}",
            ephemeral=True,
        )
        return

    await interaction.response.send_message(
        f"Canal creado: {channel.mention}",
        ephemeral=True,
    )

@bot.tree.command(name="editar_canal", description="Cambia el nombre o tema de un canal de texto")
@app_commands.describe(
    canal="Canal que quieres editar",
    nombre="Nuevo nombre (opcional)",
    tema="Nuevo tema (opcional)",
)
@has_co_admin_access()
async def editar_canal(
    interaction: discord.Interaction,
    canal: discord.TextChannel,
    nombre: Optional[str] = None,
    tema: Optional[str] = None,
):
    if nombre is None and tema is None:
        await interaction.response.send_message(
            "Indica un nombre o un tema nuevo.",
            ephemeral=True,
        )
        return
    if nombre is not None and (not nombre.strip() or len(nombre) > 100):
        await interaction.response.send_message(
            "El nombre debe tener entre 1 y 100 caracteres.",
            ephemeral=True,
        )
        return
    if tema is not None and len(tema) > 1024:
        await interaction.response.send_message(
            "El tema no puede superar los 1024 caracteres.",
            ephemeral=True,
        )
        return
    if (
        interaction.user.id != interaction.guild.owner_id
        and is_protected_channel_for_co_admin(canal)
    ):
        await interaction.response.send_message(
            "Ese canal está protegido porque lo usa el bot o pertenece a tickets.",
            ephemeral=True,
        )
        return
    bot_member = interaction.guild.me
    if not bot_member or not bot_member.guild_permissions.manage_channels:
        await interaction.response.send_message(
            "El bot necesita el permiso Gestionar canales para editar canales.",
            ephemeral=True,
        )
        return

    try:
        await canal.edit(
            name=nombre.strip() if nombre is not None else canal.name,
            topic=tema if tema is not None else canal.topic,
            reason=f"Canal editado por {interaction.user}",
        )
    except discord.Forbidden:
        await interaction.response.send_message(
            "Discord no permitió editar el canal. Revisa el permiso del bot.",
            ephemeral=True,
        )
        return
    except discord.HTTPException as error:
        await interaction.response.send_message(
            f"No se pudo editar el canal: {error}",
            ephemeral=True,
        )
        return

    await interaction.response.send_message(
        f"Canal actualizado: {canal.mention}",
        ephemeral=True,
    )

def build_nexus_ath_embed():
    return discord.Embed(
        title="🔴 ATH MÓVIL",
        description=(
            "━━━━━━━━━━━━━━━━━━━━\n\n"
            "📱 **NÚMERO DE TELÉFONO**\n"
            f"`{config.ATH_NEXUS_PHONE}`\n\n"
            "👤 **NOMBRE DE ATH MÓVIL**\n"
            f"`{config.ATH_NEXUS_NAME}`\n\n"
            "⚠️ **NOTA IMPORTANTE**\n"
            "Al realizar el pago, **envía únicamente el dinero**.\n"
            "❌ **NO escribas ninguna nota, mensaje o comentario** junto al pago.\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "🔴 **NEXUS PAYMENTS**"
        ),
        color=config.COLOR_EMBED,
    )


def build_noxy_ath_embed():
    return discord.Embed(
        title="🟢 ATH MÓVIL",
        description=(
            "━━━━━━━━━━━━━━━━━━━━\n\n"
            "📱 **NÚMERO DE TELÉFONO**\n"
            f"`{config.ATH_NOXY_PHONE}`\n\n"
            "👤 **NOMBRE DE ATH MÓVIL**\n"
            f"`{config.ATH_NOXY_NAME}`\n\n"
            "⚠️ **NOTA IMPORTANTE**\n"
            "Al realizar el pago, **envía únicamente el dinero**.\n"
            "❌ **NO escribas ninguna nota, mensaje o comentario** junto al pago.\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "🟢 **NOXY ATH**"
        ),
        color=0x2ECC71,
    )


class ATHPaymentSelectionView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=180)

    @discord.ui.button(label="NEXUS", style=discord.ButtonStyle.danger, emoji="🔴")
    async def select_nexus(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(
            content=None,
            embed=build_nexus_ath_embed(),
            view=None,
        )

    @discord.ui.button(label="NOXY", style=discord.ButtonStyle.success, emoji="🟢")
    async def select_noxy(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(
            content=None,
            embed=build_noxy_ath_embed(),
            view=None,
        )


@bot.tree.command(name="ath", description="Muestra la información oficial de pago por ATH Móvil")
async def ath_pago(interaction: discord.Interaction):
    allowed_role_names = {"admin", "admins", "administrador", "administradores", "staff", "founder", "founders", "fundador", "fundadores", "creator", "creators", "creador", "creadores"}
    co_admin_role = get_co_admin_role(interaction.guild) if interaction.guild else None
    normalized_roles = {
        re.sub(r"[^a-z0-9]", "", role.name.casefold())
        for role in getattr(interaction.user, "roles", [])
        if role != co_admin_role
    }
    is_allowed = (
        interaction.guild is not None
        and (
            interaction.user.id == interaction.guild.owner_id
            or (co_admin_role is not None and co_admin_role in interaction.user.roles)
            or interaction.user.guild_permissions.administrator
            or interaction.user.guild_permissions.manage_guild
            or any(allowed in role_name for role_name in normalized_roles for allowed in allowed_role_names)
        )
    )
    if not is_allowed:
        await interaction.response.send_message("❌ Este comando es solo para Admins y Staff.", ephemeral=True)
        return

    await interaction.response.send_message(
        content="💳 **¿QUÉ ATH MÓVIL DESEAS UTILIZAR?**",
        view=ATHPaymentSelectionView(),
    )

@bot.tree.command(name="nexusfn", description="Publica el anuncio oficial de NexusFN Checker")
@has_admin_role()
async def nexusfn(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)

    base_dir = os.path.dirname(os.path.abspath(__file__))
    files = []
    missing = []
    for image_name in config.NEXUSFN_IMAGES:
        image_path = os.path.join(base_dir, image_name)
        if os.path.isfile(image_path):
            files.append(discord.File(image_path))
        else:
            missing.append(image_name)

    embed = discord.Embed(description=config.NEXUSFN_MESSAGE, color=config.COLOR_EMBED)
    embed.set_footer(text="Nexus Stock © Todos los derechos reservados")
    await interaction.channel.send(
        content="@everyone",
        embed=embed,
        files=files,
        allowed_mentions=discord.AllowedMentions(everyone=True)
    )

    confirmation = "✅ Anuncio de NexusFN publicado."
    if missing:
        confirmation += f"\n⚠️ No encontré estas imágenes y no se adjuntaron: {', '.join(missing)}"
    await interaction.followup.send(confirmation, ephemeral=True)

@bot.command(name="embed")
@has_admin_role_prefix()
async def embed_cmd(ctx, titulo: str, *, resto: str):
    """Crea un embed personalizado. Uso: !embed "TITULO" descripcion url_banner"""
    partes = resto.rsplit(" ", 1)
    # Detectar si la última parte es una URL de imagen
    if len(partes) == 2 and (partes[1].startswith("http://") or partes[1].startswith("https://")):
        descripcion = partes[0]
        banner_url = partes[1]
    else:
        descripcion = resto
        banner_url = None

    embed = discord.Embed(
        title=titulo,
        description=descripcion,
        color=config.COLOR_EMBED
    )
    if banner_url:
        embed.set_image(url=banner_url)
    embed.set_footer(text="NexusStore © Todos los derechos reservados")
    embed.timestamp = discord.utils.utcnow()

    await ctx.send(embed=embed)
    try:
        await ctx.message.delete()
    except:
        pass

@bot.command(name="dmall")
@has_admin_role_prefix()
async def dmall(ctx):
    """Envía un mensaje por DM a todos los miembros del servidor con el banner especificado."""
    embed = discord.Embed(
        title="**¡ATENCIÓN A TODA LA COMUNIDAD DE NEXUS STORE!**",
        description=(
            "**¡Pon tu Dm** \n\n"
        ),
        color=config.COLOR_EMBED
    )
    sent = 0
    failed = 0
    for member in ctx.guild.members:
        if member.bot:
            continue
        try:
            await member.send(embed=embed)
            sent += 1
        except discord.Forbidden:
            failed += 1
        except Exception as e:
            logger.error(f"Error enviando DM a {member}: {e}")
            failed += 1
    await ctx.send(f"✅ Mensaje enviado a {sent} usuarios. No se pudieron enviar a {failed} usuarios (DMs desactivados).")

@bot.tree.command(name="cerrar", description="Cierra el ticket actual")
async def cerrar_ticket(interaction: discord.Interaction):
    """Cierra el ticket actual"""
    # Verificar si el canal es un ticket
    if not (interaction.channel.name.startswith(("ticket-", "🎫")) or 
            (interaction.channel.category and interaction.channel.category.name.upper() == "TICKETS")):
        await interaction.response.send_message("❌ Este comando solo puede usarse en canales de tickets.", ephemeral=True)
        return
    
    # Verificar permisos
    allowed_role_names = {"founder", "creator", "admin", "bots", "staff"}
    user_role_names = {
        re.sub(r"[^a-z0-9]", "", role.name.lower())
        for role in interaction.user.roles
    }
    can_close_ticket = (
        interaction.user.id == interaction.guild.owner_id
        or interaction.user.guild_permissions.administrator
        or any(
            allowed_name in role_name
            for role_name in user_role_names
            for allowed_name in allowed_role_names
        )
    )
    
    if not can_close_ticket:
        await interaction.response.send_message("❌ Solo Owner, Founder, Creator, Admin, Bots o Staff puede cerrar tickets.", ephemeral=True)
        return
    
    await interaction.response.send_message("🔒 El ticket se cerrará y este canal se eliminará en 5 segundos...")
    
    # Embed de cierre
    close_embed = discord.Embed(
        title="Ticket Cerrado | Nexus Store",
        description=(
            f"**Este ticket ha sido cerrado por {interaction.user.mention}.**\n\n"
            f"Gracias por contactar con el equipo de Nexus Store.\n"
            f"Si necesitas ayuda nuevamente, no dudes en abrir un nuevo ticket.\n\n"
            f"*Nexus Store — Manteniendo la comunidad segura y organizada.*"
        ),
        color=config.COLOR_EMBED
    )
    close_embed.set_footer(text="NexusStore © Todos los derechos reservados")
    close_embed.timestamp = discord.utils.utcnow()
    await interaction.channel.send(embed=close_embed)
    await asyncio.sleep(5)
    try:
        await interaction.channel.delete()
    except Exception as e:
        await interaction.followup.send(f"Error al eliminar el canal: {e}", ephemeral=True)

@bot.tree.command(name="vouch", description="Publica un vouch con cliente, vendedor, comentario y foto de la compra")
@has_voucher_permission()
@app_commands.describe(
    cliente="Cliente que compró la cuenta",
    vendedor="Vendedor de la cuenta",
    producto="Producto comprado", 
    comentario="Comentario sobre la compra (ej. 10 de 10)",
    imagen="Foto o captura de la compra"
)
async def vouch(
    interaction: discord.Interaction, 
    cliente: discord.Member,
    vendedor: discord.Member,
    producto: str, 
    comentario: str,
    imagen: discord.Attachment
):
    await interaction.response.defer(ephemeral=True)

    seller_names= [vendedor.name, vendedor.display_name]
    seller_names.extend(role.name for role in vendedor.roles)
    normalized_seller_names = [re.sub(r"[^a-z0-9]", "", name.casefold()) for name in seller_names]
    seller_key = None

    for configured_key, configured_user_id in config.VOUCHES_SELLER_IDS.items():
        if configured_user_id and vendedor.id == configured_user_id:
            seller_key = configured_key
            break
    if seller_key is None and vendedor.id == interaction.guild.owner_id:
        seller_key = "nexus"
    if seller_key is None:
        for configured_key in config.VOUCHES_CHANNELS:
            if any(configured_key in candidate for candidate in normalized_seller_names):
                seller_key = configured_key
                break

    channel_config = config.VOUCHES_CHANNELS.get(seller_key) if seller_key else None
    if channel_config:
        channel = get_configured_channel(interaction.guild, channel_config["id"], channel_config["name"])
    else:
        channel = get_configured_channel(interaction.guild, config.VOUCHES_CHANNEL_ID, config.VOUCHES_CHANNEL_NAME)
    
    if not channel:
        await interaction.followup.send("No existe el canal de vouches configurado para ese vendedor.", ephemeral=True)
        return
    if not imagen.content_type or not imagen.content_type.startswith("image/"):
        await interaction.followup.send("La evidencia debe ser una imagen.", ephemeral=True)
        return
    try:
        image_file = await imagen.to_file()
    except discord.HTTPException as error:
        logger.exception(f"No pude leer la imagen del vouch: {error}")
        await interaction.followup.send("No pude procesar la foto del vouch.", ephemeral=True)
        return
    vouch_number = await get_next_vouch_number(channel)
    embed = discord.Embed(title="⭐ NUEVO VOUCH", color=config.COLOR_EMBED)
    embed.add_field(name="👤 Cliente", value=cliente.mention, inline=False)
    embed.add_field(name="🏪 Vendedor", value=vendedor.mention, inline=False)
    embed.add_field(name="🛒 Producto", value=producto, inline=False)
    embed.add_field(name="💰 Compra", value="Completada", inline=False)
    embed.add_field(name="💬 Comentario", value=f'“{comentario}”', inline=False)
    embed.set_image(url=f"attachment://{image_file.filename}")
    embed.set_footer(text=f"NEXUS • Vouch #{vouch_number}")
    embed.timestamp = discord.utils.utcnow()
    await channel.send(
        content=f"✅ +1 VOUCH • Cliente: {cliente.mention} • Vendedor: {vendedor.mention}",
        embed=embed,
        file=image_file,
        allowed_mentions=discord.AllowedMentions(users=True)
    )
    if counts_as_account_purchase(producto, comentario):
        await register_purchase(
            interaction.guild,
            cliente,
            seller=vendedor.display_name,
            credited_member=vendedor
        )
    await interaction.followup.send(f"✅ Vouch publicado en {channel.mention}.", ephemeral=True)

def resolve_drop_author_key(guild, member) -> Optional[str]:
    """Devuelve 'nexus' o 'noxy' según quién sea el miembro; None si no es ninguno de los dos."""
    if member.id == guild.owner_id:
        return "nexus"
    for seller_key in ("nexus", "noxy"):
        configured_id = config.VOUCHES_SELLER_IDS.get(seller_key)
        if configured_id is not None and member.id == configured_id:
            return seller_key
    names = [member.name, member.display_name, *(role.name for role in getattr(member, "roles", []))]
    if any("noxy" in re.sub(r"[^a-z0-9]", "", name.casefold()) for name in names):
        return "noxy"
    return None

@bot.tree.command(name="vouchdrop", description="Registra un vouch por una cuenta entregada mediante Drop")
@app_commands.describe(
    cliente="Persona que está reclamando su drop",
    autor="Persona que está dropeando la cuenta (Nexus o Noxy)",
    producto="Cuenta o producto que se dropeo y qué incluía",
    comentario="Comentario del cliente (opcional)",
    imagen="Foto o captura de la entrega"
)
async def vouchdrop(
    interaction: discord.Interaction,
    cliente: discord.Member,
    autor: discord.Member,
    producto: str,
    comentario: str,
    imagen: discord.Attachment
):
    guild = interaction.guild
    if guild is None:
        await interaction.response.send_message("Este comando solo puede usarse en el servidor.", ephemeral=True)
        return

    co_admin_role = get_co_admin_role(guild)
    is_co_admin = co_admin_role is not None and co_admin_role in interaction.user.roles
    if resolve_drop_author_key(guild, interaction.user) is None and not is_co_admin:
        await interaction.response.send_message("❌ `/vouchdrop` es solo para Nexus y Noxy.", ephemeral=True)
        return

    seller_key = resolve_drop_author_key(guild, autor)
    if seller_key is None:
        await interaction.response.send_message("❌ El autor del drop debe ser Nexus o Noxy.", ephemeral=True)
        return

    channel_config = config.VOUCHES_CHANNELS[seller_key]
    channel = get_configured_channel(guild, channel_config["id"], channel_config["name"])
    if channel is None:
        await interaction.response.send_message(
            f"No encontré el canal de vouches de {seller_key}. Revisa `{channel_config['name']}`.",
            ephemeral=True
        )
        return
    if not imagen.content_type or not imagen.content_type.startswith("image/"):
        await interaction.response.send_message("La evidencia debe ser una imagen.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)
    try:
        image_file = await imagen.to_file()
    except discord.HTTPException as error:
        logger.exception(f"No pude leer la imagen del vouch de Drop: {error}")
        await interaction.followup.send(
            "No pude procesar la foto del vouch de Drop.",
            ephemeral=True,
        )
        return
    vouch_number = await get_next_vouch_number(channel)
    embed = discord.Embed(
        title="⭐ NUEVO VOUCH",
        color=config.COLOR_EMBED
    )
    embed.add_field(name="👤 Cliente", value=cliente.mention, inline=False)
    embed.add_field(name="🏪 Autor del drop", value=autor.mention, inline=False)
    embed.add_field(name="🎁 Producto", value=producto, inline=False)
    embed.add_field(name="🎁 Drop", value="Completado", inline=False)
    embed.add_field(name="💬 Comentario", value=f'“{comentario}”', inline=False)
    embed.set_image(url=f"attachment://{image_file.filename}")
    embed.set_footer(text=f"NEXUS • Vouch #{vouch_number}")
    embed.timestamp = discord.utils.utcnow()

    await channel.send(
        content=f"✅ +1 VOUCH {autor.mention}",
        embed=embed,
        file=image_file,
        allowed_mentions=discord.AllowedMentions(users=True)
    )
    await interaction.followup.send(f"✅ Vouch de Drop publicado en {channel.mention}.", ephemeral=True)

@bot.tree.command(name="top_compradores", description="Muestra el top de compradores de Nexus Stock")
async def top_compradores(interaction: discord.Interaction):
    reputation = await seed_initial_purchase_counts(interaction.guild)
    top = _top_purchasers(reputation, config.LEADERBOARD_SIZE)
    if not top:
        await interaction.response.send_message("Todavía no hay compras registradas.", ephemeral=True)
        return

    medals = ["🥇", "🥈", "🥉"]
    lines = []
    for index, (uid, count) in enumerate(top, start=1):
        member = await _get_member_for_leaderboard(interaction.guild, int(uid))
        display = member.mention if member else f"Usuario fuera del servidor (`{uid}`)"
        rank_icon = medals[index - 1] if index <= 3 else f"`#{index}`"
        lines.append(f"{rank_icon} {display} — **{count}** cuentas")

    embed = discord.Embed(
        title="🏆 TOP COMPRADORES — NEXUS STOCK",
        description="\n".join(lines),
        color=config.COLOR_EMBED
    )
    embed.set_footer(text="Nexus Stock © Todos los derechos reservados")
    embed.timestamp = discord.utils.utcnow()
    await interaction.response.send_message(embed=embed)

@bot.tree.command(
    name="recuperar_reputacion",
    description="Reconstruye compradores y ventas desde el historial del canal de reputación"
)
@has_admin_role()
async def recuperar_reputacion(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message(
            "Este comando solo puede usarse en el servidor.",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True)
    try:
        messages, users, reputation = await recover_reputation_from_history(interaction.guild)
    except (ValueError, discord.Forbidden, discord.HTTPException) as error:
        await interaction.followup.send(
            f"No pude recuperar la tabla: {error}",
            ephemeral=True,
        )
        return

    if not messages:
        await interaction.followup.send(
            "No encontré registros de compras en el historial del canal. No cambié los datos.",
            ephemeral=True,
        )
        return

    channel = get_configured_channel(
        interaction.guild,
        config.REPUTATION_CHANNEL_ID,
        config.REPUTATION_CHANNEL_NAME,
    )
    try:
        await maybe_announce_leaderboard(
            interaction.guild,
            channel,
            {},
            reputation,
            allowed_mentions=discord.AllowedMentions.none(),
        )
    except discord.HTTPException as error:
        await interaction.followup.send(
            f"Recuperé y guardé los datos, pero Discord no me dejó publicar la tabla: {error}",
            ephemeral=True,
        )
        return

    await interaction.followup.send(
        f"Recuperación completada: revisé {messages} compras y reconstruí los conteos de {users} usuarios/vendedores, conservando los valores más altos.",
        ephemeral=True,
    )


@bot.tree.command(name="enviar_embed", description="Envía un embed al canal actual con estilo NexusStore")
@has_admin_role()
@app_commands.describe(
    titulo="Título del embed",
    descripcion="Descripción del embed"
)
async def send_embed(
    interaction: discord.Interaction,
    titulo: str,
    descripcion: str
):
    """Envía un embed con formato profesional y estilo NexusStore"""
    await interaction.response.defer(ephemeral=True)
    
    try:
        # Verificar permisos del bot
        if not interaction.channel.permissions_for(interaction.guild.me).send_messages:
            embed_error = discord.Embed(
                title="❌ Sin Permisos",
                description="No tengo permisos para enviar mensajes en este canal.",
                color=config.COLOR_EMBED
            )
            embed_error.set_footer(text="NexusStore © Todos los derechos reservados")
            await interaction.followup.send(embed=embed_error, ephemeral=True)
            return
        
        # Crear embed simple y limpio
        embed = discord.Embed(
            title=titulo,
            description=descripcion,
            color=config.COLOR_EMBED  # Color azul #0619D4
        )
        
        embed.set_footer(text="NexusStore © Todos los derechos reservados • Tu destino para recursos de élite")
        embed.timestamp = discord.utils.utcnow()
        
        # Enviar embed al canal
        await interaction.channel.send(embed=embed)
        
        # Confirmación simple al administrador
        await interaction.followup.send("✅ Embed enviado correctamente.", ephemeral=True)
        
    except Exception as e:
        logger.error(f"Error en enviar_embed: {e}")
        error_embed = discord.Embed(
            title="❌ Error",
            description=f"No se pudo enviar el embed: {type(e).__name__}",
            color=config.COLOR_EMBED
        )
        error_embed.set_footer(text="NexusStore © Todos los derechos reservados")
        await interaction.followup.send(error_embed, ephemeral=True)

@bot.command(name="enviar_embed", help="Envía un embed con formato profesional y estilo NexusStore. Uso: !enviar_embed \"Título\" Descripción")
@has_admin_role_prefix()
async def prefix_enviar_embed(ctx, titulo: str, *, descripcion: str):
    """Envía un embed con formato profesional y estilo NexusStore"""
    try:
        # Verificar permisos del bot
        if not ctx.channel.permissions_for(ctx.guild.me).send_messages:
            return
        
        embed = discord.Embed(
            title=titulo,
            description=descripcion,
            color=config.COLOR_EMBED  # Color azul #0619D4
        )
        embed.set_footer(text="NexusStore © Todos los derechos reservados • Tu destino para recursos de élite")
        embed.timestamp = discord.utils.utcnow()
        
        await ctx.send(embed=embed)
    except Exception as e:
        logger.error(f"Error en enviar_embed (prefijo): {e}")

@prefix_enviar_embed.error
async def embed_commands_error(ctx, error):
    if isinstance(error, commands.CheckFailure):
        admin_role = ctx.guild.get_role(config.ADMIN_ROLE_ID) if config.ADMIN_ROLE_ID else None
        role_name = admin_role.name if admin_role else "Administrador"
        embed = discord.Embed(
            title="Rol Requerido",
            description=f"Necesitas el rol **{role_name}** para usar este comando.",
            color=config.COLOR_EMBED
        )
        embed.set_footer(text="NexusStore © Todos los derechos reservados")
        await ctx.send(embed=embed, delete_after=10)
    elif isinstance(error, commands.MissingRequiredArgument):
        embed = discord.Embed(
            title="Argumento Faltante",
            description=f"Uso correcto del comando:\n`{config.PREFIX}{ctx.command.name} \"Título\" Descripción`\n\n*Nota: Recuerda poner el título entre comillas si contiene espacios.*",
            color=config.COLOR_EMBED
        )
        embed.set_footer(text="NexusStore © Todos los derechos reservados")
        await ctx.send(embed=embed, delete_after=10)
    else:
        logger.error(f"Error en comando de prefijo: {error}")

def format_vote_duration(seconds: int) -> str:
    if seconds >= 86400:
        return f"{seconds // 86400}d"
    if seconds >= 3600:
        return f"{seconds // 3600}h"
    if seconds >= 60:
        return f"{seconds // 60}m"
    return f"{seconds}s"


def survey_chart_filename(survey_id):
    return f"survey-{survey_id}-progress.gif"


def build_survey_chart_embed(survey):
    embed = discord.Embed()
    embed.set_image(url=f"attachment://{survey_chart_filename(survey['survey_id'])}")
    return embed


def _survey_font(size, bold=False):
    font_paths = (
        (r"C:\Windows\Fonts\arialbd.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
        if bold
        else (r"C:\Windows\Fonts\arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
    )
    for path in font_paths:
        if os.path.isfile(path):
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def render_survey_chart(survey, previous_counts=None):
    width = 760
    side_padding = 24
    row_height = 48
    bar_height = 12
    top_padding = 18
    height = top_padding * 2 + max(1, len(survey["options"])) * row_height
    background = (43, 45, 49)
    track_color = (64, 66, 73)
    gradient_start = (127, 29, 29)
    gradient_end = (220, 38, 38)

    label_font = _survey_font(18, bold=True)
    stat_font = _survey_font(16)
    bar_width = width - side_padding * 2
    gradient = Image.new("RGB", (bar_width, bar_height))
    gradient_draw = ImageDraw.Draw(gradient)
    for x in range(bar_width):
        ratio = x / max(1, bar_width - 1)
        color = tuple(
            round(start + (end - start) * ratio)
            for start, end in zip(gradient_start, gradient_end)
        )
        gradient_draw.line((x, 0, x, bar_height), fill=color)

    target_ratios = [
        count / survey["total_votes"] if survey["total_votes"] else 0
        for count in survey["counts"]
    ]
    if previous_counts is None or survey["ended"]:
        previous_ratios = target_ratios
    else:
        previous_total = sum(previous_counts)
        previous_ratios = [
            count / previous_total if previous_total else 0
            for count in previous_counts
        ]
    animate = (
        previous_counts is not None
        and not survey["ended"]
        and previous_counts != survey["counts"]
    )
    frame_count = 10 if animate else 1
    frames = []

    for frame_index in range(frame_count):
        frame = Image.new("RGB", (width, height), background)
        draw = ImageDraw.Draw(frame)
        progress = (frame_index + 1) / frame_count
        eased = 1 - (1 - progress) ** 3

        for index, option in enumerate(survey["options"]):
            y = top_padding + index * row_height
            votes = survey["counts"][index]
            percentage = target_ratios[index] * 100
            label = f"{index + 1}. {option}"
            stats = f"{votes} {'votos' if votes != 1 else 'voto'}  |  {percentage:.1f}%"
            stats_width = draw.textlength(stats, font=stat_font)
            max_label_width = width - side_padding * 2 - stats_width - 20
            while label and draw.textlength(label, font=label_font) > max_label_width:
                label = label[:-2].rstrip() + "…"

            draw.text(
                (side_padding, y),
                label,
                fill=(239, 239, 242),
                font=label_font,
            )
            draw.text(
                (width - side_padding - stats_width, y + 1),
                stats,
                fill=(198, 199, 204),
                font=stat_font,
            )

            bar_y = y + 27
            draw.rounded_rectangle(
                (
                    side_padding,
                    bar_y,
                    width - side_padding,
                    bar_y + bar_height,
                ),
                radius=bar_height // 2,
                fill=track_color,
            )
            ratio = previous_ratios[index] + (
                target_ratios[index] - previous_ratios[index]
            ) * eased
            fill_width = round(bar_width * ratio)
            if fill_width > 0:
                mask = Image.new("L", (bar_width, bar_height), 0)
                mask_draw = ImageDraw.Draw(mask)
                mask_draw.rounded_rectangle(
                    (0, 0, min(fill_width, bar_width), bar_height - 1),
                    radius=bar_height // 2,
                    fill=255,
                )
                frame.paste(gradient, (side_padding, bar_y), mask)

        frames.append(frame)

    output = io.BytesIO()
    durations = [55] * (len(frames) - 1) + [3000]
    duration = durations if len(frames) > 1 else durations[0]
    frames[0].save(
        output,
        format="GIF",
        save_all=len(frames) > 1,
        append_images=frames[1:],
        duration=duration,
        disposal=2,
        optimize=False,
    )
    output.seek(0)
    return output


async def create_survey_chart_file(survey, previous_counts=None):
    chart_bytes = await asyncio.to_thread(render_survey_chart, survey, previous_counts)
    return discord.File(
        chart_bytes,
        filename=survey_chart_filename(survey["survey_id"]),
    )


def build_survey_message_embeds(survey):
    return [build_survey_embed(survey), build_survey_chart_embed(survey)]


async def update_survey_message(survey, message=None, previous_counts=None, view=None):
    channel = bot.get_channel(survey["channel_id"])
    if channel is None:
        channel = await bot.fetch_channel(survey["channel_id"])
    if message is None:
        message = await channel.fetch_message(survey["message_id"])

    chart_file = await create_survey_chart_file(survey, previous_counts)
    chart_filename = survey_chart_filename(survey["survey_id"])
    attachments = [
        attachment
        for attachment in message.attachments
        if attachment.filename != chart_filename
    ]
    edit_options = {
        "embeds": build_survey_message_embeds(survey),
        "attachments": [*attachments, chart_file],
    }
    if view is not None:
        edit_options["view"] = view
    await message.edit(**edit_options)


def build_survey_embed(survey):
    ended = survey["ended"]
    status = "🔒 **FINALIZADA**" if ended else "🟢 **ACTIVA**"
    description = f"\u200b\n{status}\n\n**{survey['question'].upper()}**"
    if ended:
        highest = max(survey["counts"], default=0)
        if highest == 0:
            description += "\n\n📊 **No se registraron votos.**"
        else:
            winners = [
                survey["options"][index]
                for index, count in enumerate(survey["counts"])
                if count == highest
            ]
            if len(winners) == 1:
                description += f"\n\n🏆 **OPCIÓN GANADORA: {winners[0]}**"
            else:
                description += f"\n\n🤝 **EMPATE: {' · '.join(winners)}**"
    else:
        description += "\n\n📊 Vota pulsando el botón de tu opción."

    description += f"\n\n👥 **Total de votos: {survey['total_votes']}**"
    if not ended:
        description += f"\n⏳ **Finaliza:** <t:{int(survey['end_time'])}:R>"

    embed = discord.Embed(
        title="🔴 NEXUS STOCK • 📊 ENCUESTA DEL STOCK",
        description=description,
        color=SURVEY_RED,
    )
    order = list(range(len(survey["options"])))
    if ended:
        order.sort(key=lambda index: (-survey["counts"][index], index))
    for rank, index in enumerate(order):
        votes = survey["counts"][index]
        percentage = (votes / survey["total_votes"] * 100) if survey["total_votes"] else 0
        option = discord.utils.escape_markdown(survey["options"][index])
        embed.add_field(
            name=f"{rank + 1}. {option}",
            value=f"**{votes} votos** │ **{percentage:.1f}%**",
            inline=False,
        )

    embed.set_footer(text="NEXUS STOCK © — LA COMUNIDAD DECIDE", icon_url=None)
    if survey["image_url"]:
        embed.set_image(url=survey["image_url"])
    embed.timestamp = discord.utils.utcnow()
    return embed


def build_survey_results_embed(survey):
    embed = discord.Embed(
        title="🏆 RESULTADOS FINALES — NEXUS STOCK",
        description=(
            "La comunidad de Nexus Stock ha decidido.\n\n"
            f"👥 **Total de votos: {survey['total_votes']}**"
        ),
        color=SURVEY_SILVER,
    )
    order = sorted(
        range(len(survey["options"])),
        key=lambda index: (-survey["counts"][index], index),
    )
    medals = ["🥇", "🥈", "🥉"]
    for rank, index in enumerate(order):
        option = survey["options"][index]
        votes = survey["counts"][index]
        percentage = (votes / survey["total_votes"] * 100) if survey["total_votes"] else 0
        rank_label = medals[rank] if rank < len(medals) else f"{rank + 1}."
        embed.add_field(
            name=f"{rank_label} {option}",
            value=f"**{votes} votos** · **{percentage:.1f}%**",
            inline=True,
        )

    highest = max(survey["counts"], default=0)
    winners = [
        survey["options"][index]
        for index, count in enumerate(survey["counts"])
        if highest > 0 and count == highest
    ]
    if not winners:
        result = "No hubo votos, así que no hay una opción ganadora."
    elif len(winners) == 1:
        result = f"🏆 **GANADOR DESTACADO: {winners[0]}**"
    else:
        result = f"🤝 **EMPATE ENTRE:** {' · '.join(winners)}"
    embed.description += f"\n\n🏆 {result}"
    embed.set_footer(text="NEXUS STOCK © — LA COMUNIDAD DECIDE")
    embed.timestamp = discord.utils.utcnow()
    return embed


def build_survey_voter_embeds(survey, voter_rows):
    voters_by_option = [[] for _ in survey["options"]]
    for row in voter_rows:
        option_index = row["option_index"]
        if 0 <= option_index < len(voters_by_option):
            name = row["voter_name"] or "Usuario no disponible"
            voters_by_option[option_index].append(name)

    lines = []
    for option_index, option in enumerate(survey["options"]):
        names = voters_by_option[option_index]
        lines.append(
            f"**{discord.utils.escape_markdown(option)}** — "
            f"{len(names)} {'voto' if len(names) == 1 else 'votos'}"
        )
        if names:
            lines.extend(f"• {discord.utils.escape_markdown(name)}" for name in names)
        else:
            lines.append("• Sin votos todavía")
        lines.append("")

    pages = []
    page_text = ""
    for line in lines:
        candidate = f"{page_text}{line}\n"
        if page_text and len(candidate) > 3500:
            pages.append(page_text.rstrip())
            page_text = f"{line}\n"
        else:
            page_text = candidate
    if page_text:
        pages.append(page_text.rstrip())

    title = f"👥 VOTANTES · {survey['question'][:220]}"
    total_voters = len(voter_rows)
    return [
        discord.Embed(
            title=title,
            description=page,
            color=SURVEY_RED,
        ).set_footer(
            text=f"Página {page_number}/{len(pages)} · {total_voters} votantes"
        )
        for page_number, page in enumerate(pages, start=1)
    ]


class SurveyVoteButton(discord.ui.Button):
    def __init__(self, survey_id: str, option_index: int, option: str):
        super().__init__(
            label=option,
            style=discord.ButtonStyle.secondary,
            row=option_index // 5,
            custom_id=f"nexus_survey_vote:{survey_id}:{option_index}",
        )
        self.survey_id = survey_id
        self.option_index = option_index

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        voter_name = (
            getattr(interaction.user, "display_name", None)
            or getattr(interaction.user, "global_name", None)
            or interaction.user.name
        )
        try:
            status, survey = await cast_survey_vote(
                self.survey_id,
                interaction.user.id,
                self.option_index,
                voter_name,
            )
        except sqlite3.Error as error:
            logger.exception(f"SQLite rechazó el voto de la encuesta {self.survey_id}: {error}")
            await interaction.edit_original_response(
                content="No pude guardar tu voto. Inténtalo de nuevo.",
                view=None,
            )
            return

        if status == "missing":
            await interaction.edit_original_response(content="Esta encuesta ya no existe.", view=None)
            return
        if status in {"ended", "expired"}:
            if status == "expired":
                await finish_survey(self.survey_id)
            await interaction.edit_original_response(content="Esta encuesta ya finalizó.", view=None)
            return
        if status == "invalid_option":
            await interaction.edit_original_response(
                content="Esa opción no pertenece a esta encuesta.",
                view=None,
            )
            return
        if status == "unchanged":
            response = f"✅ Tu voto actual es **{survey['options'][self.option_index]}**."

        if status != "unchanged":
            try:
                await update_survey_message(
                    survey,
                    message=interaction.message,
                    previous_counts=survey.get("previous_counts"),
                )
            except (discord.HTTPException, OSError, ValueError) as error:
                logger.exception(f"No pude actualizar el embed de la encuesta {self.survey_id}: {error}")
                await interaction.edit_original_response(
                    content="Tu voto quedó registrado, pero no pude actualizar el contador gráfico.",
                    view=SurveyPersonalVoteView(self.survey_id),
                )
                return

        if status != "unchanged":
            response = (
                f"✅ Tu voto fue actualizado a **{survey['options'][self.option_index]}**."
                if status == "updated"
                else f"✅ Tu voto por **{survey['options'][self.option_index]}** quedó registrado."
            )
        await interaction.edit_original_response(
            content=response,
            view=SurveyPersonalVoteView(self.survey_id),
        )


class SurveyView(discord.ui.View):
    def __init__(self, survey):
        super().__init__(timeout=None)
        for index, option in enumerate(survey["options"]):
            self.add_item(SurveyVoteButton(survey["survey_id"], index, option))
        if survey["ended"]:
            for item in self.children:
                item.disabled = True


class SurveyRemoveVoteButton(discord.ui.Button):
    def __init__(self, survey_id: str):
        super().__init__(
            label="Eliminar mi voto",
            style=discord.ButtonStyle.danger,
            emoji="🗑️",
            custom_id=f"nexus_survey_remove_vote:{survey_id}",
        )
        self.survey_id = survey_id

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            status, survey = await remove_survey_vote(self.survey_id, interaction.user.id)
        except sqlite3.Error as error:
            logger.exception(f"No pude eliminar el voto de la encuesta {self.survey_id}: {error}")
            await interaction.edit_original_response(
                content="No pude eliminar tu voto; revisa los logs del bot.",
                view=None,
            )
            return

        if status == "missing":
            response = "Esta encuesta ya no existe."
        elif status in {"ended", "expired"}:
            if status == "expired":
                await finish_survey(self.survey_id)
            response = "La encuesta ya finalizó; ya no se pueden cambiar los votos."
        elif status == "no_vote":
            response = "No tienes un voto activo que eliminar en esta encuesta."
        else:
            try:
                await update_survey_message(
                    survey,
                    previous_counts=survey.get("previous_counts"),
                )
            except (discord.HTTPException, OSError, ValueError) as error:
                logger.exception(
                    f"Voto eliminado, pero no pude actualizar el embed de la encuesta {self.survey_id}: {error}"
                )
                response = "Tu voto se eliminó, pero no pude actualizar los resultados visibles."
            else:
                response = "✅ Eliminé tu voto."

        await interaction.edit_original_response(content=response, view=None)


class SurveyPersonalVoteView(discord.ui.View):
    def __init__(self, survey_id: str):
        super().__init__(timeout=900)
        self.add_item(SurveyRemoveVoteButton(survey_id))


class SurveyFinishButton(discord.ui.Button):
    def __init__(self, survey_id: str):
        super().__init__(
            label="FINALIZAR ENCUESTA",
            style=discord.ButtonStyle.secondary,
            emoji="🔒",
            custom_id=f"nexus_survey_finish:{survey_id}",
        )
        self.survey_id = survey_id

    async def callback(self, interaction: discord.Interaction):
        if interaction.guild is None or not can_manage_drop(interaction.user):
            await interaction.response.send_message(
                "❌ Solo el Staff autorizado puede finalizar esta encuesta.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        try:
            survey = await get_survey(self.survey_id)
        except sqlite3.Error as error:
            logger.exception(f"No pude leer encuesta {self.survey_id}: {error}")
            await interaction.followup.send("No pude leer la encuesta; revisa los logs del bot.", ephemeral=True)
            return
        if survey is None or survey["control_message_id"] != interaction.message.id:
            await interaction.followup.send("Esta encuesta ya no está disponible.", ephemeral=True)
            return

        try:
            status, _ = await finish_survey(self.survey_id)
        except sqlite3.Error as error:
            logger.exception(f"No pude finalizar encuesta {self.survey_id}: {error}")
            await interaction.followup.send("No pude finalizar la encuesta; revisa los logs del bot.", ephemeral=True)
            return
        if status == "missing":
            await interaction.followup.send("Esta encuesta ya no existe.", ephemeral=True)
            return
        if status == "ended":
            await interaction.followup.send("Esta encuesta ya había finalizado.", ephemeral=True)
            return
        try:
            await publish_survey_result(self.survey_id)
        except (discord.HTTPException, sqlite3.Error, OSError, ValueError) as error:
            logger.exception(f"No pude publicar resultados de encuesta {self.survey_id}: {error}")
            await interaction.followup.send(
                "La encuesta se finalizó, pero no pude publicar los resultados. El bot los reintentará.",
                ephemeral=True,
            )
            return
        await interaction.followup.send("✅ Encuesta finalizada y resultados publicados.", ephemeral=True)


class SurveyVotersButton(discord.ui.Button):
    def __init__(self, survey_id: str):
        super().__init__(
            label="VOTANTES",
            style=discord.ButtonStyle.primary,
            emoji="👥",
            custom_id=f"nexus_survey_voters:{survey_id}",
        )
        self.survey_id = survey_id

    async def callback(self, interaction: discord.Interaction):
        if interaction.guild is None or not can_manage_drop(interaction.user):
            await interaction.response.send_message(
                "❌ Solo el Staff autorizado puede ver los votantes.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            survey = await get_survey(self.survey_id)
            if survey is None or survey["control_message_id"] != interaction.message.id:
                await interaction.edit_original_response(
                    content="Esta encuesta ya no está disponible.",
                    embed=None,
                    view=None,
                )
                return
            voter_rows = await get_survey_voters(self.survey_id)
        except sqlite3.Error as error:
            logger.exception(f"No pude leer los votantes de la encuesta {self.survey_id}: {error}")
            await interaction.edit_original_response(
                content="No pude leer los votantes; revisa los logs del bot.",
                embed=None,
                view=None,
            )
            return

        for voter in voter_rows:
            if voter["voter_name"] != "Usuario no disponible":
                continue
            member = interaction.guild.get_member(voter["user_id"])
            user = member or bot.get_user(voter["user_id"])
            if user is not None:
                voter["voter_name"] = (
                    getattr(user, "display_name", None)
                    or getattr(user, "global_name", None)
                    or user.name
                )

        embeds = build_survey_voter_embeds(survey, voter_rows)
        pages_view = SurveyVoterPagesView(embeds) if len(embeds) > 1 else None
        await interaction.edit_original_response(
            embed=embeds[0],
            view=pages_view,
            allowed_mentions=discord.AllowedMentions.none(),
        )


class SurveyClearVotesButton(discord.ui.Button):
    def __init__(self, survey_id: str, ended: bool = False):
        super().__init__(
            label="BORRAR TODOS LOS VOTOS",
            style=discord.ButtonStyle.danger,
            emoji="🗑️",
            custom_id=f"nexus_survey_clear_votes:{survey_id}",
            disabled=ended,
        )
        self.survey_id = survey_id

    async def callback(self, interaction: discord.Interaction):
        if interaction.guild is None or not can_manage_drop(interaction.user):
            await interaction.response.send_message(
                "❌ Solo el Staff autorizado puede borrar todos los votos.",
                ephemeral=True,
            )
            return
        try:
            survey = await get_survey(self.survey_id)
        except sqlite3.Error as error:
            logger.exception(f"No pude leer encuesta {self.survey_id}: {error}")
            await interaction.response.send_message(
                "No pude leer la encuesta; revisa los logs del bot.",
                ephemeral=True,
            )
            return
        if survey is None or survey["control_message_id"] != interaction.message.id:
            await interaction.response.send_message(
                "Esta encuesta ya no está disponible.",
                ephemeral=True,
            )
            return
        if survey["ended"] or survey["end_time"] <= discord.utils.utcnow().timestamp():
            await interaction.response.send_message(
                "Solo se pueden borrar los votos mientras la encuesta está activa.",
                ephemeral=True,
            )
            return

        await interaction.response.send_message(
            "⚠️ ¿Seguro que quieres borrar **todos** los votos de esta encuesta? "
            "Esta acción no se puede deshacer.",
            view=SurveyClearVotesConfirmView(self.survey_id, interaction.user.id),
            ephemeral=True,
        )


class SurveyClearVotesConfirmView(discord.ui.View):
    def __init__(self, survey_id: str, requester_id: int):
        super().__init__(timeout=60)
        self.survey_id = survey_id
        self.requester_id = requester_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if (
            interaction.user.id != self.requester_id
            or interaction.guild is None
            or not can_manage_drop(interaction.user)
        ):
            await interaction.response.send_message(
                "Solo el Staff que inició esta acción puede confirmarla.",
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="Sí, borrar todos", style=discord.ButtonStyle.danger, emoji="🗑️")
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            status, result = await reset_survey_votes(self.survey_id)
        except sqlite3.Error as error:
            logger.exception(f"No pude borrar los votos de la encuesta {self.survey_id}: {error}")
            await interaction.edit_original_response(
                content="No pude borrar los votos; revisa los logs del bot.",
                view=None,
            )
            return

        if status == "missing":
            response = "Esta encuesta ya no existe."
        elif status == "ended":
            response = "La encuesta ya finalizó; no se modificaron sus resultados."
        elif status == "expired":
            await finish_survey(self.survey_id)
            response = "La encuesta ya venció; no se modificaron sus votos."
        else:
            survey, deleted_count = result
            try:
                await update_survey_message(
                    survey,
                    previous_counts=survey.get("previous_counts"),
                )
            except (discord.HTTPException, OSError, ValueError) as error:
                logger.exception(
                    f"Borré votos de {self.survey_id}, pero no pude actualizar el gráfico: {error}"
                )
                response = (
                    f"Se borraron **{deleted_count} votos**, pero no pude actualizar "
                    "el gráfico de la encuesta."
                )
            else:
                response = f"✅ Se borraron **{deleted_count} votos** de la encuesta."

        await interaction.edit_original_response(content=response, view=None)

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(
            content="Acción cancelada; no se borraron votos.",
            view=None,
        )


class SurveyVoterPagesView(discord.ui.View):
    def __init__(self, embeds):
        super().__init__(timeout=180)
        self.embeds = embeds
        self.page_index = 0
        self.update_buttons()

    def update_buttons(self):
        self.previous_page.disabled = self.page_index == 0
        self.next_page.disabled = self.page_index >= len(self.embeds) - 1

    @discord.ui.button(label="Anterior", style=discord.ButtonStyle.secondary, emoji="◀️")
    async def previous_page(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page_index -= 1
        self.update_buttons()
        await interaction.response.edit_message(
            embed=self.embeds[self.page_index],
            view=self,
        )

    @discord.ui.button(label="Siguiente", style=discord.ButtonStyle.secondary, emoji="▶️")
    async def next_page(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page_index += 1
        self.update_buttons()
        await interaction.response.edit_message(
            embed=self.embeds[self.page_index],
            view=self,
        )


class SurveyControlView(discord.ui.View):
    def __init__(self, survey_id: str, ended: bool = False):
        super().__init__(timeout=None)
        button = SurveyFinishButton(survey_id)
        button.disabled = ended
        self.add_item(button)
        self.add_item(SurveyVotersButton(survey_id))
        self.add_item(SurveyClearVotesButton(survey_id, ended=ended))


async def publish_survey_result(survey_id: str):
    async with survey_publish_lock:
        survey = await get_survey(survey_id)
        if survey is None or survey["result_announced"] or survey["message_id"] is None:
            return

        channel = bot.get_channel(survey["channel_id"])
        if channel is None:
            channel = await bot.fetch_channel(survey["channel_id"])
        poll_message = await channel.fetch_message(survey["message_id"])
        await update_survey_message(
            survey,
            message=poll_message,
            view=SurveyView(survey),
        )

        if survey["control_message_id"] is not None:
            try:
                control_channel_id = survey["control_channel_id"] or survey["channel_id"]
                control_channel = bot.get_channel(control_channel_id)
                if control_channel is None:
                    control_channel = await bot.fetch_channel(control_channel_id)
                control_message = await control_channel.fetch_message(survey["control_message_id"])
                await control_message.edit(
                    content="🔒 Esta encuesta ya finalizó.",
                    view=SurveyControlView(survey_id, ended=True),
                )
            except discord.NotFound:
                logger.info(f"El mensaje de control de la encuesta {survey_id} ya no existe")

        await channel.send(
            embed=build_survey_results_embed(survey),
            allowed_mentions=discord.AllowedMentions.none(),
        )
        await mark_survey_result_announced(survey_id)


async def restore_active_survey_views():
    for survey in await list_active_surveys():
        if survey["message_id"] is not None:
            bot.add_view(SurveyView(survey), message_id=survey["message_id"])
            try:
                channel = bot.get_channel(survey["channel_id"])
                if channel is None:
                    channel = await bot.fetch_channel(survey["channel_id"])
                poll_message = await channel.fetch_message(survey["message_id"])
                chart_filename = survey_chart_filename(survey["survey_id"])
                if not any(
                    attachment.filename == chart_filename
                    for attachment in poll_message.attachments
                ):
                    await update_survey_message(
                        survey,
                        message=poll_message,
                        previous_counts=survey["counts"],
                        view=SurveyView(survey),
                    )
            except discord.NotFound:
                logger.info(f"El mensaje de la encuesta {survey['survey_id']} ya no existe")
            except (discord.HTTPException, OSError, ValueError):
                logger.exception(f"No pude restaurar el gráfico de la encuesta {survey['survey_id']}")

    for survey in await list_survey_controls():
        control_view = SurveyControlView(survey["survey_id"], ended=survey["ended"])
        bot.add_view(control_view, message_id=survey["control_message_id"])
        try:
            control_channel_id = survey["control_channel_id"] or survey["channel_id"]
            control_channel = bot.get_channel(control_channel_id)
            if control_channel is None:
                control_channel = await bot.fetch_channel(control_channel_id)
            control_message = await control_channel.fetch_message(survey["control_message_id"])
            required_custom_ids = {
                f"nexus_survey_voters:{survey['survey_id']}",
                f"nexus_survey_clear_votes:{survey['survey_id']}",
            }
            existing_custom_ids = {
                component.custom_id
                for row in control_message.components
                for component in row.children
            }
            if not required_custom_ids.issubset(existing_custom_ids):
                await control_message.edit(view=control_view)
        except discord.NotFound:
            logger.info(f"El mensaje de control de la encuesta {survey['survey_id']} ya no existe")
        except discord.HTTPException:
            logger.exception(
                f"No pude actualizar el control de Staff de la encuesta {survey['survey_id']}"
            )

    for survey in await list_pending_survey_results():
        try:
            await publish_survey_result(survey["survey_id"])
        except (discord.HTTPException, sqlite3.Error, OSError, ValueError) as error:
            logger.exception(f"No pude restaurar resultados de la encuesta {survey['survey_id']}: {error}")


async def check_surveys_loop():
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            now = discord.utils.utcnow().timestamp()
            for survey in await list_active_surveys():
                if survey["end_time"] <= now:
                    status, _ = await finish_survey(survey["survey_id"])
                    if status == "finished":
                        try:
                            await publish_survey_result(survey["survey_id"])
                        except (discord.HTTPException, sqlite3.Error, OSError, ValueError) as error:
                            logger.exception(
                                f"No pude publicar resultados de encuesta {survey['survey_id']}: {error}"
                            )
            for survey in await list_pending_survey_results():
                try:
                    await publish_survey_result(survey["survey_id"])
                except (discord.HTTPException, sqlite3.Error, OSError, ValueError) as error:
                    logger.exception(
                        f"No pude recuperar resultados de encuesta {survey['survey_id']}: {error}"
                    )
        except sqlite3.Error as error:
            logger.exception(f"Error consultando encuestas SQLite: {error}")
        await asyncio.sleep(10)


class SurveyCreationModal(discord.ui.Modal):
    def __init__(self):
        super().__init__(title="Configurar encuesta Nexus Stock", timeout=300)
        self.question_input = discord.ui.TextInput(
            max_length=300,
            placeholder="¿Qué cuenta quieren que traigamos al Stock?",
            style=discord.TextStyle.paragraph,
        )
        self.options_input = discord.ui.TextInput(
            max_length=4000,
            placeholder="Escribe una opción por línea (máximo 25)",
            style=discord.TextStyle.paragraph,
        )
        self.duration_input = discord.ui.TextInput(
            max_length=10,
            placeholder="30m, 1h, 1d",
        )
        self.image_upload = discord.ui.FileUpload(required=False, max_values=1)
        self.add_item(discord.ui.Label(text="Pregunta", component=self.question_input))
        self.add_item(discord.ui.Label(text="Opciones (una por línea)", component=self.options_input))
        self.add_item(discord.ui.Label(text="Duración", component=self.duration_input))
        self.add_item(discord.ui.Label(text="Imagen opcional", component=self.image_upload))

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.guild is None or not can_manage_drop(interaction.user):
            await interaction.response.send_message(
                "❌ Solo el Staff autorizado puede crear encuestas.",
                ephemeral=True,
            )
            return
        staff_channel, channel_error = get_survey_staff_channel(interaction.guild)
        if channel_error:
            await interaction.response.send_message(channel_error, ephemeral=True)
            return

        question = self.question_input.value.strip()
        options = [
            re.sub(r"^\s*(?:[-*•]\s*)", "", line).strip()
            for line in self.options_input.value.splitlines()
        ]
        options = [option for option in options if option]
        if not question or len(options) < 2 or len(options) > 25:
            await interaction.response.send_message(
                "Incluye una pregunta y de 2 a 25 opciones, una por línea.",
                ephemeral=True,
            )
            return
        if any(len(option) > 80 for option in options):
            await interaction.response.send_message(
                "Cada opción debe tener como máximo 80 caracteres para caber en su botón.",
                ephemeral=True,
            )
            return
        if len({option.casefold() for option in options}) != len(options):
            await interaction.response.send_message(
                "No repitas opciones; cada botón debe representar una opción distinta.",
                ephemeral=True,
            )
            return

        duration_seconds = parse_duration(self.duration_input.value.strip())
        if duration_seconds is None or not 60 <= duration_seconds <= 30 * 86400:
            await interaction.response.send_message(
                "La duración debe ser de 1 minuto a 30 días (por ejemplo: `30m`, `1h` o `2d`).",
                ephemeral=True,
            )
            return

        attachments = self.image_upload.values
        image = attachments[0] if attachments else None
        if image is not None and (not image.content_type or not image.content_type.startswith("image/")):
            await interaction.response.send_message("El archivo adjunto debe ser una imagen.", ephemeral=True)
            return

        image_file = None
        image_url = None
        if image is not None:
            try:
                image_file = await image.to_file()
                image_url = f"attachment://{image_file.filename}"
            except discord.HTTPException as error:
                logger.exception(f"No pude leer la imagen de la encuesta: {error}")
                await interaction.response.send_message("No pude procesar la imagen adjunta.", ephemeral=True)
                return

        survey = {
            "survey_id": uuid.uuid4().hex,
            "message_id": None,
            "control_message_id": None,
            "guild_id": interaction.guild.id,
            "channel_id": interaction.channel_id,
            "creator_id": interaction.user.id,
            "question": question,
            "options": options,
            "end_time": discord.utils.utcnow().timestamp() + duration_seconds,
            "image_url": image_url,
            "ended": False,
            "result_announced": False,
            "counts": [0] * len(options),
            "total_votes": 0,
        }

        await interaction.response.defer(ephemeral=True)
        try:
            await create_survey_record(survey)
        except sqlite3.Error as error:
            logger.exception(f"No pude guardar la encuesta SQLite: {error}")
            await interaction.followup.send(
                "No pude guardar la encuesta en SQLite. Revisa los logs y la ruta de la base de datos.",
                ephemeral=True,
            )
            return

        try:
            chart_file = await create_survey_chart_file(survey)
            send_files = [chart_file]
            if image_file is not None:
                send_files.insert(0, image_file)
            send_options = {
                "embeds": build_survey_message_embeds(survey),
                "files": send_files,
                "allowed_mentions": discord.AllowedMentions.none(),
            }
            poll_message = await interaction.channel.send(**send_options)
        except (discord.HTTPException, OSError, ValueError) as error:
            await delete_survey_record(survey["survey_id"])
            logger.exception(f"No pude publicar la encuesta: {error}")
            await interaction.followup.send(
                "No pude generar o publicar la encuesta y su gráfico.",
                ephemeral=True,
            )
            return

        expected_filenames = {chart_file.filename}
        if image_file is not None:
            expected_filenames.add(image_file.filename)
        received_filenames = {
            attachment.filename for attachment in poll_message.attachments
        }
        missing_filenames = expected_filenames - received_filenames
        if missing_filenames:
            try:
                poll_message = await interaction.channel.fetch_message(poll_message.id)
            except discord.HTTPException:
                logger.exception(
                    f"No pude volver a consultar los adjuntos de la encuesta {survey['survey_id']}"
                )
            received_filenames = {
                attachment.filename for attachment in poll_message.attachments
            }
            missing_filenames = expected_filenames - received_filenames

        image_attachment = next(
            (
                attachment
                for attachment in poll_message.attachments
                if image_file is not None and attachment.filename == image_file.filename
            ),
            None,
        )
        if missing_filenames:
            logger.warning(
                f"No pude verificar todos los adjuntos de la encuesta {survey['survey_id']}. "
                f"Faltan: {sorted(missing_filenames)}; recibidos: {sorted(received_filenames)}. "
                "El envío del mensaje sí se completó; continuaré activando la encuesta."
            )

        public_image_url = image_attachment.url if image_attachment else image_url
        try:
            await set_survey_message(survey["survey_id"], poll_message.id, public_image_url)
            survey["message_id"] = poll_message.id
            survey["image_url"] = public_image_url
            await poll_message.edit(
                embeds=build_survey_message_embeds(survey),
                view=SurveyView(survey),
            )
        except (sqlite3.Error, discord.HTTPException) as error:
            logger.exception(f"No pude activar la encuesta {survey['survey_id']}: {error}")
            await interaction.followup.send(
                "La encuesta se publicó, pero no pude guardar o activar sus botones. Revisa los logs.",
                ephemeral=True,
            )
            return

        try:
            control_message = await staff_channel.send(
                f"🔒 **Control de Staff** — encuesta de {interaction.user.mention}: "
                f"[abrir encuesta]({poll_message.jump_url})",
                allowed_mentions=discord.AllowedMentions.none(),
            )
            await set_survey_control_message(
                survey["survey_id"],
                staff_channel.id,
                control_message.id,
            )
            await control_message.edit(view=SurveyControlView(survey["survey_id"]))
        except (sqlite3.Error, discord.HTTPException) as error:
            logger.exception(f"No pude crear el control de Staff de la encuesta {survey['survey_id']}: {error}")
            await interaction.followup.send(
                "La encuesta está activa, pero no pude publicar el botón de Staff para finalizarla.",
                ephemeral=True,
            )
            return

        await interaction.followup.send(
            f"✅ Encuesta publicada en {interaction.channel.mention}; el botón de cierre está en {staff_channel.mention}.",
            ephemeral=True,
        )


@bot.tree.command(name="encuesta", description="Crea una encuesta roja de Nexus Stock")
@app_commands.guild_only()
async def encuesta(interaction: discord.Interaction):
    if not can_manage_drop(interaction.user):
        await interaction.response.send_message(
            "❌ Solo el Staff autorizado puede crear encuestas.",
            ephemeral=True,
        )
        return
    await interaction.response.send_modal(SurveyCreationModal())


class VotingButton(discord.ui.Button):
    def __init__(self, label: str, view_ref):
        super().__init__(label=label, style=discord.ButtonStyle.danger)
        self.vote_label = label
        self.view_ref = view_ref

    async def callback(self, interaction: discord.Interaction):
        if self.view_ref.ended:
            await interaction.response.send_message("⏰ This poll has already ended.", ephemeral=True)
            return

        if interaction.user.id in self.view_ref.voted_users:
            await interaction.response.send_message("⚠️ You have already voted in this poll. You may vote again only in a future poll.", ephemeral=True)
            return

        self.view_ref.voted_users.add(interaction.user.id)
        self.view_ref.vote_counts[self.vote_label] += 1

        await interaction.response.defer(ephemeral=True)
        if self.view_ref.message is not None:
            await self.view_ref.message.edit(embed=self.view_ref.build_embed(), view=self.view_ref)
        await interaction.followup.send(f"✅ Your vote has been recorded for **{self.vote_label}**.", ephemeral=True)


class VotingView(discord.ui.View):
    def __init__(self, labels: list[str], duration_seconds: int):
        super().__init__(timeout=None)
        self.labels = labels
        self.vote_counts = {label: 0 for label in labels}
        self.voted_users = set()
        self.message = None
        self.ended = False
        self.end_time = discord.utils.utcnow() + timedelta(seconds=duration_seconds)

        for label in labels:
            self.add_item(VotingButton(label, self))

    def build_embed(self) -> discord.Embed:
        embed = discord.Embed(
            title="🗳️ Poll",
            description=self.description,
            color=config.COLOR_EMBED
        )

        for label in self.labels:
            embed.add_field(
                name=label,
                value=f"{self.vote_counts[label]} votes",
                inline=True
            )

        if self.ended:
            embed.set_footer(text="Poll closed • NexusStore © All rights reserved")
        else:
            remaining_seconds = max(0, int((self.end_time - discord.utils.utcnow()).total_seconds()))
            embed.set_footer(text=f"Ends in {format_vote_duration(remaining_seconds)} • NexusStore © All rights reserved")

        embed.timestamp = discord.utils.utcnow()
        return embed


@bot.tree.command(name="votaciones", description="Envía un mensaje de votaciones con botones personalizados")
@has_admin_role()
@app_commands.describe(
    texto="Texto que aparecerá en el mensaje de votaciones",
    opcion_1="Texto del primer botón",
    opcion_2="Texto del segundo botón",
    duracion="Duración de la votación (ej. 5s, 5m, 5h, 5d)"
)
async def votaciones(
    interaction: discord.Interaction,
    texto: Optional[str] = None,
    opcion_1: Optional[str] = "Sí",
    opcion_2: Optional[str] = "No",
    duracion: Optional[str] = "1h"
):
    """Envía un mensaje elegante de votaciones con botones rojo de Nexus Store y contador de votos."""
    await interaction.response.defer()

    duration_seconds = parse_duration(duracion or "1h") if duracion else None
    if duration_seconds is None:
        await interaction.followup.send("⚠️ Please use a valid format such as 5s, 5m, 5h, or 5d.", ephemeral=True)
        return

    texto_final = texto or "🗳️ A poll is now open. Please cast your vote once and choose the option you prefer."

    labels = [label for label in [opcion_1, opcion_2] if label]
    if not labels:
        labels = ["Sí", "No"]

    view = VotingView(labels, duration_seconds)
    view.description = texto_final

    message = await interaction.followup.send(embed=view.build_embed(), view=view)
    view.message = message

    async def close_voting():
        try:
            await asyncio.sleep(duration_seconds)
            if view.message is None or view.ended:
                return
            view.ended = True
            for item in view.children:
                item.disabled = True
            await view.message.edit(embed=view.build_embed(), view=view)
        except Exception as e:
            logger.error(f"Error cerrando votación: {e}")

    asyncio.create_task(close_voting())

@bot.tree.command(name="anuncio", description="Envía un anuncio oficial")
@has_admin_role()
@app_commands.describe(
    mensaje="Mensaje del anuncio"
)
async def anuncio(interaction: discord.Interaction, mensaje: str):
    """Envía un anuncio oficial con el estilo de Nexus Store"""
    
    embed = discord.Embed(
        title="Anuncio Oficial",
        description=mensaje,
        color=config.COLOR_EMBED
    )
    
    embed.set_thumbnail(url=bot.user.display_avatar.url if bot.user.display_avatar else None)
    embed.set_footer(text="NexusStore © Todos los derechos reservados")
    embed.timestamp = discord.utils.utcnow()
    
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="join_voice", description="Conecta el bot a un canal de voz")
@has_admin_role()
async def join_voice(interaction: discord.Interaction):
    """Conecta el bot al canal de voz configurado con manejo robusto de errores"""
    # Usar el ID directamente para evitar problemas de configuración
    voice_channel_id = 1455587273788756232
    
    try:
        # Obtener el canal de voz
        voice_channel = interaction.guild.get_channel(voice_channel_id)
        
        if not voice_channel or not isinstance(voice_channel, discord.VoiceChannel):
            embed = discord.Embed(
                title="Canal no encontrado",
                description="No se encontró el canal de voz especificado.",
                color=config.COLOR_EMBED
            )
            embed.set_footer(text="NexusStore © Todos los derechos reservados")
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return
        
        # Si ya está conectado, desconectar primero
        if interaction.guild.voice_client:
            await interaction.guild.voice_client.disconnect(force=True)
            print(f"Desconectado del canal anterior en {interaction.guild.name}")
            await asyncio.sleep(1)
        
        # Conectar con el mismo manejo robusto que la función automática
        await interaction.response.defer(ephemeral=True)
        
        # Intentar conectar con el mismo sistema de reintentos
        for attempt in range(5):
            try:
                voice_client = await voice_channel.connect(
                    timeout=10, 
                    reconnect=True,
                    self_mute=False,
                    self_deaf=False
                )
                
                # Esperar para estabilizar
                await asyncio.sleep(2)
                
                if voice_client.is_connected():
                    # Iniciar mantenimiento
                    bot.loop.create_task(play_silent_audio(voice_client))
                    
                    embed = discord.Embed(
                        title="Conectado a voz",
                        description=f"El bot se ha conectado al canal **{voice_channel.name}** correctamente (intento {attempt + 1}).",
                        color=config.COLOR_EMBED
                    )
                    embed.set_footer(text="NexusStore © Todos los derechos reservados")
                    await interaction.followup.send(embed=embed, ephemeral=True)
                    
                    print(f"Conectado manualmente al canal de voz '{voice_channel.name}' (intento {attempt + 1})")
                    return
                else:
                    await voice_client.disconnect(force=True)
                    raise discord.ConnectionClosed(None, 4017)
                    
            except discord.ConnectionClosed as e:
                error_code = getattr(e, 'code', 'Unknown')
                print(f"Intento {attempt + 1} fallido: Conexión cerrada con código {error_code}")
                
                if error_code == 4017 and attempt < 4:
                    wait_time = 3 + (attempt * 2)
                    await asyncio.sleep(wait_time)
                elif attempt < 4:
                    await asyncio.sleep(2 ** attempt)
                continue
                
            except Exception as e:
                print(f"Error en intento {attempt + 1}: {type(e).__name__}: {e}")
                if attempt < 4:
                    await asyncio.sleep(1)
                continue
        
        # Si todos los intentos fallaron
        embed = discord.Embed(
            title="Error de conexión",
            description=f"No se pudo conectar al canal de voz después de 5 intentos. Intente más tarde.",
            color=config.COLOR_EMBED
        )
        embed.set_footer(text="NexusStore © Todos los derechos reservados")
        await interaction.followup.send(embed=embed, ephemeral=True)
        print(f"No se pudo conectar manualmente después de 5 intentos")
            
    except Exception as e:
        embed = discord.Embed(
            title="Error",
            description=f"Ocurrió un error inesperado: {type(e).__name__}",
            color=config.COLOR_EMBED
        )
        embed.set_footer(text="NexusStore © Todos los derechos reservados")
        if not interaction.response.is_done():
            await interaction.response.send_message(embed=embed, ephemeral=True)
        else:
            await interaction.followup.send(embed=embed, ephemeral=True)

@bot.tree.command(name="leave_voice", description="Desconecta el bot del canal de voz")
@has_admin_role()
async def leave_voice(interaction: discord.Interaction):
    """Desconecta el bot del canal de voz actual"""
    if interaction.guild.voice_client:
        await interaction.guild.voice_client.disconnect()
        embed = discord.Embed(
            title="Desconectado de voz",
            description="El bot se ha desconectado del canal de voz.",
            color=config.COLOR_EMBED
        )
    else:
        embed = discord.Embed(
            title="No conectado",
            description="El bot no está conectado a ningún canal de voz.",
            color=config.COLOR_EMBED
        )
    
    embed.set_footer(text="NexusStore © Todos los derechos reservados")
    await interaction.response.send_message(embed=embed, ephemeral=True)

@bot.tree.command(name="voice_status", description="Muestra el estado de conexión de voz")
async def voice_status(interaction: discord.Interaction):
    """Muestra el estado actual de la conexión de voz"""
    if interaction.guild.voice_client:
        voice_client = interaction.guild.voice_client
        embed = discord.Embed(
            title="Estado de Voz",
            description=f"**Conectado a:** {voice_client.channel.name}\n**Servidor:** {interaction.guild.name}",
            color=config.COLOR_EMBED
        )
        embed.add_field(
            name="Estado",
            value="Conectado y manteniendo presencia",
            inline=True
        )
        embed.add_field(
            name="Usuarios en canal",
            value=str(len(voice_client.channel.members)),
            inline=True
        )
    else:
        embed = discord.Embed(
            title="Estado de Voz",
            description="El bot no está conectado a ningún canal de voz.",
            color=config.COLOR_EMBED
        )
    
    embed.set_footer(text="NexusStore © Todos los derechos reservados")
    await interaction.response.send_message(embed=embed, ephemeral=True)

# Comandos de Moderación
async def delete_channel_messages(
    channel,
    owner_id: int,
    max_messages: Optional[int] = None,
    preserve_owner: bool = True,
) -> int:
    if max_messages == 0:
        return 0

    deleted_count = 0
    pending_messages = []
    cutoff = discord.utils.utcnow() - timedelta(days=14)

    async def delete_pending():
        nonlocal deleted_count
        while pending_messages:
            batch = pending_messages[:100]
            if len(batch) == 1:
                await batch[0].delete()
            else:
                await channel.delete_messages(batch, reason="Limpieza solicitada con comando del bot")
            deleted_count += len(batch)
            del pending_messages[:len(batch)]

    async for message in channel.history(limit=None):
        if (
            not message.type.is_deletable()
            or message.pinned
            or (preserve_owner and message.author.id == owner_id)
        ):
            continue
        if max_messages is not None and deleted_count + len(pending_messages) >= max_messages:
            break

        if message.created_at <= cutoff:
            await delete_pending()
            await message.delete()
            deleted_count += 1
        else:
            pending_messages.append(message)
            if len(pending_messages) == 100:
                await delete_pending()

    await delete_pending()
    return deleted_count


def bot_can_clear_channel(interaction: discord.Interaction) -> bool:
    permissions = interaction.channel.permissions_for(interaction.guild.me)
    return permissions.manage_messages and permissions.read_message_history


def clear_permission_error_embed():
    embed = discord.Embed(
        title="Sin permisos",
        description="El bot necesita `Manage Messages` y `Read Message History` en este canal.",
        color=config.COLOR_EMBED,
    )
    embed.set_footer(text="NexusStore © Todos los derechos reservados")
    return embed


class FullClearConfirmView(discord.ui.View):
    def __init__(self, requester_id: int, channel_id: int):
        super().__init__(timeout=60)
        self.requester_id = requester_id
        self.channel_id = channel_id
        self.message = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.requester_id:
            await interaction.response.send_message(
                "Solo quien inició este `/fullclear` puede confirmar la limpieza.",
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="Borrar mensajes", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.channel_id != self.channel_id or not bot_can_clear_channel(interaction):
            await interaction.response.send_message(embed=clear_permission_error_embed(), ephemeral=True)
            return

        await interaction.response.edit_message(
            content="🧹 Limpiando el historial de este canal…",
            embed=None,
            view=None,
        )
        try:
            deleted_count = await delete_channel_messages(
                interaction.channel,
                interaction.guild.owner_id,
            )
        except discord.Forbidden:
            logger.exception(f"Permisos insuficientes durante /fullclear en #{interaction.channel.name}")
            await interaction.followup.send(
                "Discord no permitió completar la limpieza. Puede que algunos mensajes ya se hayan borrado.",
                ephemeral=True,
            )
            return
        except discord.HTTPException as error:
            logger.exception(f"Error de Discord durante /fullclear en #{interaction.channel.name}: {error}")
            await interaction.followup.send(
                f"Discord detuvo la limpieza antes de terminar. Error: `{type(error).__name__}`.",
                ephemeral=True,
            )
            return

        await interaction.followup.send(
            f"✅ Se eliminaron **{deleted_count} mensajes**. Se conservaron los mensajes fijados y los del dueño.",
            ephemeral=True,
        )

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(
            content="Limpieza cancelada; no se borraron mensajes.",
            embed=None,
            view=None,
        )

    async def on_timeout(self):
        if self.message is not None:
            try:
                await self.message.edit(
                    content="La confirmación expiró; no se borraron mensajes.",
                    embed=None,
                    view=None,
                )
            except discord.HTTPException as error:
                logger.warning(f"No pude actualizar la confirmación expirada de /fullclear: {error}")


@bot.tree.command(name="clear", description="Elimina una cantidad de mensajes del canal actual")
@app_commands.describe(cantidad="Cantidad de mensajes que quieres borrar (0-10000)")
@has_co_admin_access()
async def clear_messages(
    interaction: discord.Interaction,
    cantidad: app_commands.Range[int, 0, 10000],
):
    await interaction.response.defer(ephemeral=True)
    if not bot_can_clear_channel(interaction):
        await interaction.followup.send(embed=clear_permission_error_embed(), ephemeral=True)
        return
    if cantidad == 0:
        await interaction.followup.send("No se borraron mensajes: la cantidad solicitada fue 0.", ephemeral=True)
        return

    try:
        deleted_count = await delete_channel_messages(
            interaction.channel,
            interaction.guild.owner_id,
            max_messages=cantidad,
            preserve_owner=False,
        )
    except discord.Forbidden:
        logger.exception(f"Permisos insuficientes durante /clear en #{interaction.channel.name}")
        await interaction.followup.send(
            "Discord no permitió completar la limpieza. Puede que algunos mensajes ya se hayan borrado.",
            ephemeral=True,
        )
        return
    except discord.HTTPException as error:
        logger.exception(f"Error de Discord durante /clear en #{interaction.channel.name}: {error}")
        await interaction.followup.send(
            f"Discord detuvo la limpieza antes de terminar. Error: `{type(error).__name__}`.",
            ephemeral=True,
        )
        return

    await interaction.followup.send(
        f"✅ Se eliminaron **{deleted_count} de {cantidad} mensajes solicitados**. "
        "Se conservaron los mensajes fijados; también se incluyeron los del dueño.",
        ephemeral=True,
    )


@bot.tree.command(name="fullclear", description="Solicita borrar todo el historial del canal actual")
@has_co_admin_access()
async def fullclear_messages(interaction: discord.Interaction):
    if not bot_can_clear_channel(interaction):
        await interaction.response.send_message(embed=clear_permission_error_embed(), ephemeral=True)
        return

    embed = discord.Embed(
        title="⚠️ Confirmar limpieza completa",
        description=(
            f"Esto eliminará todos los mensajes borrables del canal {interaction.channel.mention}, "
            "incluidos los de más de 14 días. Los mensajes fijados y los del dueño se conservarán.\n\n"
            "Esta acción no se puede deshacer."
        ),
        color=config.COLOR_EMBED,
    )
    view = FullClearConfirmView(interaction.user.id, interaction.channel_id)
    await interaction.response.send_message(
        embed=embed,
        view=view,
        ephemeral=True,
    )
    view.message = await interaction.original_response()

@bot.tree.command(name="clear_user", description="Elimina mensajes de un usuario específico")
@app_commands.describe(
    usuario="Usuario cuyos mensajes quieres eliminar",
    cantidad="Número de mensajes a eliminar (1-100), o 'todos' para eliminar todos"
)
@has_co_admin_access()
async def clear_user_messages(interaction: discord.Interaction, usuario: discord.Member, cantidad: str):
    """Elimina mensajes de un usuario específico"""
    await interaction.response.defer(ephemeral=True)
    
    try:
        # Verificar permisos del bot
        if not interaction.channel.permissions_for(interaction.guild.me).manage_messages:
            embed = discord.Embed(
                title="Sin Permisos",
                description="No tengo permisos para eliminar mensajes en este canal.",
                color=config.COLOR_EMBED
            )
            embed.set_footer(text="NexusStore © Todos los derechos reservados")
            await interaction.followup.send(embed=embed, ephemeral=True)
            return
        
        if usuario.id == interaction.guild.owner_id:
            await interaction.followup.send(
                "No puedes borrar mensajes del dueño del servidor.",
                ephemeral=True,
            )
            return

        # No permitir eliminar mensajes del bot o de administradores (protección)
        if usuario.bot:
            embed = discord.Embed(
                title="Operación no permitida",
                description="No puedo eliminar mensajes de otros bots.",
                color=config.COLOR_EMBED
            )
            embed.set_footer(text="NexusStore © Todos los derechos reservados")
            await interaction.followup.send(embed=embed, ephemeral=True)
            return
        
        # Procesar el parámetro cantidad
        if cantidad.lower() == 'todos':
            # Eliminar todos los mensajes del usuario
            try:
                deleted = await interaction.channel.purge(
                    limit=None, 
                    check=lambda m: m.author == usuario and not m.pinned
                )
                count = len(deleted)
                
                embed = discord.Embed(
                    title="Mensajes de Usuario Eliminados",
                    description=f"Se eliminaron **{count} mensajes** de {usuario.mention}.\n(Los mensajes anclados fueron preservados)",
                    color=config.COLOR_EMBED
                )
                embed.set_thumbnail(url=usuario.display_avatar.url)
                embed.set_footer(text=f"Limpiado por {interaction.user.name} | NexusStore © Todos los derechos reservados")
                embed.timestamp = discord.utils.utcnow()
                
                # Enviar confirmación temporal
                temp_msg = await interaction.followup.send(embed=embed, ephemeral=False)
                
                # Eliminar el mensaje de confirmación después de 5 segundos
                await asyncio.sleep(5)
                try:
                    await temp_msg.delete()
                except:
                    pass
                    
            except discord.Forbidden:
                embed = discord.Embed(
                    title="Error",
                    description="No puedo eliminar mensajes antiguos (más de 14 días).",
                    color=config.COLOR_EMBED
                )
                embed.set_footer(text="NexusStore © Todos los derechos reservados")
                await interaction.followup.send(embed=embed, ephemeral=True)
                
            except Exception as e:
                embed = discord.Embed(
                    title="Error",
                    description=f"Ocurrió un error al limpiar mensajes del usuario: {type(e).__name__}",
                    color=config.COLOR_EMBED
                )
                embed.set_footer(text="NexusStore © Todos los derechos reservados")
                await interaction.followup.send(embed=embed, ephemeral=True)
                
        else:
            # Intentar convertir a número
            try:
                num = int(cantidad)
                if num < 1 or num > 100:
                    raise ValueError
                
                # Eliminar la cantidad especificada del usuario
                deleted = await interaction.channel.purge(
                    limit=num, 
                    check=lambda m: m.author == usuario and not m.pinned
                )
                count = len(deleted)
                
                embed = discord.Embed(
                    title="Mensajes de Usuario Eliminados",
                    description=f"Se eliminaron **{count} mensajes** de {usuario.mention}.",
                    color=config.COLOR_EMBED
                )
                embed.set_thumbnail(url=usuario.display_avatar.url)
                embed.set_footer(text=f"Limpiado por {interaction.user.name} | NexusStore © Todos los derechos reservados")
                embed.timestamp = discord.utils.utcnow()
                
                # Enviar confirmación temporal
                temp_msg = await interaction.followup.send(embed=embed, ephemeral=False)
                
                # Eliminar el mensaje de confirmación después de 3 segundos
                await asyncio.sleep(3)
                try:
                    await temp_msg.delete()
                except:
                    pass
                    
            except ValueError:
                embed = discord.Embed(
                    title="Cantidad Inválida",
                    description="Por favor, especifica un número entre 1 y 100, o escribe 'todos'.",
                    color=config.COLOR_EMBED
                )
                embed.add_field(
                    name="Ejemplos:",
                    value="• `/clear_user cantidad:10 @usuario` - Elimina 10 mensajes del usuario\n• `/clear_user cantidad:todos @usuario` - Elimina todos los mensajes del usuario",
                    inline=False
                )
                embed.set_footer(text="NexusStore © Todos los derechos reservados")
                await interaction.followup.send(embed=embed, ephemeral=True)
                
            except discord.Forbidden:
                embed = discord.Embed(
                    title="Error",
                    description="No puedo eliminar mensajes antiguos (más de 14 días).",
                    color=config.COLOR_EMBED
                )
                embed.set_footer(text="NexusStore © Todos los derechos reservados")
                await interaction.followup.send(embed=embed, ephemeral=True)
                
            except Exception as e:
                embed = discord.Embed(
                    title="Error",
                    description=f"Ocurrió un error al eliminar mensajes del usuario: {type(e).__name__}",
                    color=config.COLOR_EMBED
                )
                embed.set_footer(text="NexusStore © Todos los derechos reservados")
                await interaction.followup.send(embed=embed, ephemeral=True)
                
    except Exception as e:
        embed = discord.Embed(
            title="Error Crítico",
            description="Ocurrió un error inesperado. Por favor, inténtalo de nuevo.",
            color=config.COLOR_EMBED
        )
        embed.set_footer(text="NexusStore © Todos los derechos reservados")
        await interaction.followup.send(embed=embed, ephemeral=True)

# Comandos de Versículos Diarios
@bot.tree.command(name="versiculo_hoy", description="Muestra el versículo del día")
@app_commands.checks.cooldown(1, 60.0, key=lambda interaction: interaction.user.id)
async def versiculo_hoy(interaction: discord.Interaction):
    """Muestra el versículo del día actual"""
    await interaction.response.defer()
    
    try:
        # Obtener versículo del día
        verse_data = await get_daily_verse()
        if not verse_data:
            embed = discord.Embed(
                title="❌ Error",
                description="No se pudo obtener el versículo de hoy. Por favor, inténtalo más tarde.",
                color=config.COLOR_EMBED
            )
            embed.set_footer(text="NexusStore © Todos los derechos reservados")
            await interaction.followup.send(embed=embed, ephemeral=True)
            return
        
        # Crear y enviar embed
        embed = create_verse_embed(verse_data)
        await interaction.followup.send(embed=embed)
        
    except Exception as e:
        logger.error(f"Error en comando versiculo_hoy: {e}")
        embed = discord.Embed(
            title="❌ Error",
            description="Ocurrió un error al obtener el versículo.",
            color=config.COLOR_EMBED
        )
        embed.set_footer(text="NexusStore © Todos los derechos reservados")
        await interaction.followup.send(embed=embed, ephemeral=True)

@bot.tree.command(name="versiculo_aleatorio", description="Muestra un versículo aleatorio")
@app_commands.checks.cooldown(1, 60.0, key=lambda interaction: interaction.user.id)
async def versiculo_aleatorio(interaction: discord.Interaction):
    """Muestra un versículo aleatorio de la Biblia"""
    await interaction.response.defer()
    
    try:
        # Obtener versículo aleatorio
        verse_data = await VerseSource.get_random_bible_verse()
        if not verse_data:
            embed = discord.Embed(
                title="❌ Error",
                description="No se pudo obtener un versículo aleatorio.",
                color=config.COLOR_EMBED
            )
            embed.set_footer(text="NexusStore © Todos los derechos reservados")
            await interaction.followup.send(embed=embed, ephemeral=True)
            return
        
        # Crear y enviar embed
        embed = create_verse_embed(verse_data)
        await interaction.followup.send(embed=embed)
        
    except Exception as e:
        logger.error(f"Error en comando versiculo_aleatorio: {e}")
        embed = discord.Embed(
            title="❌ Error",
            description="Ocurrió un error al obtener el versículo aleatorio.",
            color=config.COLOR_EMBED
        )
        embed.set_footer(text="NexusStore © Todos los derechos reservados")
        await interaction.followup.send(embed=embed, ephemeral=True)

@bot.tree.command(name="enviar_versiculo", description="Envía el versículo del día manualmente")
@has_admin_role()
async def enviar_versiculo(interaction: discord.Interaction):
    """Envía manualmente el versículo del día al canal configurado"""
    await interaction.response.defer(ephemeral=True)
    
    try:
        # Verificar que el canal esté configurado
        if config.VERSE_CHANNEL_ID is None:
            embed = discord.Embed(
                title="❌ Canal no configurado",
                description="No hay canal de versículos configurado.",
                color=config.COLOR_EMBED
            )
            embed.set_footer(text="NexusStore © Todos los derechos reservados")
            await interaction.followup.send(embed=embed, ephemeral=True)
            return
        
        # Obtener canal
        channel = interaction.guild.get_channel(config.VERSE_CHANNEL_ID)
        if not channel or not isinstance(channel, discord.TextChannel):
            embed = discord.Embed(
                title="❌ Canal no encontrado",
                description="No se encontró el canal de versículos en este servidor.",
                color=config.COLOR_EMBED
            )
            embed.set_footer(text="NexusStore © Todos los derechos reservados")
            await interaction.followup.send(embed=embed, ephemeral=True)
            return
        
        # Obtener y enviar versículo
        verse_data = await get_daily_verse()
        if not verse_data:
            embed = discord.Embed(
                title="❌ Error",
                description="No se pudo obtener el versículo del día.",
                color=config.COLOR_EMBED
            )
            embed.set_footer(text="NexusStore © Todos los derechos reservados")
            await interaction.followup.send(embed=embed, ephemeral=True)
            return
        
        # Enviar versículo al canal
        embed = create_verse_embed(verse_data)
        await channel.send(embed=embed)
        
        # Confirmación al administrador
        confirm_embed = discord.Embed(
            title="✅ Versículo Enviado",
            description=f"El versículo del día ha sido enviado a #{channel.name}.",
            color=config.COLOR_EMBED
        )
        confirm_embed.set_footer(text="NexusStore © Todos los derechos reservados")
        await interaction.followup.send(confirm_embed, ephemeral=True)
        
        logger.info(f"Versículo manual enviado por {interaction.user.name} a {channel.name}")
        
    except Exception as e:
        logger.error(f"Error en comando enviar_versiculo: {e}")
        embed = discord.Embed(
            title="❌ Error",
            description="Ocurrió un error al enviar el versículo.",
            color=config.COLOR_EMBED
        )
        embed.set_footer(text="NexusStore © Todos los derechos reservados")
        await interaction.followup.send(embed=embed, ephemeral=True)

@bot.tree.command(name="versiculo_estado", description="Muestra el estado del sistema de versículos")
@has_admin_role()
async def versiculo_estado(interaction: discord.Interaction):
    """Muestra el estado actual del sistema de versículos diarios"""
    try:
        # Obtener información del estado
        enabled = config.VERSE_ENABLED
        channel_id = config.VERSE_CHANNEL_ID
        time_config = config.VERSE_TIME
        timezone_config = config.VERSE_TIMEZONE
        
        # Crear embed de estado
        embed = discord.Embed(
            title="Estado del Sistema de Versículos",
            color=config.COLOR_EMBED
        )
        
        # Estado del sistema
        status = "Activado" if enabled else "Desactivado"
        embed.add_field(
            name="Estado del Sistema",
            value=status,
            inline=True
        )
        
        # Canal configurado
        if channel_id:
            channel = interaction.guild.get_channel(channel_id)
            channel_name = channel.name if channel else "No encontrado"
            embed.add_field(
                name="Canal de Envío",
                value=f"#{channel_name} (ID: {channel_id})",
                inline=True
            )
        else:
            embed.add_field(
                name="Canal de Envío",
                value="No configurado",
                inline=True
            )
        
        # Hora de envío
        embed.add_field(
            name="Hora de Envío",
            value=f"{time_config} ({timezone_config})",
            inline=True
        )
        
        # Próximo envío
        if enabled:
            try:
                timezone = pytz.timezone(timezone_config)
                hour, minute = map(int, time_config.split(':'))
                
                now = datetime.now(timezone)
                next_send = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
                
                if now >= next_send:
                    next_send += timedelta(days=1)
                
                time_until = next_send - now
                hours = int(time_until.total_seconds() // 3600)
                minutes = int((time_until.total_seconds() % 3600) // 60)
                
                embed.add_field(
                    name="Próximo Envío",
                    value=f"{next_send.strftime('%d/%m/%Y %H:%M')} (en {hours}h {minutes}m)",
                    inline=False
                )
            except:
                embed.add_field(
                    name="📅 Próximo Envío",
                    value="Error calculando próximo envío",
                    inline=False
                )
        
        embed.set_footer(text="NexusStore © Todos los derechos reservados")
        embed.timestamp = discord.utils.utcnow()
        
        await interaction.response.send_message(embed=embed, ephemeral=True)
        
    except Exception as e:
        logger.error(f"Error en comando versiculo_estado: {e}")
        embed = discord.Embed(
            title="❌ Error",
            description="Ocurrió un error al obtener el estado del sistema.",
            color=config.COLOR_EMBED
        )
        embed.set_footer(text="NexusStore © Todos los derechos reservados")
        await interaction.response.send_message(embed=embed, ephemeral=True)

# Manejo de errores mejorado
@bot.tree.error
async def on_command_error(interaction: discord.Interaction, error):
    try:
        # Ignorar errores de interacción duplicada
        if isinstance(error, (app_commands.CommandInvokeError, app_commands.AppCommandError)):
            if "already been acknowledged" in str(error) or "Interaction has already been responded" in str(error):
                return  # Ignorar silenciosamente
        
        if isinstance(error, ChannelRestrictionError):
            embed = discord.Embed(
                title="Canal no permitido",
                description=str(error),
                color=config.COLOR_EMBED
            )
            embed.set_footer(text="NexusStore © Todos los derechos reservados")
            try:
                if not interaction.response.is_done():
                    await interaction.response.send_message(embed=embed, ephemeral=True)
                else:
                    await interaction.followup.send(embed=embed, ephemeral=True)
            except:
                pass
            return

        if isinstance(error, app_commands.CheckFailure):
            # Error de permisos personalizado (nuestro decorador has_admin_role)
            admin_role = interaction.guild.get_role(config.ADMIN_ROLE_ID) if config.ADMIN_ROLE_ID else None
            role_name = admin_role.name if admin_role else "Administrador"
            
            embed = discord.Embed(
                title="Rol Requerido",
                description=f"Necesitas el rol **{role_name}** para usar este comando.",
                color=config.COLOR_EMBED
            )
            embed.set_footer(text="NexusStore © Todos los derechos reservados")
            
            try:
                if not interaction.response.is_done():
                    await interaction.response.send_message(embed=embed, ephemeral=True)
                else:
                    await interaction.followup.send(embed=embed, ephemeral=True)
            except:
                pass  # Silenciar cualquier error en el manejador de errores
                
        elif isinstance(error, app_commands.CommandInvokeError):
            logger.error(f"Error en comando: {error.original}")
            embed = discord.Embed(
                title="Error al ejecutar comando",
                description="Ocurrió un error al ejecutar el comando. Por favor, inténtalo de nuevo.",
                color=config.COLOR_EMBED
            )
            embed.set_footer(text="NexusStore © Todos los derechos reservados")
            
            try:
                if not interaction.response.is_done():
                    await interaction.response.send_message(embed=embed, ephemeral=True)
                else:
                    await interaction.followup.send(embed=embed, ephemeral=True)
            except:
                pass
                
        else:
            logger.error(f"Error no manejado: {type(error).__name__}: {error}")
            try:
                if not interaction.response.is_done():
                    await interaction.response.send_message("Ocurrió un error inesperado.", ephemeral=True)
                else:
                    await interaction.followup.send("Ocurrió un error inesperado.", ephemeral=True)
            except:
                pass
                
    except Exception as e:
        logger.error(f"Error crítico en manejador de errores: {e}")


# --- COMANDOS DE SORTEOS (SLASH & PREFIX) ---

@bot.tree.command(name="drop", description="Configura y publica un Drop en el canal de Drops")
@app_commands.guild_only()
@app_commands.describe(
    premio="Premio del Drop (máximo 100 caracteres)",
    descripcion="Descripción del premio (máximo 1024 caracteres)",
    duracion="Cuánto tiempo durará (ej. 10m, 30m, 1h)",
    ganadores="Cantidad de ganadores (de 1 a 20)",
    imagen="Adjunta una imagen del premio (opcional)",
)
async def create_drop_command(
    interaction: discord.Interaction,
    premio: str,
    descripcion: str,
    duracion: str,
    ganadores: int,
    imagen: Optional[discord.Attachment] = None,
):
    if interaction.guild is None or not is_drop_channel(interaction.guild, interaction.channel_id):
        channel = get_drop_channel(interaction.guild) if interaction.guild else None
        allowed_channel = channel.mention if channel else f"#{config.DROP_CHANNEL_NAME}"
        await interaction.response.send_message(
            f"❌ `/drop` solo se puede usar en {allowed_channel}.",
            ephemeral=True,
        )
        return

    if not can_manage_drop(interaction.user):
        await interaction.response.send_message(
            "❌ Solo el dueño o el Staff autorizado puede crear un Drop.",
            ephemeral=True,
        )
        return

    prize = premio.strip()
    description = descripcion.strip()
    if not prize or len(prize) > 100 or not description or len(description) > 1024:
        await interaction.response.send_message(
            "El premio debe tener entre 1 y 100 caracteres y la descripción entre 1 y 1024.",
            ephemeral=True,
        )
        return

    duration_seconds = parse_duration(duracion.strip())
    if duration_seconds is None or not 60 <= duration_seconds <= 30 * 86400:
        await interaction.response.send_message(
            "La duración debe ser de al menos 1 minuto y como máximo 30 días "
            "(por ejemplo: `10m`, `30m`, `1h` o `2d`).",
            ephemeral=True,
        )
        return
    if not 1 <= ganadores <= 20:
        await interaction.response.send_message(
            "La cantidad de ganadores debe estar entre 1 y 20.",
            ephemeral=True,
        )
        return

    if imagen is not None and (
        not imagen.content_type or not imagen.content_type.startswith("image/")
    ):
        await interaction.response.send_message("El archivo adjunto debe ser una imagen.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)
    image_file = None
    image_url = None
    if imagen is not None:
        try:
            image_file = await imagen.to_file()
            image_url = f"attachment://{image_file.filename}"
        except discord.HTTPException as error:
            logger.exception(f"No pude leer la imagen adjunta al Drop: {error}")
            await interaction.followup.send("No pude procesar la imagen adjunta.", ephemeral=True)
            return

    channel = interaction.channel
    drop = {
        "message_id": None,
        "guild_id": interaction.guild.id,
        "channel_id": channel.id,
        "creator_id": interaction.user.id,
        "prize": prize,
        "description": description,
        "image_url": image_url,
        "winners_count": ganadores,
        "participants": [],
        "winner_ids": [],
        "end_time": discord.utils.utcnow().timestamp() + duration_seconds,
        "ended": False,
        "result_published": False,
    }

    message_options = {
        "embed": build_drop_embed(drop),
        "allowed_mentions": discord.AllowedMentions.none(),
    }
    if image_file is not None:
        message_options["file"] = image_file

    try:
        message = await channel.send(**message_options)
    except Exception as error:
        logger.exception(f"No pude publicar el Drop en #{channel.name}: {error}")
        await interaction.followup.send(
            "No pude publicar el Drop. Verifica los permisos del bot y el tamaño de la imagen.",
            ephemeral=True,
        )
        return

    drop["message_id"] = message.id
    if image_file is not None:
        if message.attachments:
            drop["image_url"] = message.attachments[0].url
        else:
            logger.warning(f"Discord no devolvió el adjunto del Drop {message.id}")

    try:
        await create_drop_record(drop)
    except Exception as error:
        logger.exception(f"No pude guardar el Drop {message.id}: {error}")
        await interaction.followup.send(
            "No pude guardar el Drop, por eso no activé los botones. Revisa los logs del bot.",
            ephemeral=True,
        )
        return

    try:
        await message.edit(view=DropView())
    except discord.HTTPException as error:
        logger.exception(f"No pude activar los botones del Drop {message.id}: {error}")
        await interaction.followup.send(
            "El Drop se guardó, pero no pude activar sus botones. Revisa los permisos del bot.",
            ephemeral=True,
        )
        return

    await interaction.followup.send("✅ Drop publicado correctamente en este canal.", ephemeral=True)


@bot.tree.command(name="sorteo_iniciar", description="Inicia un nuevo sorteo")
@has_admin_role()
@app_commands.describe(
    duracion="Duración del sorteo (ej. 10s, 5m, 2h, 1d)",
    ganadores="Número de ganadores a elegir",
    premio="El premio del sorteo",
    imagen="Foto del premio (opcional)",
)
async def sorteo_iniciar_slash(
    interaction: discord.Interaction,
    duracion: str,
    ganadores: int,
    premio: str,
    imagen: Optional[discord.Attachment] = None,
):
    await interaction.response.defer(ephemeral=True)
    
    seconds = parse_duration(duracion)
    if not seconds:
        await interaction.followup.send("Formato de duración inválido. Usa s (segundos), m (minutos), h (horas) o d (días). Ej. `10m`, `2h`.", ephemeral=True)
        return
        
    if ganadores <= 0:
        await interaction.followup.send("El número de ganadores debe ser mayor a 0.", ephemeral=True)
        return

    image_bytes = None
    image_filename = None
    if imagen is not None:
        image_extensions = {
            "image/jpeg": "jpg",
            "image/jpg": "jpg",
            "image/png": "png",
            "image/gif": "gif",
            "image/webp": "webp",
        }
        image_extension = image_extensions.get(imagen.content_type or "")
        if image_extension is None:
            await interaction.followup.send(
                "Adjunta una imagen JPG, PNG, GIF o WEBP.",
                ephemeral=True,
            )
            return
        image_filename = f"sorteo-premio.{image_extension}"
        try:
            image_bytes = await imagen.read()
        except discord.HTTPException as error:
            logger.error(f"No pude leer la imagen del sorteo: {error}")
            await interaction.followup.send(
                "No pude leer la imagen adjunta. Inténtalo de nuevo.",
                ephemeral=True,
            )
            return
        
    end_timestamp = discord.utils.utcnow().timestamp() + seconds
    
    embed = discord.Embed(
        title="NUEVO SORTEO",
        description=f"Pulsa el botón de abajo para participar.\n\n**Premio:** {premio}\n**Ganadores:** {ganadores}\n**Participantes:** 0\n**Finaliza:** <t:{int(end_timestamp)}:R>",
        color=config.COLOR_EMBED
    )
    if image_filename is not None:
        embed.set_image(url=f"attachment://{image_filename}")
    embed.set_footer(text="NexusStore © Todos los derechos reservados")
    embed.timestamp = discord.utils.utcnow()
    
    view = GiveawayView()

    if image_bytes is not None and image_filename is not None:
        message = await interaction.channel.send(
            embed=embed,
            view=view,
            file=discord.File(io.BytesIO(image_bytes), filename=image_filename),
        )
    else:
        message = await interaction.channel.send(embed=embed, view=view)
    
    giveaways = load_giveaways()
    giveaways.append({
        "message_id": message.id,
        "channel_id": interaction.channel.id,
        "guild_id": interaction.guild.id,
        "creator_id": interaction.user.id,
        "prize": premio,
        "end_time": end_timestamp,
        "winners_count": ganadores,
        "participants": [],
        "ended": False
    })
    save_giveaways(giveaways)
    
    await interaction.followup.send(f"Sorteo iniciado correctamente para **{premio}**.", ephemeral=True)

# --- COMANDOS DE FINALIZAR SORTEO ---

@bot.tree.command(name="sorteo_finalizar", description="Finaliza un sorteo activo inmediatamente")
@has_admin_role()
@app_commands.describe(id_mensaje="ID del mensaje del sorteo")
async def sorteo_finalizar_slash(interaction: discord.Interaction, id_mensaje: str):
    await interaction.response.defer(ephemeral=True)
    try:
        msg_id = int(id_mensaje)
    except ValueError:
        await interaction.followup.send("El ID de mensaje debe ser un número válido.", ephemeral=True)
        return
        
    giveaways = load_giveaways()
    giveaway = next((g for g in giveaways if g["message_id"] == msg_id), None)
    if not giveaway:
        await interaction.followup.send("No se encontró ningún sorteo con ese ID de mensaje.", ephemeral=True)
        return
        
    if giveaway.get("ended", False):
        await interaction.followup.send("Este sorteo ya ha finalizado.", ephemeral=True)
        return
        
    await end_giveaway(msg_id)
    await interaction.followup.send("Sorteo finalizado con éxito.", ephemeral=True)

# --- COMANDOS DE CANCELAR SORTEO ---

@bot.tree.command(name="sorteo_cancelar", description="Cancela un sorteo activo sin elegir ganadores")
@has_admin_role()
@app_commands.describe(id_mensaje="ID del mensaje del sorteo")
async def sorteo_cancelar_slash(interaction: discord.Interaction, id_mensaje: str):
    await interaction.response.defer(ephemeral=True)
    try:
        msg_id = int(id_mensaje)
    except ValueError:
        await interaction.followup.send("El ID de mensaje debe ser un número válido.", ephemeral=True)
        return
        
    giveaways = load_giveaways()
    giveaway = next((g for g in giveaways if g["message_id"] == msg_id), None)
    if not giveaway:
        await interaction.followup.send("No se encontró ningún sorteo con ese ID de mensaje.", ephemeral=True)
        return
        
    if giveaway.get("ended", False):
        await interaction.followup.send("Este sorteo ya ha finalizado y no se puede cancelar.", ephemeral=True)
        return
        
    giveaway["ended"] = True
    save_giveaways(giveaways)
    
    try:
        guild = bot.get_guild(giveaway["guild_id"]) or await bot.fetch_guild(giveaway["guild_id"])
        channel = guild.get_channel(giveaway["channel_id"]) or await bot.fetch_channel(giveaway["channel_id"])
        message = await channel.fetch_message(msg_id)
        
        embed = message.embeds[0]
        embed.description = f"**Premio:** {giveaway['prize']}\n\nEste sorteo ha sido cancelado por un administrador."
        embed.color=config.COLOR_EMBED
        await message.edit(embed=embed, view=None)
    except Exception as e:
        logger.error(f"Error cancelando sorteo en Discord: {e}")
        
    await interaction.followup.send("Sorteo cancelado con éxito.", ephemeral=True)



@bot.tree.command(name="agregar_rol_faltantes", description="Agrega el rol automático a los usuarios que no lo tengan")
@has_admin_role()
async def agregar_rol_faltantes(interaction: discord.Interaction):
    """Assign AUTO_ROLE_ID to members missing it."""
    await interaction.response.defer(ephemeral=True)
    role = interaction.guild.get_role(config.AUTO_ROLE_ID)
    if role is None:
        try:
            role = await interaction.guild.fetch_role(config.AUTO_ROLE_ID)
        except Exception as e:
            embed = discord.Embed(
                title="Error",
                description=f"No se pudo obtener el rol con ID {config.AUTO_ROLE_ID}: {e}",
                color=config.COLOR_EMBED
            )
            embed.set_footer(text="NexusStore © Todos los derechos reservados")
            await interaction.followup.send(embed=embed, ephemeral=True)
            return
    added = 0
    failed = 0
    async for member in interaction.guild.fetch_members(limit=None):
        if role not in member.roles:
            try:
                await member.add_roles(role)
                added += 1
                await asyncio.sleep(0.5)
            except discord.Forbidden:
                failed += 1
            except Exception:
                failed += 1
    embed = discord.Embed(
        title="Asignación completada",
        description=f"Se asignó el rol a **{added}** usuarios.\nFallos: **{failed}**.",
        color=config.COLOR_EMBED
    )
    embed.set_footer(text="NexusStore © Todos los derechos reservados")
    await interaction.followup.send(embed=embed, ephemeral=True)

# --- COMANDOS DE REROLL SORTEO ---

@bot.tree.command(name="sorteo_reroll", description="Elige nuevos ganadores de un sorteo finalizado")
@has_admin_role()
@app_commands.describe(id_mensaje="ID del mensaje del sorteo")
async def sorteo_reroll_slash(interaction: discord.Interaction, id_mensaje: str):
    await interaction.response.defer(ephemeral=True)
    try:
        msg_id = int(id_mensaje)
    except ValueError:
        await interaction.followup.send("El ID de mensaje debe ser un número válido.", ephemeral=True)
        return
        
    giveaways = load_giveaways()
    giveaway = next((g for g in giveaways if g["message_id"] == msg_id), None)
    if not giveaway:
        await interaction.followup.send("No se encontró ningún sorteo con ese ID de mensaje.", ephemeral=True)
        return
        
    if not giveaway.get("ended", False):
        await interaction.followup.send("Este sorteo aún no ha finalizado.", ephemeral=True)
        return
        
    participants = giveaway["participants"]
    if not participants:
        await interaction.followup.send("No hubo participantes en este sorteo para elegir ganadores.", ephemeral=True)
        return
        
    import random
    winners_count = giveaway["winners_count"]
    actual_winners_count = min(len(participants), winners_count)
    winners_ids = random.sample(participants, actual_winners_count)
    winners_mentions = ", ".join([f"<@{uid}>" for uid in winners_ids])
    
    try:
        guild = bot.get_guild(giveaway["guild_id"]) or await bot.fetch_guild(giveaway["guild_id"])
        channel = guild.get_channel(giveaway["channel_id"]) or await bot.fetch_channel(giveaway["channel_id"])
        message = await channel.fetch_message(msg_id)
        
        embed = message.embeds[0]
        embed.description = f"**Premio:** {giveaway['prize']}\n**Ganadores (Reroll):** {winners_mentions}\n**Participantes:** {len(participants)}\n\nEl sorteo ha finalizado."
        embed.color=config.COLOR_EMBED
        await message.edit(embed=embed, view=None)
        ticket_channel = bot.get_channel(config.TICKET_OPEN_CHANNEL_ID)
        ticket_mention = (
            ticket_channel.mention
            if ticket_channel is not None
            else f"<#{config.TICKET_OPEN_CHANNEL_ID}>"
        )
        await channel.send(
            f"🎉 ¡Felicidades {winners_mentions}! Ganaste **{giveaway['prize']}**. "
            f"Abre un ticket en {ticket_mention} para reclamar tu premio. (Reroll)",
            allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False),
        )
    except Exception as e:
        logger.error(f"Error realizando reroll: {e}")
        await interaction.followup.send("Ocurrió un error al contactar al canal o mensaje.", ephemeral=True)
        return
        
    await interaction.followup.send("Reroll realizado con éxito.", ephemeral=True)


if __name__ == "__main__":
    async def main():
        async with bot:
            await bot.start_health_server()
            await bot.start(config.BOT_TOKEN)

    asyncio.run(main())
