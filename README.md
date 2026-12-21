# Region Inspector Discord Bot

Bot Discord Python 3.11+ con `/netflix region:XX`, `discord.py` 2.x y SeleniumBase CDP Mode.

## Qué hace

- Valida códigos de región.
- Abre `TARGET_URL` en Chrome CDP en modo incógnito.
- Intenta bloquear hosts publicitarios mediante CDP (best effort).
- Extrae texto visible y campos públicos configurados en `selectors.json`.
- Responde con un embed y timestamp UTC.
- Usa `asyncio.Lock`, `asyncio.to_thread` y timeout para no bloquear el event loop.
- Si la página muestra un desafío anti-bot/CAPTCHA, detiene la consulta.

No resuelve Turnstile, no evade cuotas ni rota proxies para eludir controles. No recopila cookies, tokens, credenciales, identificadores de sesión ni datos de pago. La región se valida y se muestra en el resultado; no se introduce automáticamente en formularios desconocidos.

## Instalación local

Requiere Python 3.11 y Google Chrome estable.

```bash
python -m venv .venv
```

Linux/macOS:
```bash
source .venv/bin/activate
```

Windows PowerShell:
```powershell
.venv\Scripts\Activate.ps1
```

```bash
pip install -r requirements.txt
```

Configura variables de entorno:

Linux/macOS:
```bash
export DISCORD_TOKEN="TOKEN_DEL_BOT"
export TARGET_URL="https://nftools.top/tools/nftoken-link/"
python bot.py
```

Windows PowerShell:
```powershell
$env:DISCORD_TOKEN="TOKEN_DEL_BOT"
$env:TARGET_URL="https://nftools.top/tools/nftoken-link/"
python bot.py
```

## Railway

1. Sube los archivos a un repositorio Git.
2. Crea un proyecto Railway y despliega desde GitHub.
3. Railway detecta el `Dockerfile` en la raíz.
4. En Variables configura `DISCORD_TOKEN`.
5. Opcionalmente configura `TARGET_URL`, `BROWSER_TIMEOUT`, `MAX_TEXT_CHARS` y `LOG_LEVEL`.
6. Revisa los logs para confirmar la sincronización de `/netflix`.

No pongas el token en el Dockerfile ni en Git.

## Configurar campos visibles

Edita `selectors.json` con selectores CSS de información pública que tengas autorización para consultar:

```json
{
  "fields": {
    "Título": "h1",
    "Descripción": "meta[name='description']"
  }
}
```

Los selectores se leen mediante `get_text`; usa elementos que tengan texto visible. No configures campos que contengan cookies, tokens, credenciales, datos personales o de pago.

## Bloqueo de anuncios

El bot intenta bloquear peticiones a dominios publicitarios comunes con `Network.setBlockedURLs`. Es un bloqueo de red básico y best-effort; algunos anuncios first-party o servidos desde el mismo dominio pueden seguir apareciendo. No instala extensiones externas.

## Variables

| Variable | Default | Uso |
|---|---|---|
| `DISCORD_TOKEN` | — | Token obligatorio |
| `TARGET_URL` | URL nftools | Página a inspeccionar |
| `BROWSER_TIMEOUT` | `35` | Timeout total del navegador |
| `MAX_TEXT_CHARS` | `2600` | Límite de texto visible |
| `SELECTORS_FILE` | `selectors.json` | Selectores CSS configurables |
| `LOG_LEVEL` | `INFO` | Nivel de logs |

## Proxies

`proxies.txt` se incluye como archivo de configuración vacío. No se usa rotación de proxies para evitar desafíos anti-bot o límites de uso.
