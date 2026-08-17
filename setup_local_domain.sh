#!/bin/bash
# =============================================================================
# Local demo domain setup for cloudray.ai
# -----------------------------------------------------------------------------
#   1. Adds cloudray.ai → 127.0.0.1 to /etc/hosts (one-time, persistent)
#   2. Redirects loopback port 80 → 8800 via macOS pfctl (per-boot)
#
# After running, access the app at:    http://cloudray.ai
# (No need to type a port or the loopback IP.)
#
# Requires sudo. Tested on macOS Sonoma / Sequoia.
# =============================================================================
set -e

DOMAIN="cloudray.ai"
APP_PORT=8800
PF_ANCHOR="/tmp/cloudray.pf.conf"

if [ "$(uname)" != "Darwin" ]; then
  echo "✗ This script targets macOS. For Linux, edit /etc/hosts manually and"
  echo "  use iptables / nftables for the port redirect."
  exit 1
fi

echo "Setting up local demo domain: http://${DOMAIN}"
echo "---------------------------------------------------------"
echo ""

# ----- 1. /etc/hosts -----
if grep -qE "^[^#]*[[:space:]]${DOMAIN}([[:space:]]|$)" /etc/hosts; then
  echo "  ✓ /etc/hosts already maps ${DOMAIN}"
else
  echo "Adding ${DOMAIN} to /etc/hosts (sudo required)..."
  echo "127.0.0.1   ${DOMAIN}        # cloudray.ai local demo" \
    | sudo tee -a /etc/hosts > /dev/null
  echo "  ✓ /etc/hosts updated"
fi

# ----- 2. pfctl port redirect 80 → APP_PORT -----
echo ""
echo "Configuring loopback port redirect (80 → ${APP_PORT}, sudo required)..."

# Write a small anchor file and reload pf with it
cat > "${PF_ANCHOR}" <<EOF
rdr pass on lo0 inet proto tcp from any to any port 80 -> 127.0.0.1 port ${APP_PORT}
EOF

sudo pfctl -ef "${PF_ANCHOR}" 2>/dev/null || sudo pfctl -f "${PF_ANCHOR}"
echo "  ✓ Port redirect active (cloudray.ai:80 → 127.0.0.1:${APP_PORT})"

# ----- 3. Verify -----
echo ""
echo "Verifying..."
HOSTS_OK=$(grep -c "${DOMAIN}" /etc/hosts || echo 0)
PF_OK=$(sudo pfctl -s nat 2>/dev/null | grep -c "port ${APP_PORT}" || echo 0)

if [ "${HOSTS_OK}" -ge 1 ] && [ "${PF_OK}" -ge 1 ]; then
  echo "  ✓ DNS:   ${DOMAIN} → 127.0.0.1"
  echo "  ✓ Port:  80 → ${APP_PORT} (loopback only)"
  echo ""
  echo "================================================================"
  echo "  Setup complete.  Open: http://${DOMAIN}"
  echo "================================================================"
  echo ""
  echo "Make sure uvicorn is running on port ${APP_PORT}:"
  echo "  cd $(pwd) && ./run.sh"
  echo ""
  echo "Tear down anytime with:  ./teardown_local_domain.sh"
else
  echo "  ✗ Verification failed. Check sudo output above."
  exit 1
fi
