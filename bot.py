import asyncio
import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import discord
from discord import app_commands
from discord.ext import commands
from seleniumbase import sb_cdp

TOKEN = os.getenv("DISCORD_TOKEN", "").strip()
TARGET_URL = os.getenv(
    "TARGET_URL",
    "https://nftools.top/tools/nftoken-link/",
).strip()
REQUEST_TIMEOUT = int(os.getenv("BROWSER_TIMEOUT", "35"))
MAX_TEXT = int(os.getenv("MAX_TEXT_CHARS", "2600"))
SELECTORS_FILE = Path(os.getenv("SELECTORS_FILE", "selectors.json"))
REGIONS = {
    "AR", "AU", "BR", "CA", "CH", "CL", "CO", "DE", "DK", "ES",
    "FI", "FR", "GB", "IE", "IN", "IT", "JP", "KR", "MX", "NL",
    "NO", "NZ", "PE", "PL", "PT", "SE", "TR", "US", "ZA",
}

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("region-inspector")

intents = discord.Intents.default()
bot = commands.Bot(command_prefix="!", intents=intents)
browser_lock = asyncio.Lock()

# Host patterns for common ad/analytics delivery. This is best-effort network
# request blocking, not a guarantee against every ad format.
AD_HOST_PATTERNS = [
    "*doubleclick.net/*",
    "*googlesyndication.com/*",
    "*googleadservices.com/*",
    "*adservice.google.com/*",
    "*adnxs.com/*",
    "*taboola.com/*",
    "*outbrain.com/*",
    "*scorecardresearch.com/*",
]

def validate_region(region: str) -> bool:
    return bool(re.fullmatch(r"[A-Z]{2}", region)) and region in REGIONS

def load_selectors() -> dict:
    try:
        data = json.loads(SELECTORS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception:
        log.exception("No se pudo leer selectors.json")
        return {}

def safe_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
        return parsed.scheme in {"https", "http"} and bool(parsed.netloc)
    except Exception:
        return False

def block_ads_best_effort(browser):
    # SeleniumBase CDP builds expose CDP commands differently across versions.
    # Try the supported command entry points without breaking the scrape.
    for sender in (
        lambda: browser.execute_cdp_cmd(
            "Network.setBlockedURLs", {"urls": AD_HOST_PATTERNS}
        ),
        lambda: browser.cdp.send(
            "Network.setBlockedURLs", {"urls": AD_HOST_PATTERNS}
        ),
    ):
        try:
            try:
                browser.execute_cdp_cmd("Network.enable", {})
            except Exception:
                try:
                    browser.cdp.send("Network.enable", {})
                except Exception:
                    pass
            sender()
            log.info("Bloqueo de anuncios CDP activado")
            return True
        except Exception:
            continue
    log.warning("Bloqueo CDP no disponible en esta versión; se continúa sin él")
    return False

def inspect_page(region: str) -> tuple[str, dict]:
    """Open the configured page and collect visible, non-sensitive page text.

    Optional selectors.json format:
    {
      "fields": {
        "Título": "h1",
        "Estado público": ".status"
      }
    }

    Do not configure selectors that expose passwords, cookies, tokens,
    session identifiers, payment details, or personal account data.
    """
    if not safe_url(TARGET_URL):
        raise RuntimeError("TARGET_URL debe ser una URL HTTP(S) válida.")

    browser = None
    try:
        browser = sb_cdp.Chrome(incognito=True, headless=True)
        block_ads_best_effort(browser)
        browser.get(TARGET_URL)
        browser.sleep(3)

        # A region parameter is not injected into unknown page forms. The page
        # is inspected as loaded; use only explicitly configured public selectors.
        page_text = ""
        try:
            page_text = browser.get_text("body")
        except Exception:
            try:
                page_text = browser.get_text("html")
            except Exception:
                page_text = ""

        lowered = (page_text or "").lower()
        challenge_markers = (
            "verify you are human",
            "checking your browser",
            "cloudflare",
            "cf-turnstile",
            "attention required",
        )
        if any(marker in lowered for marker in challenge_markers):
            raise RuntimeError(
                "La página mostró un control anti-bot/CAPTCHA. "
                "La consulta se detuvo; no se intenta resolver ni evadir."
            )

        selectors = load_selectors().get("fields", {})
        extracted = {}
        for label, selector in selectors.items():
            if not isinstance(label, str) or not isinstance(selector, str):
                continue
            if not label.strip() or not selector.strip():
                continue
            try:
                value = browser.get_text(selector).strip()
            except Exception:
                value = ""
            if value:
                extracted[label[:80]] = value[:500]

        # Return a limited visible-text preview when no field selectors match.
        cleaned = re.sub(r"\n{3,}", "\n\n", (page_text or "").strip())
        cleaned = cleaned[:MAX_TEXT]
        return cleaned, extracted
    finally:
        if browser is not None:
            try:
                browser.quit()
            except Exception:
                log.debug("Browser cleanup failed", exc_info=True)

async def run_inspection(region: str):
    async with browser_lock:
        return await asyncio.wait_for(
            asyncio.to_thread(inspect_page, region),
            timeout=REQUEST_TIMEOUT,
        )

@bot.event
async def on_ready():
    log.info("Conectado como %s", bot.user)
    try:
        synced = await bot.tree.sync()
        log.info("Comandos slash sincronizados: %d", len(synced))
    except Exception:
        log.exception("Error sincronizando comandos")

@bot.tree.command(
    name="netflix",
    description="Inspecciona información visible de la página para una región",
)
@app_commands.describe(region="Código de región de dos letras, por ejemplo MX")
async def netflix(interaction: discord.Interaction, region: str):
    region = region.strip().upper()
    await interaction.response.defer(thinking=True)

    if not validate_region(region):
        await interaction.followup.send(
            "Región no válida. Ejemplos admitidos: MX, US, ES, BR, GB.",
            ephemeral=True,
        )
        return

    try:
        page_text, fields = await run_inspection(region)
        embed = discord.Embed(
            title=f"Inspección de página · {region}",
            description=(
                "Información visible recopilada de la página configurada. "
                "No se recopilan cookies, tokens ni credenciales."
            ),
            color=discord.Color.red(),
            timestamp=datetime.now(timezone.utc),
        )

        if fields:
            for label, value in list(fields.items())[:10]:
                embed.add_field(name=label, value=value[:1024], inline=False)
        elif page_text:
            embed.add_field(
                name="Texto visible",
                value=page_text[:1024],
                inline=False,
            )
            if len(page_text) > 1024:
                embed.add_field(
                    name="Continuación",
                    value=page_text[1024:2048],
                    inline=False,
                )
        else:
            embed.add_field(
                name="Resultado",
                value="La página no devolvió texto visible. Configura selectores públicos en selectors.json.",
                inline=False,
            )

        embed.set_footer(text="Consulta automatizada · datos visibles")
        await interaction.followup.send(embed=embed)

    except asyncio.TimeoutError:
        await interaction.followup.send(
            "Tiempo de espera agotado al cargar la página.",
            ephemeral=True,
        )
    except Exception as exc:
        log.exception("Error en /netflix")
        message = str(exc)[:900] if isinstance(exc, RuntimeError) else (
            "No se pudo inspeccionar la página. Revisa los logs del servicio."
        )
        await interaction.followup.send(message, ephemeral=True)

def main():
    if not TOKEN:
        raise SystemExit("Falta DISCORD_TOKEN en las variables de entorno.")
    bot.run(TOKEN, log_handler=None)

if __name__ == "__main__":
    main()
