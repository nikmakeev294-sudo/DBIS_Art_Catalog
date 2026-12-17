#!/usr/bin/env bash
# Ініціалізація кластера. Запуск з папки infra/:  docker compose up -d --build && ./mongo/init-cluster.sh
# Скрипт можна безпечно запускати повторно. Файл має бути з LF-закінченнями рядків (див. .gitattributes).
set -euo pipefail
DC="docker compose"

sh_eval() { $DC exec -T "$1" mongosh --port "$2" --quiet --eval "$3"; }   # sh_eval <контейнер> <порт> <js>
# wait_for <опис> <команда...>: чекає (до ~3 хв), поки команда поверне 0
wait_for() {
  local desc=$1; shift
  for _ in $(seq 1 90); do if "$@" >/dev/null 2>&1; then return 0; fi; sleep 2; done
  echo "ТАЙМАУТ очікування: $desc" >&2; exit 1
}
mongod_up()   { [[ "$(sh_eval "$1" "$2" "db.adminCommand('ping').ok")" == "1" ]]; }
rs_primary()  { [[ "$(sh_eval "$1" "$2" "rs.status().members.some(m => m.stateStr === 'PRIMARY')")" == "true" ]]; }
mongos_up()   { [[ "$($DC exec -T mongos-a mongosh --quiet --eval "db.adminCommand('ping').ok")" == "1" ]]; }

for c in srvA-sh1 srvB-sh1 srvC-sh1 srvB-sh2 srvC-sh2 srvD-sh2 srvA-sh3 srvC-sh3 srvD-sh3; do wait_for "$c" mongod_up $c 27018; done
for c in srvA-cfg srvB-cfg srvD-cfg; do wait_for "$c" mongod_up $c 27019; done

init_rs() {  # init_rs <ініціатор> <порт> <rsName> <preferred primary> <host1> <host2> <host3>
  local init=$1 port=$2 name=$3 pref=$4; shift 4
  local members="" i=0 cfgopt=""
  [[ $name == cfg ]] && cfgopt="configsvr:true,"
  for h in "$@"; do
    local prio=1; [[ "$h" == "$pref:$port" ]] && prio=2
    members+="{_id:$i,host:'$h',priority:$prio},"; i=$((i+1))
  done
  sh_eval "$init" "$port" "try{rs.status().ok}catch(e){rs.initiate({_id:'$name',${cfgopt}members:[$members]})}" >/dev/null
}
# Preferred primary різний для кожного шарда → запис розподілений по різних серверах
init_rs srvA-cfg 27019 cfg  srvA-cfg srvA-cfg:27019 srvB-cfg:27019 srvD-cfg:27019
init_rs srvA-sh1 27018 sh1  srvA-sh1 srvA-sh1:27018 srvB-sh1:27018 srvC-sh1:27018
init_rs srvB-sh2 27018 sh2  srvB-sh2 srvB-sh2:27018 srvC-sh2:27018 srvD-sh2:27018
init_rs srvD-sh3 27018 sh3  srvD-sh3 srvA-sh3:27018 srvC-sh3:27018 srvD-sh3:27018

# Замість сліпого sleep: чекаємо вибору primary в КОЖНОМУ replica set і готовності mongos
wait_for "primary cfg" rs_primary srvA-cfg 27019
wait_for "primary sh1" rs_primary srvA-sh1 27018
wait_for "primary sh2" rs_primary srvB-sh2 27018
wait_for "primary sh3" rs_primary srvD-sh3 27018
wait_for "mongos-a" mongos_up

$DC exec -T mongos-a mongosh --quiet --eval "
const have = db.getSiblingDB('config').shards.find().toArray().map(s => s._id);
if (!have.includes('sh1')) sh.addShard('sh1/srvA-sh1:27018,srvB-sh1:27018,srvC-sh1:27018');
if (!have.includes('sh2')) sh.addShard('sh2/srvB-sh2:27018,srvC-sh2:27018,srvD-sh2:27018');
if (!have.includes('sh3')) sh.addShard('sh3/srvA-sh3:27018,srvC-sh3:27018,srvD-sh3:27018');" >/dev/null
$DC exec -T mongos-a mongosh --quiet < mongo/indexes.js >/dev/null

status=$($DC exec -T mongos-a mongosh --quiet --eval "sh.status()")   # без пайпа в head: SIGPIPE + pipefail ламали скрипт
sed -n '1,40p' <<<"$status"
echo "Кластер готовий. Далі: python -m scripts.setup_es"
