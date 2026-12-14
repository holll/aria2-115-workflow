#!/bin/bash
set -euo pipefail
[[ $(id -u) == 0 ]] || exit 1
echo 'First remove the workflow hook from aria2.conf (or your chained hook), restart aria2, and restore any disk-guard-paused downloads.'
[[ ${1:-} == --confirmed ]] || { echo 'Re-run with --confirmed after completing these steps.'; exit 1; }
systemctl disable --now aria2-115-workflow.service aria2-115-disk.timer
systemctl stop aria2-115-disk.service
rm -f /etc/systemd/system/aria2-115-{workflow.service,disk.service,disk.timer}
rm -f /usr/local/bin/115-workflow /opt/aria2-115-workflow/{workflow.py,hook.sh,source_cleanup.py}
rmdir /opt/aria2-115-workflow 2>/dev/null || true
systemctl daemon-reload
echo 'Queue, config, credentials and download files preserved.'
