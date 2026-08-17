#!/bin/bash
# Undoes setup_local_domain.sh: removes /etc/hosts entry + clears pfctl rules.
set -e

DOMAIN="cloudray.ai"

echo "Tearing down local domain: ${DOMAIN}"
echo ""

# Remove /etc/hosts entries that mention the domain
if grep -q "${DOMAIN}" /etc/hosts; then
  echo "Removing ${DOMAIN} from /etc/hosts (sudo required)..."
  sudo sed -i.bak "/${DOMAIN}/d" /etc/hosts
  sudo rm -f /etc/hosts.bak 2>/dev/null || true
  echo "  ✓ /etc/hosts cleaned"
else
  echo "  ✓ /etc/hosts already clean"
fi

# Flush pf rules
echo ""
echo "Disabling pfctl port redirect (sudo required)..."
sudo pfctl -F all 2>/dev/null || true
sudo pfctl -d 2>/dev/null || true
echo "  ✓ Port redirect removed"

echo ""
echo "Done. The app is still reachable on http://127.0.0.1:8800."
