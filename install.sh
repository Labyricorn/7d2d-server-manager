#!/usr/bin/env bash
# 7D2D Server Manager — Installer
# Run as root on Ubuntu 22.04+ or Debian 12+ (x86_64).
# Usage:
#   sudo ./install.sh              # Install manager only
#   sudo ./install.sh --install-game  # Also download 7D2D server (~14 GB)
set -euo pipefail

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; NC='\033[0m'
ok()   { echo -e "${GREEN}[OK]${NC} $*"; }
warn() { echo -e "${YELLOW}[WARN]${NC} $*"; }
die()  { echo -e "${RED}[ERROR]${NC} $*" >&2; exit 1; }

INSTALL_GAME=0
for arg in "$@"; do
  [[ "$arg" == "--install-game" ]] && INSTALL_GAME=1
done

# ---------------------------------------------------------------------------
# Pre-flight checks
# ---------------------------------------------------------------------------
[[ $EUID -ne 0 ]] && die "Run as root: sudo $0 $*"
[[ ! -f /etc/debian_version ]] && die "Requires a Debian/Ubuntu-based system."
[[ $(uname -m) != "x86_64" ]] && die "Requires x86_64 architecture."

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[[ ! -f "$SCRIPT_DIR/app.py" ]] && die "app.py not found. Run from the 7d2d-server-manager repo directory."

echo ""
echo "=== 7D2D Server Manager Installer ==="
echo "Install directory: $SCRIPT_DIR"
echo ""

# ---------------------------------------------------------------------------
# Symlink into /root/7d2d if cloned elsewhere
# ---------------------------------------------------------------------------
if [[ "$SCRIPT_DIR" != "/root/7d2d" ]]; then
  if [[ -e /root/7d2d && ! -L /root/7d2d ]]; then
    die "/root/7d2d already exists and is not a symlink. Move or remove it first."
  fi
  ln -sfn "$SCRIPT_DIR" /root/7d2d
  ok "Symlinked $SCRIPT_DIR -> /root/7d2d"
fi

# ---------------------------------------------------------------------------
# System dependencies
# ---------------------------------------------------------------------------
echo "Installing system dependencies..."
dpkg --add-architecture i386
apt-get update -qq
apt-get install -y python3 python3-flask steamcmd
ok "System dependencies installed."

# ---------------------------------------------------------------------------
# Runtime directories (not tracked in git)
# ---------------------------------------------------------------------------
mkdir -p /root/7d2d/backups /root/7d2d/mod_store
ok "Runtime directories ready."

# ---------------------------------------------------------------------------
# Systemd: 7d2d-manager (web UI)
# ---------------------------------------------------------------------------
MANAGER_SVC=/etc/systemd/system/7d2d-manager.service
if [[ ! -f "$MANAGER_SVC" ]]; then
  cat > "$MANAGER_SVC" <<'EOF'
[Unit]
Description=7 Days to Die Server Manager (Web UI)
After=network.target

[Service]
Type=simple
User=root
WorkingDirectory=/root/7d2d
ExecStart=/usr/bin/python3 /root/7d2d/app.py
Restart=always
RestartSec=5
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF
  ok "Created $MANAGER_SVC"
else
  warn "$MANAGER_SVC already exists — skipping."
fi

# ---------------------------------------------------------------------------
# Systemd: 7d2d (game server)
# ---------------------------------------------------------------------------
GAME_SVC=/etc/systemd/system/7d2d.service
if [[ ! -f "$GAME_SVC" ]]; then
  cat > "$GAME_SVC" <<'EOF'
[Unit]
Description=7 Days to Die Dedicated Server
After=network.target

[Service]
Type=simple
User=root
WorkingDirectory=/root/.local/share/Steam/steamapps/common/7 Days to Die Dedicated Server
ExecStart=/bin/bash /root/7d2d/start7d2d.sh
Restart=no
TimeoutStopSec=25
StandardOutput=append:/root/7d2d/server.log
StandardError=append:/root/7d2d/server.log

[Install]
WantedBy=multi-user.target
EOF
  ok "Created $GAME_SVC"
else
  warn "$GAME_SVC already exists — skipping."
fi

# ---------------------------------------------------------------------------
# Enable and start manager
# ---------------------------------------------------------------------------
systemctl daemon-reload
systemctl enable 7d2d-manager
systemctl restart 7d2d-manager
ok "7d2d-manager service enabled and started."

# ---------------------------------------------------------------------------
# Optional: install game server via SteamCMD
# ---------------------------------------------------------------------------
GAME_DIR="/root/.local/share/Steam/steamapps/common/7 Days to Die Dedicated Server"
if [[ $INSTALL_GAME -eq 1 ]]; then
  echo ""
  echo "Downloading 7D2D dedicated server (~14 GB). This will take a while..."
  /usr/games/steamcmd \
    +login anonymous \
    +force_install_dir "$GAME_DIR" \
    +app_update 294420 validate \
    +quit
  ok "7D2D server files installed to: $GAME_DIR"
elif [[ ! -f "$GAME_DIR/7DaysToDieServer.x86_64" ]]; then
  warn "Game server not installed. Run: sudo $0 --install-game"
fi

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
PRIMARY_IP=$(ip route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src") print $(i+1)}' | head -1)
PRIMARY_IP="${PRIMARY_IP:-<server-ip>}"

echo ""
echo "============================================"
ok "Installation complete."
echo ""
echo "  Manager URL : http://${PRIMARY_IP}:5000"
echo ""
echo "  Useful commands:"
echo "    systemctl status 7d2d-manager   # manager web UI status"
echo "    systemctl status 7d2d           # game server status"
echo "    journalctl -u 7d2d-manager -f   # manager logs"
echo ""
echo "  Required open ports:"
echo "    5000/tcp   Manager web UI"
echo "    26900/tcp  Game server"
echo "    26900/udp  Game server"
echo ""
if [[ $INSTALL_GAME -eq 0 && ! -f "$GAME_DIR/7DaysToDieServer.x86_64" ]]; then
  echo "  Next step — install the game server (~14 GB):"
  echo "    sudo $SCRIPT_DIR/install.sh --install-game"
  echo ""
fi
echo "============================================"
