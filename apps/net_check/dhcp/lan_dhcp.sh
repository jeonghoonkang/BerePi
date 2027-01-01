
#!/usr/bin/env bash
set -u

# how to use
# bash -n lan_dhcp.sh; echo "rc=$?"
# crontab
# cd BerePi/apps/net_check/dhcp && { date '\''+%F %T [START]'\''; sudo bash ./lan_dhcp.sh; rc=$?; date "+%F %T [END rc=$rc]"; } 2>&1 | sudo tee -a /var/log/lan-cron_13.log'

FALLBACK_DEV="enp3s0"
FALLBACK_GW="10.0.0.64"

detect_dev() {
    local dev=""
    dev=$(ip -4 route show default 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="dev"){print $(i+1); exit}}')
    if [ -z "$dev" ]; then
        dev=$(nmcli -t -f DEVICE,TYPE,STATE device status 2>/dev/null \
            | awk -F: '$2=="ethernet" && $3=="connected"{print $1; exit}')
    fi
    printf '%s\n' "${dev:-$FALLBACK_DEV}"
}

detect_gw() {
    local dev="$1"
    local gw=""
    gw=$(ip -4 route show default dev "$dev" 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="via"){print $(i+1); exit}}')
    if [ -z "$gw" ]; then
        gw=$(ip -4 route show default 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="via"){print $(i+1); exit}}')
    fi
    if [ -z "$gw" ]; then
        gw=$(nmcli -t -f GENERAL.CON-UUID,IP4.GATEWAY device show "$dev" 2>/dev/null \
            | awk -F: '$1=="IP4.GATEWAY" && $2!=""{print $2; exit}')
    fi
    printf '%s\n' "${gw:-$FALLBACK_GW}"
}

DEV="${1:-$(detect_dev)}"
GW="${2:-$(detect_gw "$DEV")}"

has_ipv4() {
    ip -4 -o addr show dev "$DEV" 2>/dev/null | grep -q 'inet '
}

is_online() {
    has_ipv4 || return 1
    if [ -n "$GW" ]; then
        ping -c 1 -W 2 -I "$DEV" "$GW" >/dev/null 2>&1 && return 0
    fi
    ping -c 1 -W 2 1.1.1.1 >/dev/null 2>&1 && return 0
    return 1
}

if is_online; then
    echo "$(date '+%F %T') [OK] DEV=$DEV GW=$GW online, skip restart"
    exit 0
fi

echo "$(date '+%F %T') [WARN] DEV=$DEV GW=$GW offline, restarting connection"
CONN_NAME=$(nmcli -t -f NAME,DEVICE connection show --active 2>/dev/null \
    | awk -F: -v d="$DEV" '$2==d{print $1; exit}')
if [ -z "$CONN_NAME" ]; then
    CONN_NAME=$(nmcli -t -f NAME,DEVICE connection show 2>/dev/null \
        | awk -F: -v d="$DEV" '$2==d{print $1; exit}')
fi

[ -n "$CONN_NAME" ] && sudo nmcli connection down "$CONN_NAME" && sudo nmcli connection up "$CONN_NAME"
