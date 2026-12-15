#!/usr/bin/env bash
set -euo pipefail

# Run inside WSL 2 as root:
#   wsl -d Ubuntu -u root -- bash /mnt/c/.../wsl-scripts/install-memlock.sh <your-wsl-username>

TARGET_USER="${1:-${SUDO_USER:-}}"
if [ -z "$TARGET_USER" ] || [ "$TARGET_USER" = "root" ]; then
  echo "Usage: $0 <wsl-username>" >&2
  exit 1
fi
id "$TARGET_USER" >/dev/null 2>&1 || { echo "ERROR: User '$TARGET_USER' not found." >&2; exit 1; }

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

cat > /etc/security/limits.d/99-basalt-memlock.conf <<EOF
${TARGET_USER} soft memlock unlimited
${TARGET_USER} hard memlock unlimited
EOF

mkdir -p /etc/systemd/system.conf.d
cat > /etc/systemd/system.conf.d/99-memlock.conf <<EOF
[Manager]
DefaultLimitMEMLOCK=infinity
EOF

sed "s/__WSL_USER__/${TARGET_USER}/g" "$SCRIPT_DIR/basalt-launch.sh" | tr -d '\r' > /usr/local/bin/basalt-launch
chown root:root /usr/local/bin/basalt-launch
chmod 0755 /usr/local/bin/basalt-launch
bash -n /usr/local/bin/basalt-launch

cat > /etc/sudoers.d/basalt-launch <<EOF
${TARGET_USER} ALL=(root) NOPASSWD: /usr/local/bin/basalt-launch
EOF
chmod 0440 /etc/sudoers.d/basalt-launch
visudo -cf /etc/sudoers.d/basalt-launch

echo "Installed /usr/local/bin/basalt-launch for user '${TARGET_USER}'."
su -s /bin/bash "$TARGET_USER" -c "sudo -n /usr/local/bin/basalt-launch --check-limit"
