"""Unattended remote control of a KDE Plasma (Wayland) desktop via krdp – set up through the agent.

Plasma < 6.8 can only share an existing session, so "unattended" means:
- krdp (KDE's RDP server) as systemd user service of the desktop user, listening on 127.0.0.1 only – reachable only
  through the agent channel, port 3389 stays closed to the network; login with the user's Linux password (PAM,
  krdp "SystemUserEnabled" – no password in KWallet needed, which would stay locked with autologin)
- screen and input through the desktop portal (krdp's --plasma mode drops all input in 6.6): the very first
  connection has to be confirmed once on the PC ("remember"); afterwards the portal restores it without asking
- optional SDDM autologin for that user, so a session exists after a reboot, plus kscreenlocker LockOnStart:
  the screen is locked right after the automatic login – on site only the lock screen is visible
Files we write are marked "itm" and removed again by remove_script().
"""
import json
import re

USER_RE = re.compile(r"^[a-z_][a-z0-9_.-]{0,31}$")
SDDM_FILE = "/etc/sddm.conf.d/99-itm-autologin.conf"
DROPIN = ".config/systemd/user/app-org.kde.krdpserver.service.d/itm.conf"

# shared shell helpers: desktop user of seat0, run a command in the user's systemd/D-Bus context
_COMMON = r'''
set -u
seat_user() { loginctl list-sessions --no-legend 2>/dev/null | while read -r sid uid user seat rest; do
  [ "$seat" = "seat0" ] && [ "$(loginctl show-session "$sid" -p Class --value 2>/dev/null)" = "user" ] && { echo "$user"; break; }; done; }
as_user() { u="$1"; shift; uid=$(id -u "$u"); sudo -u "$u" XDG_RUNTIME_DIR=/run/user/$uid DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$uid/bus "$@"; }
kwc() { if command -v kwriteconfig6 >/dev/null; then kwriteconfig6 "$@"; else kwriteconfig5 "$@"; fi; }
krc() { if command -v kreadconfig6 >/dev/null; then kreadconfig6 "$@"; else kreadconfig5 "$@"; fi; }
'''


def status_script() -> str:
    """JSON with everything the UI needs (works with and without installed krdp)."""
    return _COMMON + r'''
U=$(seat_user)
[ -z "$U" ] && U=$(awk -F= '/^\[Autologin\]/{a=1;next} /^\[/{a=0} a&&$1=="User"{print $2}' /etc/sddm.conf.d/99-itm-autologin.conf 2>/dev/null)
H=""; [ -n "$U" ] && H=$(getent passwd "$U" | cut -d: -f6)
plasma=$(plasmashell --version 2>/dev/null | awk '{print $2}'); [ -z "$plasma" ] && plasma=$(kwin_wayland --version 2>/dev/null | awk '{print $2}')
krdp=$(dpkg-query -W -f='${Version}' krdp 2>/dev/null || rpm -q --qf '%{VERSION}' krdp 2>/dev/null || true)
command -v krdpserver >/dev/null || krdp=""
stype=""; locked=""; sid=""
for s in $(loginctl list-sessions --no-legend 2>/dev/null | awk '{print $1}'); do
  [ "$(loginctl show-session "$s" -p Seat --value)" = "seat0" ] && [ "$(loginctl show-session "$s" -p Class --value)" = "user" ] && {
    sid=$s; stype=$(loginctl show-session "$s" -p Type --value); locked=$(loginctl show-session "$s" -p LockedHint --value); break; }
done
dm=$(basename "$(cat /etc/X11/default-display-manager 2>/dev/null || readlink -f /etc/systemd/system/display-manager.service 2>/dev/null)" .service)
active=""; enabled=""; sysuser=""; lockstart=""; dropin="no"
if [ -n "$U" ] && [ -n "$H" ]; then
  [ -n "$sid" ] && { active=$(as_user "$U" systemctl --user is-active app-org.kde.krdpserver.service 2>/dev/null); enabled=$(as_user "$U" systemctl --user is-enabled app-org.kde.krdpserver.service 2>/dev/null); }
  sysuser=$(sudo -u "$U" HOME="$H" sh -c 'kreadconfig6 --file krdpserverrc --group General --key SystemUserEnabled 2>/dev/null')
  lockstart=$(sudo -u "$U" HOME="$H" sh -c 'kreadconfig6 --file kscreenlockerrc --group Daemon --key LockOnStart 2>/dev/null')
  [ -f "$H/''' + DROPIN + r'''" ] && { dropin="yes"; grep -q -- "--plasma" "$H/''' + DROPIN + r'''" && dropin="old"; }
fi
files=""; for f in /usr/lib/sddm/sddm.conf.d/* /etc/sddm.conf.d/* /etc/sddm.conf; do [ -f "$f" ] && files="$files $f"; done
# the last User= wins (SDDM reads the files in this order, /etc/sddm.conf last)
autologin=$( [ -n "$files" ] && awk -F= 'FNR==1{a=0} /^\[Autologin\]/{a=1;next} /^\[/{a=0} a&&$1=="User"{u=$2} END{print u}' $files 2>/dev/null)
listen=$(ss -ltnH 'sport = :3389' 2>/dev/null | awk '{print $4}' | tr '\n' ' ')
printf '{"user":"%s","plasma":"%s","krdp":"%s","session_type":"%s","locked":"%s","display_manager":"%s","service_active":"%s","service_enabled":"%s","system_user":"%s","lock_on_start":"%s","dropin":"%s","autologin_user":"%s","listen":"%s"}\n' \
  "$U" "$plasma" "$krdp" "$stype" "$locked" "$dm" "$active" "$enabled" "$sysuser" "$lockstart" "$dropin" "$autologin" "$listen"
'''


