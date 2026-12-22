
# NFToken Bot — Discord + Railway

## Local
1. `pip install -r requirements.txt`
2. `export DISCORD_TOKEN=tu_token`
3. `xvfb-run --auto-servernum python bot.py`

## Railway
1. Sube el repo a GitHub.
2. En Railway: New Project → Deploy from GitHub repo.
3. Railway detecta el `Dockerfile` y construye solo.
4. En Variables, agrega `DISCORD_TOKEN`.
5. Deploy.

## Uso en Discord
`/netflix region:US`
