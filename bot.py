import discord
from discord import app_commands
import asyncio
import os
import random
import re
import time
import logging
import threading
import httpx
from flask import Flask
from seleniumbase import sb_cdp

# ---------------------------------------------------------------------------
# CONFIGURACIÓN
# ---------------------------------------------------------------------------

TOKEN = os.getenv("DISCORD_TOKEN", "TU_TOKEN_AQUI")
TARGET_URL = "https://nftools.top/tools/nftoken-link/"

# Fuentes de proxies gratis. Se prueban en orden hasta que una responda.
PROXY_SOURCES = [
    "https://cdn.jsdelivr.net/gh/proxyscrape/free-proxy-list@main/proxies/all/data.txt",
    "https://raw.githubusercontent.com/proxmint/free-proxy-list/main/proxies/all.txt",
    "https://raw.githubusercontent.com/stormsia/proxy-list/main/working_proxies.txt",
    "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/http.txt",
]

# Códigos de país que acepta el dropdown de nftools.
VALID_REGIONS = {
    "US", "GB", "CA", "AU", "DE", "FR", "ES", "IT", "MX", "AR", "CO", "CL",
    "PE", "BR", "JP", "KR", "IN", "NL", "SE", "NO", "DK", "FI", "PL", "TR",
    "SA", "AE", "EG", "ZA", "NG", "KE", "PH", "ID", "TH", "VN", "MY", "SG",
}

# Parámetros de operación
PROXY_CACHE_TTL = 240          # segundos antes de refrescar la lista
MAX_RETRIES = 5                # intentos por comando
TURNSTILE_WAIT = 15            # ciclos esperando que pase Turnstile
TOKEN_WAIT = 30                # segundos esperando el nftoken
MAX_PROXY_FAILS = 3            # fallos antes de descartar un proxy

# Logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger("nftoken-bot")

# ---------------------------------------------------------------------------
# HEALTH SERVER (para que Railway no diga "aplicación no respondió")
# ---------------------------------------------------------------------------

app = Flask(__name__)


@app.route("/")
def health():
    return "OK", 200


@app.route("/healthz")
def healthz():
    return {"status": "alive", "ts": time.time()}, 200


def run_web():
    port = int(os.getenv("PORT", "8080"))
    log.info(f"Health server escuchando en 0.0.0.0:{port}")
    app.run(host="0.0.0.0", port=port, use_reloader=False)


threading.Thread(target=run_web, daemon=True).start()

# ---------------------------------------------------------------------------
# GESTIÓN DE PROXIES GRATIS
# ---------------------------------------------------------------------------

_proxy_cache: list[str] = []
_proxy_cache_time: float = 0.0
_proxy_fails: dict[str, int] = {}
_proxy_lock = asyncio.Lock()


def _clean_proxy_line(line: str) -> str | None:
    """Limpia una línea de proxy y devuelve 'host:port' o None."""
    line = line.strip()
    if not line or line.startswith("#") or ":" not in line:
        return None
    if "://" in line:
        line = line.split("://", 1)[1]
    if line.count(":") != 1:
        return None
    host, port = line.split(":", 1)
    if not host or not port.isdigit():
        return None
    return f"{host}:{port}"


async def fetch_proxies() -> list[str]:
    """Descarga proxies desde la primera fuente que responda."""
    async with httpx.AsyncClient(timeout=20, follow_redirects=True) as c:
        for url in PROXY_SOURCES:
            try:
                r = await c.get(url)
                if r.status_code != 200:
                    log.warning(f"Fuente falló ({r.status_code}): {url}")
                    continue
                cleaned = []
                for l in r.text.splitlines():
                    p = _clean_proxy_line(l)
                    if p:
                        cleaned.append(p)
                if cleaned:
                    log.info(f"Proxies cargados: {len(cleaned)} desde {url}")
                    return cleaned
            except Exception as e:
                log.warning(f"Error descargando {url}: {e}")
                continue
    return []


async def refresh_proxies_if_needed():
    """Refresca la lista si expiró el TTL o está vacía."""
    global _proxy_cache, _proxy_cache_time
    now = time.time()
    if _proxy_cache and (now - _proxy_cache_time) < PROXY_CACHE_TTL:
        return
    async with _proxy_lock:
        if _proxy_cache and (time.time() - _proxy_cache_time) < PROXY_CACHE_TTL:
            return
        _proxy_cache = await fetch_proxies()
        _proxy_cache_time = time.time()


