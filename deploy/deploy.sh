#!/bin/sh
# usage: deploy/deploy.sh [SSH_KEY]   (run from the project root)
set -eu
KEY=${1:-"$HOME/Downloads/lauri_private_2022.pem"}
HOST=root@95.216.222.78
APP=/home/allkirjakoguja/app

tar -czf /tmp/allkirjakoguja.tgz --exclude=.venv --exclude=.git --exclude=.idea --exclude=data \
    --exclude=uncommited_extras --exclude=__pycache__ --exclude='*.mo' --exclude=.env \
    pyproject.toml uv.lock .python-version README.md .env.example manage.py src stubs deploy
scp -i "$KEY" -q /tmp/allkirjakoguja.tgz "$HOST:/tmp/"

ssh -i "$KEY" "$HOST" APP="$APP" sh -eu <<'REMOTE'
id allkirjakoguja >/dev/null 2>&1 || useradd --create-home --shell /usr/sbin/nologin allkirjakoguja
mkdir -p "$APP" /home/allkirjakoguja/data
tar -xzf /tmp/allkirjakoguja.tgz -C "$APP"
[ -f "$APP/.env" ] || sed -e "s/change-me-to-a-long-random-string/$(openssl rand -hex 32)/"     -e "s/allkirjakoguja.example.ee/allkirjakoguja.indoorsman.ee/"     -e "s|/srv/allkirjakoguja/data|/home/allkirjakoguja/data|" "$APP/.env.example" > "$APP/.env"
chown -R allkirjakoguja:allkirjakoguja /home/allkirjakoguja
chmod 600 "$APP/.env"
chmod 711 /home/allkirjakoguja /home/allkirjakoguja/data  # nginx serves data/static

cd "$APP"
sudo -u allkirjakoguja sh -eu -c '
    set -a; . ./.env; set +a
    uv sync --frozen --no-dev --quiet
    .venv/bin/python manage.py migrate --noinput
    .venv/bin/python manage.py collectstatic --noinput --verbosity 0
    .venv/bin/python manage.py compilemessages --ignore=.venv --verbosity 0
'
cp deploy/allkirjakoguja.service /etc/systemd/system/
cp deploy/nginx.conf /etc/nginx/sites-available/allkirjakoguja.indoorsman.ee.conf
ln -sf /etc/nginx/sites-available/allkirjakoguja.indoorsman.ee.conf /etc/nginx/sites-enabled/
systemctl daemon-reload
systemctl enable --now allkirjakoguja
systemctl restart allkirjakoguja
nginx -t && systemctl reload nginx
REMOTE
