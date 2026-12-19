# Site server (static + RFQ API)

Serves the static site and accepts quotation requests.

- Port: `8091` (bound to `127.0.0.1`)
- Unit: `systemctl --user status jb-site` (`~/.config/systemd/user/jb-site.service`)
- Code: `server/app.py` (FastAPI + uvicorn, no database server needed)
- Data: `~/data/jb-site/rfq.sqlite3` (+ mirror `rfq.csv`)
- Rate limit: 5 submissions / 10 min / IP, plus hidden honeypot field

## Endpoints

- `POST /api/contact` — form submission (JSON body, fields in `RFQ` model)
- `GET /api/health` — `{ok, db, rows}`
- `GET /api/rfq?limit=50` — last N submissions as JSON

## Notifications

Every submission is pushed to Telegram when `TELEGRAM_BOT_TOKEN` is readable
from `JB_ENV_FILE` (default `~/.hermes/profiles/david/.env`) and
`JB_TELEGRAM_CHAT` (default the owner's chat id). Notification is best-effort:
a Telegram failure never fails the HTTP request.

Override paths with env vars: `JB_PORT`, `JB_DATA_DIR`, `JB_ENV_FILE`,
`JB_TELEGRAM_CHAT`, `JB_TELEGRAM_BOT_TOKEN`.

## Run / restart

```bash
systemctl --user restart jb-site
journalctl --user -u jb-site -f
```

Manual run:

```bash
cd server && /usr/bin/python3 -m uvicorn app:app --host 127.0.0.1 --port 8091
```

Dependencies come from `pip install --user fastapi uvicorn` (system Python
3.12; pip is bootstrapped with `--break-system-packages`). No virtualenv is
used because `python3-venv` is not installed on this host.

## Editing content

Prices live in `products.html` (`#price-catalogue`, one `.catalogue-block` per
category). Contact details are repeated in the footer of every page plus
`contact.html` and the JSON-LD block in `index.html`. Change all occurrences,
then commit and push; the running service serves files straight from the repo
directory, so a browser refresh is enough.
