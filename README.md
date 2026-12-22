# NFToken Bot — Discord + Railway

## Local
1. `pip install -r requirements.txt`
2. `export DISCORD_TOKEN=tu_token`
3. `xvfb-run --auto-servernum python bot.py`

## Railway
1. Sube el repo a GitHub.
2. New Project → Deploy from GitHub repo.
3. Railway detecta el Dockerfile y construye solo.
4. Variables: agrega `DISCORD_TOKEN`.
5. Deploy.

## Uso
`/netflix region:US`

## Troubleshooting
- `xauth command not found`: falta `xauth` en el Dockerfile.
- `La aplicación no respondió`: el health server en `/` responde 200.
- Chrome no arranca: `chromium_arg` incluye `--no-sandbox`.
