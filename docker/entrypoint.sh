#!/usr/bin/env bash
#LICENSE
#
#Copyright (C) 2026 Printer Buddy <Sterling@dexabyte.ca>
#
#Originally created by: sterling motuz on 2026-12-05
#
#for https://github.com/printer-buddy/printer-buddy
#
#SPDX-License-Identifier: AGPL-3.0-only
#
#Additional term (AGPL-3.0 section 7b, keep author credit): keep this header
#
#Additional term (AGPL-3.0 section 7c, mark changed versions): if you make any changes, you must include a CHANGELOG with all changes and their dates
USER="${USER:-root}"
source /srv/scripts/common.sh
ENV_FILE=/data/printer-buddy.env   # set_env uses sed -i, which would replace the /srv symlink
ensure_env
for k in $(compgen -e | grep -E '^(PB_|PORT$)'); do set_env "$k" "${!k}"; done
for part in "${PARTS[@]}"; do set_env "$(cut -d'|' -f2 <<<"$part")" "$(part_value "$part")"; done
user_id >/dev/null || echo "No box ID yet, trying again at the next start." >&2
case "$(get_env PB_REMOTE)" in
  on) if [ "$(tunnel_state)" = "not set up" ]; then auto_tunnel || echo "Remote access isn't set up yet, trying again at the next start." >&2; fi ;;
  off) [ -z "$(get_env PB_TUNNEL_KEY)" ] || NOASK=1 remove_tunnel ;;
esac
kind="$(get_env PB_AI)"
if [ "$kind" != off ]; then
  mkdir -p /data/ai
  python app/ai/model_download.py --kind "$kind" --dir /data/ai || echo "No AI model yet, trying again at the next start." >&2
fi
# what systemd's EnvironmentFile does on a normal install; the container's own variables win
while IFS='=' read -r k v; do
  [ -v "$k" ] || export "$k=${v%$'\r'}"
done < <(grep -E '^[A-Za-z_][A-Za-z0-9_]*=' "$ENV_FILE")
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8080}"
