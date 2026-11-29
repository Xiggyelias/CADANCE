#!/usr/bin/env bash
# Cadence installer for a fresh Debian/Ubuntu VPS.
#
# Tested target: 1 vCPU / 1 GB RAM / 20 GB disk — the $4-6/month tier at any
# provider. Steady-state footprint after this runs is roughly:
#
#   cadence (python)   110-180 MB
#   nginx                ~12 MB
#   system               ~90 MB
#   ---------------------------------
#   headroom for a reel render: ~500 MB
#
# Run as root:  bash deploy/install.sh yourdomain.com
set -euo pipefail

DOMAIN="${1:-}"
APP_DIR="${APP_DIR:-/opt/cadence}"
APP_USER="${APP_USER:-cadence}"

say() { printf '\n\033[1;32m==>\033[0m %s\n' "$*"; }
warn() { printf '\n\033[1;33m!!\033[0m %s\n' "$*"; }

[[ $EUID -eq 0 ]] || { echo "Run as root."; exit 1; }

# ── swap ────────────────────────────────────────────────────────────────────
# The single most valuable thing on a 1 GB box. Without it, one unlucky reel
# render during a feed backfill gets the process OOM-killed.
if ! swapon --show | grep -q .; then
  say "Creating a 1 GB swapfile"
  fallocate -l 1G /swapfile || dd if=/dev/zero of=/swapfile bs=1M count=1024
  chmod 600 /swapfile
  mkswap /swapfile >/dev/null
  swapon /swapfile
  grep -q '/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
  # Prefer keeping pages resident; swap is insurance, not working memory.
  sysctl -w vm.swappiness=10 >/dev/null
  grep -q 'vm.swappiness' /etc/sysctl.conf || echo 'vm.swappiness=10' >> /etc/sysctl.conf
else
  say "Swap already present — leaving it alone"
fi

# ── packages ────────────────────────────────────────────────────────────────
say "Installing packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends \
  python3 python3-venv python3-pip ffmpeg nginx curl ca-certificates \
  fonts-dejavu-core unzip

# ── user & directories ──────────────────────────────────────────────────────
id -u "$APP_USER" &>/dev/null || useradd --system --home "$APP_DIR" --shell /usr/sbin/nologin "$APP_USER"
mkdir -p "$APP_DIR"

if [[ "$(realpath "$(dirname "$0")/..")" != "$APP_DIR" ]]; then
  say "Copying application to $APP_DIR"
  cp -r "$(dirname "$0")/.." "$APP_DIR.tmp"
  rm -rf "$APP_DIR"
  mv "$APP_DIR.tmp" "$APP_DIR"
fi

cd "$APP_DIR"
mkdir -p data/media cadence/assets/fonts

# ── fonts ───────────────────────────────────────────────────────────────────
# Inter makes the slides look designed rather than defaulted. DejaVu (installed
# above) is the fallback if this download fails.
if [[ ! -f cadence/assets/fonts/Inter-Bold.ttf ]]; then
  say "Fetching Inter"
  TMP=$(mktemp -d)
  if curl -fsSL -o "$TMP/inter.zip" \
      "https://github.com/rsms/inter/releases/download/v4.0/Inter-4.0.zip"; then
    unzip -qo "$TMP/inter.zip" -d "$TMP" || true
    find "$TMP" -name 'Inter-Bold.ttf'     -exec cp {} cadence/assets/fonts/ \; -quit || true
    find "$TMP" -name 'Inter-SemiBold.ttf' -exec cp {} cadence/assets/fonts/ \; -quit || true
    find "$TMP" -name 'Inter-Medium.ttf'   -exec cp {} cadence/assets/fonts/ \; -quit || true
    find "$TMP" -name 'Inter-Regular.ttf'  -exec cp {} cadence/assets/fonts/ \; -quit || true
  else
    warn "Could not fetch Inter — falling back to DejaVu."
  fi
  rm -rf "$TMP"
fi

# ── python ──────────────────────────────────────────────────────────────────
say "Creating the virtualenv"
python3 -m venv .venv
./.venv/bin/pip install --quiet --upgrade pip wheel
./.venv/bin/pip install --quiet -r requirements.txt

# ── config ──────────────────────────────────────────────────────────────────
if [[ ! -f .env ]]; then
  say "Writing .env"
  cp .env.example .env
  SECRET=$(openssl rand -hex 32)
  sed -i "s|^CADENCE_SECRET_KEY=.*|CADENCE_SECRET_KEY=$SECRET|" .env
  ADMIN=$(openssl rand -hex 10)
  sed -i "s|^CADENCE_ADMIN_PASSWORD=.*|CADENCE_ADMIN_PASSWORD=$ADMIN|" .env
  if [[ -n "$DOMAIN" ]]; then
    sed -i "s|^CADENCE_PUBLIC_URL=.*|CADENCE_PUBLIC_URL=https://$DOMAIN|" .env
  fi
  # A 1 GB box: leave room for nginx, the OS and one reel render.
  sed -i "s|^CADENCE_MAX_RSS_MB=.*|CADENCE_MAX_RSS_MB=380|" .env
  echo "$ADMIN" > .admin-password
  chmod 600 .admin-password .env
fi

chown -R "$APP_USER:$APP_USER" "$APP_DIR"

# ── systemd ─────────────────────────────────────────────────────────────────
say "Installing the service"
sed "s|__APP_DIR__|$APP_DIR|g; s|__APP_USER__|$APP_USER|g" \
  deploy/cadence.service > /etc/systemd/system/cadence.service
systemctl daemon-reload
systemctl enable --now cadence

# ── nginx ───────────────────────────────────────────────────────────────────
if [[ -n "$DOMAIN" ]]; then
  say "Configuring nginx for $DOMAIN"
  sed "s|__DOMAIN__|$DOMAIN|g; s|__APP_DIR__|$APP_DIR|g" \
    deploy/nginx.conf > /etc/nginx/sites-available/cadence
  ln -sf /etc/nginx/sites-available/cadence /etc/nginx/sites-enabled/cadence
  rm -f /etc/nginx/sites-enabled/default
  nginx -t && systemctl reload nginx

  say "Getting a TLS certificate"
  apt-get install -y -qq certbot python3-certbot-nginx
  certbot --nginx -d "$DOMAIN" --non-interactive --agree-tos \
    --register-unsafely-without-email --redirect || \
    warn "certbot failed — run it by hand once DNS has propagated."
fi

say "Done"
cat <<EOF

  Dashboard:  ${DOMAIN:+https://$DOMAIN}${DOMAIN:-http://$(hostname -I | awk '{print $1}'):8080}
  Password:   $(cat "$APP_DIR/.admin-password" 2>/dev/null || echo '(see .env)')

  Next:
    cd $APP_DIR
    sudo -u $APP_USER ./.venv/bin/python run.py seed-blog "https://yourblog.com/" yourhandle
    sudo -u $APP_USER ./.venv/bin/python run.py doctor

  Logs:       journalctl -u cadence -f
  Restart:    systemctl restart cadence

  Cadence starts in DRY RUN. Nothing reaches Instagram until you set
  CADENCE_DRY_RUN=false in $APP_DIR/.env and restart.

EOF
