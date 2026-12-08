#!/bin/bash
# Relance le Chromium de Deezer avec la ligne de ~/.config/labwc/autostart.
# Le navigateur est lancé par le gestionnaire systemd de l'utilisateur : il ne
# dépend pas de la session SSH depuis laquelle on lance ce script.
export XDG_RUNTIME_DIR=/run/user/$(id -u)
wayland=$(basename "$(ls $XDG_RUNTIME_DIR/wayland-[0-9] 2>/dev/null | head -1)")
line=$(grep -m1 '^chromium ' ~/.config/labwc/autostart | sed 's/ *&$//')
[ -n "$line" ] || { echo "ligne chromium introuvable dans l'autostart" >&2; exit 1; }
[ -n "$wayland" ] || { echo "aucune session graphique Wayland" >&2; exit 1; }
pkill -o -x chromium                      # processus principal du navigateur
for _ in $(seq 30); do pgrep -x chromium >/dev/null || break; sleep 0.5; done
systemd-run --user --quiet --collect --unit="chromium-deezer-$(date +%s)" \
  --setenv=WAYLAND_DISPLAY="$wayland" --setenv=XDG_RUNTIME_DIR="$XDG_RUNTIME_DIR" \
  --working-directory="$HOME" /bin/bash -c "exec $line"
echo "Chromium relancé (écran $wayland)"
