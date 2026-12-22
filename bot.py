import discord
from discord import app_commands
import asyncio
import os
import random
import re
import time
from seleniumbase import sb_cdp

TOKEN = os.getenv("DISCORD_TOKEN", "TU_TOKEN_AQUI")
PROXIES_FILE = "proxies.txt"
TARGET_URL = "https://nftools.top/tools/nftoken-link/"

# Códigos de país que acepta el dropdown de nftools
VALID_REGIONS = {
    "US", "GB", "CA", "AU", "DE", "FR", "ES", "IT", "MX", "AR", "CO", "CL",
    "PE", "BR", "JP", "KR", "IN", "NL", "SE", "NO", "DK", "FI", "PL", "TR",
    "SA", "AE", "EG", "ZA", "NG", "KE", "PH", "ID", "TH", "VN", "MY", "SG",
}

intents = discord.Intents.default()
bot = discord.Client(intents=intents)
tree = app_commands.CommandTree(bot)

# Lock global: un solo navegador a la vez
pw_lock = asyncio.Lock()


def load_proxies():
    """Lee proxies.txt. Formato: user:pass@ip:port o ip:port"""
    if not os.path.exists(PROXIES_FILE):
        return []
    with open(PROXIES_FILE, "r", encoding="utf-8") as f:
        return [line.strip() for line in f if line.strip() and not line.startswith("#")]


def pick_proxy():
    proxies = load_proxies()
    return random.choice(proxies) if proxies else None


def build_links(token: str) -> dict:
    """Construye los 3 links NFToken a partir del token."""
    return {
        "TV": f"https://netflix.com/tv2?nftoken={token}",
        "PC": f"https://netflix.com/?nftoken={token}",
        "Mobile": f"https://netflix.com/unsupported?nftoken={token}",
    }


def generate_links_sync(region: str, proxy: str | None) -> dict:
    """
    Flujo síncrono con SeleniumBase CDP Mode.
    Devuelve {'ok': bool, 'links': dict, 'error': str}
    """
    kwargs = {
        "incognito": True,
        "headless": True,
        "locale": random.choice(["en-US", "es-ES", "en-GB"]),
    }
    if proxy:
        kwargs["proxy"] = proxy

    sb = sb_cdp.Chrome(**kwargs)
    try:
        # 1. Navegar a la herramienta
        sb.goto(TARGET_URL)
        sb.sleep(2)

        # 2. Esperar a que Cloudflare Turnstile pase (CDP Mode lo bypasea solo)
        #    solve_captcha() es fallback por si acaso
        for _ in range(15):
            if sb.is_element_present("select") or sb.is_element_present("button"):
                break
            sb.solve_captcha()
            sb.sleep(1)

        # 3. Seleccionar país
        #    Intenta con <select> nativo primero
        try:
            sb.select_option_by_text("select", region)
        except Exception:
            # Fallback: dropdown personalizado (Radix, Headless UI, etc.)
            try:
                sb.click("button[role='combobox'], [data-radix-collection-item]")
                sb.sleep(0.5)
                sb.click(f"text={region}")
            except Exception:
                # Último fallback: JS para setear el valor si es un select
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

        # 4. Click en generar
        #    Busca cualquier botón cuyo texto hable de generar/obtener link
        clicked = False
        for text in ["Generate", "Get Link", "Get NFToken", "Create", "Obtener", "Generar"]:
            try:
                sb.click(f"button:contains('{text}')")
                clicked = True
                break
            except Exception:
                continue
        if not clicked:
            # Último recurso: el primer botón visible que no sea el del país
            sb.click("button:not([role='combobox'])")
            clicked = True

        # 5. Esperar a que aparezca un enlace con nftoken
        token = None
        deadline = time.time() + 30
        while time.time() < deadline:
            sb.sleep(1)
            # Buscar en hrefs
            try:
                href = sb.get_attribute("a[href*='nftoken=']", "href", timeout=2)
                if href:
                    m = re.search(r"nftoken=([A-Za-z0-9_\-]+)", href)
                    if m:
                        token = m.group(1)
                        break
            except Exception:
                pass
            # Buscar en el HTML completo con regex
            html = sb.get_page_source()
            m = re.search(r"nftoken=([A-Za-z0-9_\-]+)", html)
            if m:
                token = m.group(1)
                break

        if not token:
            # Detectar si se agotó la cuota
            page_text = sb.get_page_source().lower()
            if "quota" in page_text or "limit" in page_text or "3 links" in page_text:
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


async def generate_with_retry(region: str, max_retries: int = 3) -> dict:
    """Reintenta rotando proxy si falla o si se agota la cuota."""
    last_error = "UNKNOWN"
    for attempt in range(max_retries):
        proxy = pick_proxy()
        result = await asyncio.to_thread(generate_links_sync, region, proxy)
        if result["ok"]:
            return result
        last_error = result["error"]
        # Si no es cuota, no reintentar con proxy distinto
        if last_error != "QUOTA_EXCEEDED":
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
            "NO_TOKEN_FOUND": "No se encontró el token en la página. Revisa los selectores.",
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
