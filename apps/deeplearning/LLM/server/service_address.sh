#!/usr/bin/env bash
# Shared by native and container launchers. Detect addresses on the host.
detect_local_ips() {
  {
    if [[ "$(uname -s)" == Darwin ]]; then
      ifconfig 2>/dev/null | awk '$1 == "inet" { print $2 }' || true
    elif command -v ip >/dev/null 2>&1; then
      ip -o -4 addr show scope global 2>/dev/null |
        awk '{ split($4, address, "/"); print address[1] }' || true
    else
      hostname -I 2>/dev/null || true
    fi
  } | awk '{ for (i = 1; i <= NF; i++)
      if ($i ~ /^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$/ &&
          $i !~ /^(127\.|169\.254\.|0\.)/ && !seen[$i]++) print $i }'
}

print_service_address() {
  local port="$1" bind_host="${2:-0.0.0.0}" local_ips="$3" api_kind="${4:-openai}" address
  printf '\n[INFO] ===== Service access =====\n'
  printf '[INFO] PORT: %s\n' "$port"
  printf '[INFO] Local URL: http://127.0.0.1:%s\n' "$port"
  if [[ -z "$local_ips" ]]; then
    printf '[INFO] Local IP: unavailable (no non-loopback IPv4 detected)\n'
  fi
  while IFS= read -r address; do
    [[ -n "$address" ]] || continue
    printf '[INFO] Local IP: %s\n' "$address"
    if [[ "$bind_host" == 0.0.0.0 ]]; then
      printf '[INFO] Access URL: http://%s:%s\n' "$address" "$port"
      if [[ "$api_kind" == openai ]]; then
        printf '[INFO] OpenAI API: http://%s:%s/v1\n' "$address" "$port"
      fi
    fi
  done <<< "$local_ips"
  if [[ "$bind_host" == 127.0.0.1 ]]; then
    printf '[INFO] Local access only. For LAN access, restart with BIND_HOST=0.0.0.0.\n'
  fi
  printf '[INFO] ==========================\n\n'
}
