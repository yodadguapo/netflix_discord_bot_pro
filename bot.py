import discord
from discord import app_commands
import asyncio
import os
import random
import re
import time
import httpx
from seleniumbase import sb_cdp

TOKEN = os.getenv("DISCORD_TOKEN", "TU_TOKEN_AQUI")
TARGET_URL = "https://nftools.top/tools/nftoken-link/"

# Fuentes de proxies gratis (se prueban en orden hasta que una responda)
PROXY_SOURCES = [
    "https://cdn.jsdelivr.net/gh/proxyscrape/free-proxy-list@main/proxies/all/data.txt",
    "https://raw.githubusercontent.com/proxmint/free-proxy-list/main/proxies/all.txt",
    "https://raw.githubusercontent.com/stormsia/proxy-list/main/working_proxies.txt",
]

VALID_REGIONS = {
    "US", "GB", "CA", "AU", "DE", "FR", "ES", "IT", "MX", "AR", "CO", "CL",
    "PE", "BR", "JP", "KR", "IN", "NL", "SE", "NO", "DK", "FI", "PL", "TR",
    "SA", "AE", "EG", "ZA", "NG", "KE", "PH", "ID", "TH", "VN", "MY", "SG",
}

intents = discord.Intents.default()
bot = discord.Client(intents=intents)
tree = app_commands.CommandTree(bot)

pw_lock = asyncio.Lock()
_proxy_cache: list[str] = []
_proxy_cache_time = 0.0


async def fetch_proxies() -> list[str]:
    """Descarga lista de proxies gratis desde la primera fuente que responda."""
    async with httpx.AsyncClient(timeout=20, follow_redirects=True) as c:
        for url in PROXY_SOURCES:
            try:
                r = await c.get(url)
                if r.status_code != 200:
                    continue
                lines = [l.strip() for l in r.text.splitlines()
                         if l.strip() and not l.startswith("#") and ":" in l]
                # Normaliza formato: algunos vienen como protocol://ip:port
                cleaned = []
                for l in lines:
                    if "://" in l:
                        l = l.split("://", 1)[1]
                    if l.count(":") == 1:
                        cleaned.append(l)
                if cleaned:
                    return cleaned
            except Exception:
                continue
    return []


async def pick_proxy() -> str | None:
    """Devuelve un proxy aleatorio, refrescando la lista cada 4 minutos."""
    global _proxy_cache, _proxy_cache_time
    now = time.time()
    if not _proxy_cache or (now - _proxy_cache_time) > 240:
        _proxy_cache = await fetch_proxies()
        _proxy_cache_time = now
    if not _proxy_cache:
        return None
    return random.choice(_proxy_cache)


def build_links(token: str) -> dict:
    return {
        "TV": f"https://netflix.com/tv2?nftoken={token}",
        "PC": f"https://netflix.com/?nftoken={token}",
        "Mobile": f"https://netflix.com/unsupported?nftoken={token}",
    }


def generate_links_sync(region: str, proxy: str | None) -> dict:
    kwargs = {
        "incognito": True,
        "headless": True,
        "locale": random.choice(["en-US", "es-ES", "en-GB"]),
    }
    if proxy:
        kwargs["proxy"] = proxy

    sb = sb_cdp.Chrome(**kwargs)
    try:
        sb.goto(TARGET_URL)
        sb.sleep(2)

        # Esperar a que Turnstile pase (CDP Mode lo hace solo)
        for _ in range(15):
            if sb.is_element_present("select") or sb.is_element_present("button"):
                break
            sb.solve_captcha()
            sb.sleep(1)

        # Seleccionar país
        try:
            sb.select_option_by_text("select", region)
        except Exception:
            try:
                sb.click("button[role='combobox'], [data-radix-collection-item]")
                sb.sleep(0.5)
                sb.click(f"text={region}")
            except Exception:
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
        sb.sleep(0.5)

        # Click en generar
        clicked = False
        for text in ["Generate", "Get Link", "Get NFToken", "Create", "Obtener", "Generar"]:
            try:
                sb.click(f"button:contains('{text}')")
                clicked = True
                break
            except Exception:
                continue
        if not clicked:
            sb.click("button:not([role='combobox'])")

        # Esperar token
        token = None
        deadline = time.time() + 30
        while time.time() < deadline:
            sb.sleep(1)
            try:
                href = sb.get_attribute("a[href*='nftoken=']", "href", timeout=2)
                if href:
                    m = re.search(r"nftoken=([A-Za-z0-9_\-]+)", href)
                    if m:
                        token = m.group(1)
                        break
            except Exception:
                pass
            html = sb.get_page_source()
            m = re.search(r"nftoken=([A-Za-z0-9_\-]+)", html)
            if m:
                token = m.group(1)
                break

        if not token:
            page_text = sb.get_page_source().lower()
            if any(k in page_text for k in ("quota", "limit", "3 links", "daily")):
                return {"ok": False, "error": "QUOTA_EXCEEDED", "links": {}}
            return {"ok": False, "error": "NO_TOKEN_FOUND", "links": {}}

        return {"ok": True, "error": "", "links": build_links(token)}

    except Exception as e:
        return {"ok": False, "error": f"EXCEPTION: {e}", "links": {}}
    finally:
        try:
            sb.quit()
        except Exception:
            pass


async def generate_with_retry(region: str, max_retries: int = 5) -> dict:
    last_error = "UNKNOWN"
    for attempt in range(max_retries):
        proxy = await pick_proxy()
        result = await asyncio.to_thread(generate_links_sync, region, proxy)
        if result["ok"]:
            return result
        last_error = result["error"]
        # Solo reintenta con otro proxy si fue cuota o excepción de red
        if last_error not in ("QUOTA_EXCEEDED",) and not last_error.startswith("EXCEPTION"):
            break
        await asyncio.sleep(1)
    return {"ok": False, "error": last_error, "links": {}}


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
    await tree.sync()
    print(f"Bot listo como {bot.user}")


if __name__ == "__main__":
    bot.run(TOKEN)