def install_script(user: str, autologin: bool, lock_on_start: bool) -> str:
    if not USER_RE.match(user):
        raise ValueError("Ungültiger Benutzername")
    return _COMMON + f'''
U="{user}"
H=$(getent passwd "$U" | cut -d: -f6)
[ -z "$H" ] && {{ echo "Benutzer $U nicht gefunden" >&2; exit 2; }}
command -v plasmashell >/dev/null || command -v kwin_wayland >/dev/null || {{ echo "Kein KDE Plasma installiert" >&2; exit 2; }}
set -e
if ! command -v krdpserver >/dev/null; then
  echo "Installiere krdp ..."
  if command -v apt-get >/dev/null; then DEBIAN_FRONTEND=noninteractive apt-get install -y -q krdp >/dev/null
  elif command -v dnf >/dev/null; then dnf install -y -q krdp
  elif command -v zypper >/dev/null; then zypper -n -q in krdp
  elif command -v pacman >/dev/null; then pacman -S --noconfirm --needed krdp
  else echo "Paketverwaltung nicht erkannt – krdp bitte manuell installieren" >&2; exit 2; fi
fi
# TLS certificate for RDP (the server does not create one itself – normally the System Settings page does)
command -v openssl >/dev/null || {{ command -v apt-get >/dev/null && DEBIAN_FRONTEND=noninteractive apt-get install -y -q openssl >/dev/null; }}
C="$H/.local/share/krdpserver"
if [ ! -s "$C/krdp.crt" ] || [ ! -s "$C/krdp.key" ]; then
  sudo -u "$U" mkdir -p "$C"
  sudo -u "$U" openssl req -x509 -newkey rsa:3072 -sha256 -nodes -days 3650 -subj "/CN=$(hostname)" \\
    -keyout "$C/krdp.key" -out "$C/krdp.crt" 2>/dev/null
  chmod 600 "$C/krdp.key"
fi
# krdp: login with the Linux account (PAM), our certificate, start with the Plasma session
sudo -u "$U" HOME="$H" C="$C" sh -c 'mkdir -p "$HOME/.config" && \\
  kwriteconfig6 --file krdpserverrc --group General --key SystemUserEnabled true && \\
  kwriteconfig6 --file krdpserverrc --group General --key AutogenerateCertificates false && \\
  kwriteconfig6 --file krdpserverrc --group General --key Certificate "$C/krdp.crt" && \\
  kwriteconfig6 --file krdpserverrc --group General --key CertificateKey "$C/krdp.key" && \\
  kwriteconfig6 --file krdpserverrc --group General --key ListenPort 3389 && \\
  kwriteconfig6 --file krdpserverrc --group General --key Autostart true'
# only reachable through the agent: listen on 127.0.0.1 (systemd user drop-in, marked itm)
# portal mode (no --plasma): krdp 6.6's --plasma mode never authenticates its fake input at KWin, so mouse and keyboard
# are dropped. The portal asks once on the PC ("remember"), the permission is kept with a restore token afterwards.
D="$H/{DROPIN}"
sudo -u "$U" mkdir -p "$(dirname "$D")"
sudo -u "$U" tee "$D" >/dev/null <<'EOF'
# itm: written by the IT-Manager – RDP only on 127.0.0.1 (reachable through the agent), restart on failure
[Service]
ExecStart=
ExecStart=/usr/bin/krdpserver --address 127.0.0.1 --port 3389
Restart=always
RestartSec=5
EOF
W="$H/.config/systemd/user/plasma-workspace.target.wants"
sudo -u "$U" mkdir -p "$W"
sudo -u "$U" ln -sf /usr/lib/systemd/user/app-org.kde.krdpserver.service "$W/app-org.kde.krdpserver.service"
'''+('''
mkdir -p /etc/sddm.conf.d
SESSION=$(ls /usr/share/wayland-sessions/ 2>/dev/null | grep -m1 -E '^plasma(wayland)?\\.desktop$' | sed 's/\\.desktop$//')
cat > ''' + SDDM_FILE + ''' <<EOF
# itm: written by the IT-Manager – automatic login so the desktop is reachable remotely after a reboot
[Autologin]
User=$U
Session=${SESSION:-plasma}
Relogin=false
EOF
''' if autologin else f'''
rm -f {SDDM_FILE}
''')+(f'''
sudo -u "$U" HOME="$H" kwriteconfig6 --file kscreenlockerrc --group Daemon --key LockOnStart true
''' if lock_on_start else '')+r'''
set +e
# running session: start the server right away
if [ -n "$(seat_user)" ] && [ "$(seat_user)" = "$U" ]; then
  as_user "$U" systemctl --user daemon-reload
  as_user "$U" systemctl --user restart app-org.kde.krdpserver.service
  sleep 3
fi
echo "Eingerichtet"
'''