async def pick_proxy() -> str | None:
    """Elige un proxy aleatorio descartando los que fallaron demasiado."""
    await refresh_proxies_if_needed()
    if not _proxy_cache:
        return None
    candidates = [p for p in _proxy_cache if _proxy_fails.get(p, 0) < MAX_PROXY_FAILS]
    if not candidates:
        _proxy_fails.clear()
        candidates = _proxy_cache
    return random.choice(candidates)


def mark_proxy_fail(proxy: str | None):
    if not proxy:
        return
    _proxy_fails[proxy] = _proxy_fails.get(proxy, 0) + 1
    if _proxy_fails[proxy] >= MAX_PROXY_FAILS:
        log.info(f"Proxy descartado por fallos: {proxy}")


# ---------------------------------------------------------------------------
# CONSTRUCCIÓN DE LINKS NFToken
# ---------------------------------------------------------------------------

def build_links(token: str) -> dict:
    """Construye los 3 links NFToken a partir del token."""
    return {
        "TV": f"https://netflix.com/tv2?nftoken={token}",
        "PC": f"https://netflix.com/?nftoken={token}",
        "Mobile": f"https://netflix.com/unsupported?nftoken={token}",
    }


# ---------------------------------------------------------------------------
# GENERACIÓN CON SELENIUMBASE CDP MODE
# ---------------------------------------------------------------------------

def _select_country(sb, region: str):
    """Intenta seleccionar el país con varios fallbacks."""
    # 1. Select nativo
    try:
        sb.select_option_by_text("select", region)
        return True
    except Exception:
        pass

    # 2. Dropdown custom (Radix, Headless UI)
    try:
        sb.click("button[role='combobox'], [data-radix-collection-item]")
        sb.sleep(0.5)
        sb.click(f"text={region}")
        return True
    except Exception:
        pass

    # 3. JS forzado sobre el select
    try:
        sb.execute_script(f"""
            const sel = document.querySelector('select');
            if (sel) {{
                for (let o of sel.options) {{
                    if (o.value === '{region}' || o.text.includes('{region}')) {{
                        sel.value = o.value;
                        sel.dispatchEvent(new Event('change', {{bubbles:true}}));
                        break;
                    }}
                }}
            }}
        """)
        return True
    except Exception:
        pass

    return False


def _click_generate(sb) -> bool:
    """Click en el botón de generar con varios textos posibles."""
    for text in ["Generate", "Get Link", "Get NFToken", "Create", "Obtener", "Generar"]:
        try:
            sb.click(f"button:contains('{text}')")
            return True
        except Exception:
            continue
    try:
        sb.click("button:not([role='combobox'])")
        return True
    except Exception:
        return False


def _extract_token(sb) -> tuple[str | None, str]:
    """Espera el nftoken en el DOM. Devuelve (token, motivo)."""
    deadline = time.time() + TOKEN_WAIT
    while time.time() < deadline:
        sb.sleep(1)
        try:
            href = sb.get_attribute("a[href*='nftoken=']", "href", timeout=2)
            if href:
                m = re.search(r"nftoken=([A-Za-z0-9_\-]+)", href)
                if m:
                    return m.group(1), "ok"
        except Exception:
            pass
        html = sb.get_page_source()
        m = re.search(r"nftoken=([A-Za-z0-9_\-]+)", html)
        if m:
            return m.group(1), "ok"
        lower = html.lower()
        if any(k in lower for k in ("quota", "limit", "3 links", "daily", "exceeded")):
            return None, "QUOTA_EXCEEDED"
    return None, "NO_TOKEN_FOUND"


