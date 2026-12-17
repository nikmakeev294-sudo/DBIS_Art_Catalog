#!/usr/bin/env bash
# Стан вузлів кожного replica set (PRIMARY/SECONDARY/недоступний). Опитує вцілілі вузли по черзі.
cd "$(dirname "$0")/.."; DC="docker compose -f infra/docker-compose.yml"
JS="rs.status().members.map(m => m.name + '=' + m.stateStr).join('  ')"
report() { local rs=$1 port=$2; shift 2
  for c in "$@"; do
    if out=$($DC exec -T "$c" mongosh --port "$port" --quiet --eval "$JS" 2>/dev/null) && [[ -n "$out" ]]; then echo "[$rs] $out"; return 0; fi
  done; echo "[$rs] NO_RESPONSE"; }
report cfg 27019 srvA-cfg srvB-cfg srvD-cfg
report sh1 27018 srvA-sh1 srvB-sh1 srvC-sh1
report sh2 27018 srvB-sh2 srvC-sh2 srvD-sh2
report sh3 27018 srvA-sh3 srvC-sh3 srvD-sh3
