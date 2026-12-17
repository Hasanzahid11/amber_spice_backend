# Amber Spice — Docker deployment (Hostinger VPS)

Full stack in containers: PostgreSQL, Redis, Django (daphne/ASGI), Celery, and
the two nginx frontends, all behind one nginx entrypoint on port 80.

## Services

| Service   | Image / build       | Role                                   |
|-----------|---------------------|----------------------------------------|
| `db`      | postgres:16-alpine  | PostgreSQL, persistent volume          |
| `redis`   | redis:7-alpine      | Channels layer + Celery broker        |
| `backend` | `amber_spice_backend` | daphne ASGI server (HTTP + WS), runs `migrate` + `collectstatic` on start |
| `celery`  | `amber_spice_backend` | Celery worker (email/notifications)  |
| `web`     | built from `../resturent_web`   | customer SPA (nginx)                  |
| `admin`   | built from `../resturent_admin` | admin SPA (nginx)                     |
| `nginx`   | nginx:1.27-alpine   | the only published port (80), routes by Host |

Public routing (selected by the `Host` header):

- `api.amberspice.ie`     → `backend:8000` (API + `/ws/` websockets + `/staticfiles/` + `/media/`)
- `admin.amberspice.ie`   → `admin:80`
- `amberspice.ie` / anything else → `web:80`

## Prerequisites on the VPS

- Docker + Docker Compose v2 (Hostinger VPS: `docker compose` subcommand)
- DNS A records: `amberspice.ie`, `admin.amberspice.ie`, `api.amberspice.ie` → VPS IP
- Open ports 80/443 in the VPS firewall (Hostinger firewall UI)

## 1. Put the code on the VPS

```bash
git clone https://github.com/Atik-hridoy/anber_spice.git /opt/amber-spice
cd /opt/amber-spice/resturent_backend
```

## 2. Configure secrets

```bash
cp .env.docker.example .env.docker
# then edit .env.docker:
#   - DJANGO_SECRET_KEY: long random string  (openssl rand -hex 50)
#   - DB_PASSWORD: strong password
#   - ALLOWED_HOSTS / CORS_ALLOWED_ORIGINS as in the example
```

`.env.docker` is gitignored — never commit it.

## 3. Firebase service-account key (Google sign-in)

Download a service-account key from the Firebase console
(project **amber-spice-restaurant** → Project settings → Service accounts →
Generate new private key) and place it at:

```bash
/opt/amber-spice/resturent_backend/firebase-service-account.json
chmod 600 firebase-service-account.json
```

It is bind-mounted read-only into `backend`/`celery`; without it the app runs
but the Google-login sync endpoints return "Firebase Admin credentials are
unavailable".

## 4. Build and start

All `docker compose` commands for this project must use `--env-file .env.docker`
so that `${VAR}` substitution in the compose file and the services' `env_file`
come from the same source (a local dev `.env` would otherwise leak the wrong
DB password into the `db` service):

```bash
docker compose --env-file .env.docker up -d --build
docker compose --env-file .env.docker logs -f backend   # watch migrate + daphne boot
```

The first start runs `migrate` automatically. On an existing database, run
`docker compose --env-file .env.docker run --rm backend python manage.py migrate`.

> Note: if the `postgres_data` volume was ever initialized with a different
> `POSTGRES_PASSWORD`, delete it (`docker volume rm <project>_postgres_data`)
> before the first start with the real `.env.docker` — or restore a dump after.

## 5. TLS (Hostinger edge + certbot)

The containers listen on plain HTTP; terminate TLS on the host:

```bash
# install certbot if needed, then one certificate covering all three names:
sudo certbot certonly -a nginx \
  -d amberspice.ie -d admin.amberspice.ie -d api.amberspice.ie \
  --email you@example.com --agree-tos -n
```

Host nginx: point the three server blocks' `443 ssl` to proxy `http://127.0.0.1:80`
(same Host header), keep the websocket upgrade headers on the
`api.amberspice.ie` block, and add a certbot auto-renew hook that reloads
nginx. The broken `153.79.249.25` / `spiceadmin.innovationark.co` upstream in
`nginx_amberspice.conf` is replaced by this Docker entrypoint.

## 6. Verify

```bash
curl -s -H "Host: api.amberspice.ie" http://127.0.0.1/api/schema/ | head   # OpenAPI JSON
curl -s -H "Host: amberspice.ie" http://127.0.0.1/ | grep -o '<title>.*</title>'
curl -s -H "Host: admin.amberspice.ie" http://127.0.0.1/ | grep -o '<title>.*</title>'
```

Then over HTTPS: log in to admin, open Operations/Kitchen — the websocket
should connect to `wss://api.amberspice.ie/ws/...`.

## Maintenance

- Deploy update: `git pull && docker compose up -d --build`
- Backups: `docker compose exec db pg_dumpall -U postgres > dump.sql`
  (and copy `media_data` / `static_data` volumes if serving media)
- Logs: `docker compose logs -f <service>`