def generate_links_sync(region: str, proxy: str | None) -> dict:
    """
    Flujo síncrono con SeleniumBase CDP Mode.
    Devuelve {'ok': bool, 'links': dict, 'error': str}
    """
    kwargs = {
        "incognito": True,
        "headless": True,
        "locale": random.choice(["en-US", "es-ES", "en-GB"]),
        "chromium_arg": "--no-sandbox,--disable-dev-shm-usage",
    }
    if proxy:
        kwargs["proxy"] = proxy

    log.info(f"Generando region={region} proxy={proxy or 'directo'}")

    try:
        sb = sb_cdp.Chrome(**kwargs)
    except Exception as e:
        return {"ok": False, "error": f"CHROME_LAUNCH: {e}", "links": {}}

    try:
        sb.goto(TARGET_URL)
        sb.sleep(2)

        # Esperar Turnstile
        for _ in range(TURNSTILE_WAIT):
            if sb.is_element_present("select") or sb.is_element_present("button"):
                break
            try:
                sb.solve_captcha()
            except Exception:
                pass
            sb.sleep(1)

        if not _select_country(sb, region):
            return {"ok": False, "error": "COUNTRY_SELECT_FAILED", "links": {}}

        sb.sleep(0.5)

        if not _click_generate(sb):
            return {"ok": False, "error": "GENERATE_BUTTON_FAILED", "links": {}}

        token, reason = _extract_token(sb)
        if not token:
            return {"ok": False, "error": reason, "links": {}}

        log.info(f"Token obtenido para {region}: {token[:12]}...")
        return {"ok": True, "error": "", "links": build_links(token)}

    except Exception as e:
        log.exception("Error en generate_links_sync")
        return {"ok": False, "error": f"EXCEPTION: {e}", "links": {}}
    finally:
        try:
            sb.quit()
        except Exception:
            pass


async def generate_with_retry(region: str, max_retries: int = MAX_RETRIES) -> dict:
    """Reintenta rotando proxy si falla o si se agota la cuota."""
    last_error = "UNKNOWN"
    for attempt in range(1, max_retries + 1):
        proxy = await pick_proxy()
        log.info(f"Intento {attempt}/{max_retries} region={region}")
        result = await asyncio.to_thread(generate_links_sync, region, proxy)
        if result["ok"]:
            return result

        last_error = result["error"]

        if last_error in ("QUOTA_EXCEEDED",) or last_error.startswith("EXCEPTION") or last_error.startswith("CHROME"):
            mark_proxy_fail(proxy)
            await asyncio.sleep(1)
            continue

        # Errores de selector: no tiene sentido rotar proxy
        if last_error in ("COUNTRY_SELECT_FAILED", "GENERATE_BUTTON_FAILED", "NO_TOKEN_FOUND"):
            break

    return {"ok": False, "error": last_error, "links": {}}


# ---------------------------------------------------------------------------
# DISCORD
# ---------------------------------------------------------------------------

intents = discord.Intents.default()
bot = discord.Client(intents=intents)
tree = app_commands.CommandTree(bot)

pw_lock = asyncio.Lock()  # un solo navegador a la vez


@tree.command(name="netflix", description="Genera links NFToken de Netflix para una región")
@app_commands.describe(region="Código de país: US, ES, MX, AR, etc.")
async def netflix(interaction: discord.Interaction, region: str):
    region = region.upper().strip()
    if region not in VALID_REGIONS:
        await interaction.response.send_message(
            f"Región inválida: `{region}`. Usa: {', '.join(sorted(VALID_REGIONS))}",
            ephemeral=True,
        )
        return

    await interaction.response.defer(thinking=True)

    async with pw_lock:
        result = await generate_with_retry(region)

    if not result["ok"]:
        msg = {
            "QUOTA_EXCEEDED": "Cuota agotada en todos los proxies. Intenta más tarde.",
            "NO_TOKEN_FOUND": "No se encontró el token. Revisa los selectores.",
            "COUNTRY_SELECT_FAILED": "No se pudo seleccionar el país en el dropdown.",
            "GENERATE_BUTTON_FAILED": "No se encontró el botón de generar.",
        }.get(result["error"], f"Error: `{result['error']}`")
        await interaction.followup.send(msg)
        return

    links = result["links"]
    embed = discord.Embed(
        title=f"Netflix NFToken — {region}",
        description="Links generados correctamente.",
        color=0xE50914,
    )
    embed.add_field(name="📺 TV", value=f"```{links['TV']}```", inline=False)
    embed.add_field(name="💻 PC", value=f"```{links['PC']}```", inline=False)
    embed.add_field(name="📱 Mobile", value=f"```{links['Mobile']}```", inline=False)
    embed.set_footer(text=f"Generado: {time.strftime('%Y-%m-%d %H:%M:%S')}")

    await interaction.followup.send(embed=embed)


@bot.event
async def on_ready():
    log.info(f"Bot listo como {bot.user}")
    try:
        await tree.sync()
        log.info("Slash commands sincronizados")
    except Exception as e:
        log.error(f"Error sincronizando comandos: {e}")


if __name__ == "__main__":
    log.info("Arrancando bot...")
    bot.run(TOKEN)