def remove_script() -> str:
    return _COMMON + f'''
rm -f {SDDM_FILE}
for H in $(getent passwd | awk -F: '$3>=1000 && $3<60000 {{print $6}}'); do
  D="$H/{DROPIN}"
  if [ -f "$D" ] && grep -q '^# itm' "$D"; then
    U=$(stat -c %U "$H")
    # also forget the portal permission (restore token), so a later krdp start has to be confirmed on the PC again
    rm -f "$D" "$H/.config/systemd/user/plasma-workspace.target.wants/app-org.kde.krdpserver.service" "$H/.local/state/krdp-serverstaterc"
    sudo -u "$U" HOME="$H" kwriteconfig6 --file krdpserverrc --group General --key Autostart false
    sudo -u "$U" HOME="$H" kwriteconfig6 --file kscreenlockerrc --group Daemon --key LockOnStart false
    as_user "$U" systemctl --user daemon-reload 2>/dev/null
    as_user "$U" systemctl --user stop app-org.kde.krdpserver.service 2>/dev/null
  fi
done
echo "Entfernt (Paket krdp bleibt installiert)"
'''


def parse(stdout: str) -> dict:
    for line in reversed((stdout or "").strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                break
    return {}


def problems(st: dict) -> list[str]:
    """What prevents unattended access (German, for the UI)."""
    p = []
    if not st.get("plasma"):
        p.append("kein KDE Plasma gefunden")
    if not st.get("krdp"):
        p.append("krdp nicht installiert")
    if st.get("session_type") and st["session_type"] != "wayland":
        p.append(f"Sitzung ist {st['session_type']} – krdp braucht Wayland")
    if st.get("krdp") and st.get("system_user") != "true":
        p.append("Anmeldung mit Linux-Passwort nicht aktiv")
    if st.get("dropin") == "old":
        p.append("ältere Einrichtung (Plasma-Modus: keine Maus/Tastatur) – bitte „Neu einrichten“")
    elif st.get("krdp") and st.get("dropin") != "yes":
        p.append("nicht auf 127.0.0.1 beschränkt")
    listen = (st.get("listen") or "").split()
    if any(not a.startswith("127.0.0.1") and not a.startswith("[::1]") for a in listen):
        p.append(f"RDP lauscht im Netzwerk ({', '.join(listen)})")
    if st.get("user") and st.get("session_type") and st.get("service_active") != "active":
        p.append("RDP-Dienst läuft nicht")
    return p
