"""Керування кластером з будь-якої ОС (PowerShell, cmd, bash): ініціалізація, стан, відключення та відновлення.

Запускати з папки database/:
  python -m scripts.cluster init --mode full          # після: docker compose --profile full up -d --build
  python -m scripts.cluster status
  python -m scripts.cluster down server:B             # «вимкнути сервер B» (усі srvB-*)
  python -m scripts.cluster up server:B
  python -m scripts.cluster failover server:B --n 20000     # сценарій: запис+читання під час відмови і після
  python -m scripts.cluster failover primary:sh1            # вимкнути поточний PRIMARY шарди sh1 (одна репліка)
  python -m scripts.cluster failover shard:sh2              # вимкнути ВСІ вузли шарди sh2 (ціла шарда недоступна)
  python -m scripts.cluster verify --n 20000
Цілі: server:A..D (лише full) · shard:sh1..sh3 · primary:sh1..sh3 · replica:<вузол>, напр. replica:srvB-sh1
       · service:mongos-a | service:elasticsearch | service:redis.
Опція --dry-run друкує docker-команди замість виконання.
"""
import argparse
import csv
import random
import statistics
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]                  # database/
COMPOSE = ROOT / "infra" / "docker-compose.yml"
INDEXES_JS = ROOT / "infra" / "mongo" / "indexes.js"
RESULTS = ROOT / "results"
DRY_RUN = False

# Перший вузол у списку — бажаний PRIMARY (priority 2): primary різних шард на різних серверах → запис розподілений.
TOPOLOGY = {
    "full": {"mongos": ["mongos-a", "mongos-b"], "rs": {
        "cfg": {"port": 27019, "members": ["srvA-cfg", "srvB-cfg", "srvD-cfg"]},
        "sh1": {"port": 27018, "members": ["srvA-sh1", "srvB-sh1", "srvC-sh1"]},
        "sh2": {"port": 27018, "members": ["srvB-sh2", "srvC-sh2", "srvD-sh2"]},
        "sh3": {"port": 27018, "members": ["srvD-sh3", "srvA-sh3", "srvC-sh3"]}}},
    "lite": {"mongos": ["lite-mongos"], "rs": {
        "cfg": {"port": 27019, "members": ["lite-cfg"]},
        "sh1": {"port": 27018, "members": ["lite-sh1"]},
        "sh2": {"port": 27018, "members": ["lite-sh2"]},
        "sh3": {"port": 27018, "members": ["lite-sh3"]}}},
}
BAD_STATES = ("NOT_REACHABLE", "UNKNOWN", "DOWN", "STARTUP", "RECOVERING", "ROLLBACK", "REMOVED", "NO_RESPONSE")


# ------------------------------------------------------------------ docker
def dc(mode, *args, input_text=None, check=True, quiet=False) -> subprocess.CompletedProcess:
    cmd = ["docker", "compose", "-f", str(COMPOSE), "-p", f"art-catalog-{mode}"]
    env_file = ROOT.parent / ".env"
    if env_file.is_file():
        cmd += ["--env-file", str(env_file)]
    cmd += ["--profile", mode, *args]
    if DRY_RUN:
        print("$", " ".join(cmd))
        return subprocess.CompletedProcess(cmd, 0, "", "")
    r = subprocess.run(cmd, input=input_text, capture_output=True, text=True, encoding="utf-8")
    if check and r.returncode != 0 and not quiet:
        raise RuntimeError(f"{' '.join(cmd[4:])} → код {r.returncode}: {r.stderr.strip()[:500]}")
    return r


def mongosh(mode, service, port, js, check=False) -> str | None:
    """JS у mongosh всередині контейнера; None — якщо вузол не відповів."""
    r = dc(mode, "exec", "-T", service, "mongosh", "--port", str(port), "--quiet", "--eval", js, check=False)
    if r.returncode != 0:
        if check:
            raise RuntimeError(f"mongosh {service}: {r.stderr.strip()[:300]}")
        return None
    return r.stdout.strip()


def wait_for(desc, fn, timeout=180, every=2.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if DRY_RUN or fn():
            return
        time.sleep(every)
    raise TimeoutError(f"таймаут очікування: {desc}")


def detect_mode() -> str:
    if DRY_RUN:
        return "full"
    for mode in ("full", "lite"):
        r = dc(mode, "ps", "--services", "--status", "running", check=False)
        if TOPOLOGY[mode]["mongos"][0] in r.stdout.split():
            return mode
    raise SystemExit("кластер не запущено: docker compose -p art-catalog-<mode> --profile <mode> up -d --build (з папки database/infra)")


# ------------------------------------------------------------------ цілі відмов
def services_of(mode, target: str) -> list[str]:
    kind, _, name = target.partition(":")
    rs = TOPOLOGY[mode]["rs"]
    if kind == "server":
        if mode != "full":
            raise SystemExit("server:X є лише в профілі full")
        out = [m for r in rs.values() for m in r["members"] if m.startswith(f"srv{name.upper()}-")]
    elif kind == "shard":
        out = list(rs[name]["members"]) if name in rs else []
    elif kind == "replica":
        out = [name] if any(name in r["members"] for r in rs.values()) else []
    elif kind == "service":                               # напр. service:mongos-a, service:elasticsearch, service:redis
        out = [name] if name in TOPOLOGY[mode]["mongos"] + ["elasticsearch", "redis"] else []
    elif kind == "primary":
        p = current_primary(mode, name)
        out = [p] if p else []
    else:
        out = []
    if not out:
        raise SystemExit(f"невідома або порожня ціль: {target}")
    return sorted(out)


def current_primary(mode, rs_name) -> str | None:
    r = TOPOLOGY[mode]["rs"][rs_name]
    for m in r["members"]:
        out = mongosh(mode, m, r["port"], "rs.status().members.filter(x => x.stateStr === 'PRIMARY').map(x => x.name).join()")
        if out:
            return out.split(":")[0]
    return None


# ------------------------------------------------------------------ стан
RS_JS = ("const s = rs.status(); const p = s.members.find(m => m.stateStr === 'PRIMARY');"
         "s.members.map(m => m.name.split(':')[0] + '=' + m.stateStr + (p && m.optimeDate && m.stateStr !== 'PRIMARY'"
         " ? '(lag ' + Math.round((p.optimeDate - m.optimeDate) / 1000) + 's)' : '')).join('  ')")


def rs_report(mode) -> dict[str, str]:
    """Стан кожного replica set, опитуючи вцілілі вузли по черзі (як бачить сам replica set)."""
    out = {}
    for name, r in TOPOLOGY[mode]["rs"].items():
        out[name] = "NO_RESPONSE (жоден вузол не відповів)"
        for m in r["members"]:
            res = mongosh(mode, m, r["port"], RS_JS)
            if res:
                out[name] = res
                break
    return out


def print_status(mode):
    print(f"== replica sets (профіль {mode})")
    for name, line in rs_report(mode).items():
        print(f"  [{name}] {line}")
    try:
        from artdb import mongo_store as ms
        from artdb.config import Settings
        s = Settings()
        db = ms.connect(s.mongo_uri, 5)[s.mongo_db]
        for coll in ("artworks", "failover_probe"):
            d = ms.shard_distribution(db, coll)
            per = {x["shard"]: x["count"] for x in d["shards"]}
            print(f"== {d['namespace']}: sharded={d['sharded']} key={d['shard_key']} документів={d['total']} "
                  f"по шардах={per} чанків={d['chunks']}" + (f"  ПОМИЛКА: {d['error']}" if d["error"] else ""))
    except Exception as e:              # статус не має падати, якщо mongos недоступний із хоста
        print("== розподіл по шардах недоступний:", e)


def all_healthy(mode) -> bool:
    rep = rs_report(mode)
    return all(not any(b in line for b in BAD_STATES) and "PRIMARY" in line for line in rep.values())


# ------------------------------------------------------------------ init
def init(mode):
    top = TOPOLOGY[mode]
    for name, r in top["rs"].items():
        for m in r["members"]:
            wait_for(f"mongod {m}", lambda m=m, p=r["port"]: mongosh(mode, m, p, "db.adminCommand('ping').ok") == "1")
    print("усі mongod відповідають")
    for name, r in top["rs"].items():
        members = ",".join(f"{{_id:{i},host:'{m}:{r['port']}',priority:{2 if i == 0 else 1}}}"
                           for i, m in enumerate(r["members"]))
        cfgsvr = "configsvr:true," if name == "cfg" else ""
        js = f"try{{rs.status().ok}}catch(e){{rs.initiate({{_id:'{name}',{cfgsvr}members:[{members}]}}).ok}}"
        mongosh(mode, r["members"][0], r["port"], js, check=True)
    for name, r in top["rs"].items():
        wait_for(f"primary {name}", lambda r=r: mongosh(mode, r["members"][0], r["port"],
                 "rs.status().members.some(m => m.stateStr === 'PRIMARY')") == "true")
        print(f"replica set {name}: primary обрано")
    for m in top["mongos"]:
        wait_for(m, lambda m=m: mongosh(mode, m, 27017, "db.adminCommand('ping').ok") == "1")
    adds = "".join(
        f"if(!have.includes('{n}')) sh.addShard('{n}/' + {[f'{m}:{r['port']}' for m in r['members']]}.join(','));"
        for n, r in top["rs"].items() if n != "cfg")
    mongosh(mode, top["mongos"][0], 27017,
            f"const have = db.getSiblingDB('config').shards.find().toArray().map(s => s._id); {adds} 'ok'", check=True)
    print("шарди додано:", mongosh(mode, top["mongos"][0], 27017,
                                   "db.getSiblingDB('config').shards.find().toArray().map(s => s._id).join(', ')"))
    r = dc(mode, "exec", "-T", top["mongos"][0], "mongosh", "--quiet", input_text=INDEXES_JS.read_text(encoding="utf-8"))
    print(r.stdout.strip())
    if DRY_RUN:
        return
    verified = mongosh(mode, top["mongos"][0], 27017,
                       "db.getSiblingDB('config').collections.findOne({_id:'art_catalog.artworks'})?.key?._id === 'hashed'",
                       check=True)
    if verified != "true":
        raise RuntimeError("Колекція art_catalog.artworks не шардована за hashed(_id)")
    from elasticsearch import Elasticsearch
    from artdb import ArtCatalog, Settings
    s = Settings()
    wait_for("Elasticsearch", lambda: _es_up(Elasticsearch(s.es_url, request_timeout=3)), timeout=240)
    setup = ArtCatalog.from_settings(s).setup()
    print("індекси MongoDB та Elasticsearch:", setup)
    if any(str(v).startswith("error") for v in setup.values()):
        raise RuntimeError("Не вдалося створити індекси; кластер ще не готовий")
    print_status(mode)
    print("Кластер готовий. Тестові дані:  python -m scripts.demo load --n 10000")


def _es_up(es) -> bool:
    try:
        return es.cluster.health()["status"] in ("green", "yellow")
    except Exception:
        return False


# ------------------------------------------------------------------ сценарій відмови
class Timeline:
    """Посекундна статистика запису/читання/пошуку (друкується й зберігається в results/*.csv для звіту)."""
    def __init__(self):
        self.lock, self.rows, self.t0, self.event = threading.Lock(), {}, time.time(), ""

    def add(self, kind, ok, ms=None):
        sec = int(time.time() - self.t0)
        with self.lock:
            r = self.rows.setdefault(sec, {"w_ok": 0, "w_err": 0, "r_ok": 0, "r_err": 0, "s_ok": 0, "s_err": 0,
                                           "r_lat": [], "event": ""})
            r[f"{kind}_{'ok' if ok else 'err'}"] += 1
            if kind == "r" and ms is not None:
                r["r_lat"].append(ms)

    def add_n(self, kind, n_ok, n_err):
        sec = int(time.time() - self.t0)
        with self.lock:
            r = self.rows.setdefault(sec, {"w_ok": 0, "w_err": 0, "r_ok": 0, "r_err": 0, "s_ok": 0, "s_err": 0,
                                           "r_lat": [], "event": ""})
            r[f"{kind}_ok"] += n_ok
            r[f"{kind}_err"] += n_err

    def mark(self, text):
        sec = int(time.time() - self.t0)
        with self.lock:
            self.rows.setdefault(sec, {"w_ok": 0, "w_err": 0, "r_ok": 0, "r_err": 0, "s_ok": 0, "s_err": 0,
                                       "r_lat": [], "event": ""})["event"] += text + " "
        print(f"--- t={sec}s: {text}", flush=True)

    def line(self, sec):
        r = self.rows.get(sec)
        if not r:
            return None
        lat = sorted(r["r_lat"])
        p95 = lat[int(len(lat) * 0.95) - 1] if len(lat) >= 2 else (lat[0] if lat else None)
        return (f"t={sec:>4}s  запис ok={r['w_ok']:>5} err={r['w_err']:>4} | читання ok={r['r_ok']:>4} "
                f"err={r['r_err']:>3} p95={p95 if p95 is not None else '-'}мс | пошук ok={r['s_ok']:>3} err={r['s_err']:>3}")

    def save(self, name) -> Path:
        RESULTS.mkdir(exist_ok=True)
        path = RESULTS / f"{name}_{datetime.now():%Y%m%d_%H%M%S}.csv"
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["sec", "write_ok", "write_err", "read_ok", "read_err", "read_p50_ms", "read_p95_ms",
                        "search_ok", "search_err", "event"])
            for sec in sorted(self.rows):
                r, lat = self.rows[sec], sorted(self.rows[sec]["r_lat"])
                w.writerow([sec, r["w_ok"], r["w_err"], r["r_ok"], r["r_err"],
                            round(statistics.median(lat), 1) if lat else "",
                            round(lat[int(len(lat) * 0.95) - 1], 1) if len(lat) >= 2 else "",
                            r["s_ok"], r["s_err"], r["event"].strip()])
        return path


def writer(db, n, batch, tl: Timeline, state, give_up_s=300):
    """Записує seq=1..n пачками (upsert — повтор безпечний). Невдалі id ставить у чергу повтору й продовжує
    з іншими: при недоступності цілої шарди решта шард продовжує приймати запис."""
    import pymongo
    from pymongo import ReplaceOne
    from pymongo.errors import BulkWriteError, PyMongoError
    coll, nxt, retry, last_ok = db.failover_probe, 1, [], time.time()
    while nxt <= n or retry:
        is_new = not (retry and (nxt > n or random.random() < 0.3))
        if is_new:
            ids = list(range(nxt, min(nxt + batch, n + 1)))
            nxt += len(ids)
        else:
            ids, retry = retry[:batch], retry[batch:]
        ops = [ReplaceOne({"_id": i}, {"_id": i, "payload": "x" * 100, "at": time.time()}, upsert=True) for i in ids]
        try:
            with pymongo.timeout(10):
                coll.bulk_write(ops, ordered=False)
            failed = []
        except BulkWriteError as e:
            failed = [ids[x["index"]] for x in e.details.get("writeErrors", [])]
        except PyMongoError:
            failed = ids
        tl.add_n("w", len(ids) - len(failed), len(failed))
        if is_new:
            state["first_try_failed"] += len(failed)
            state["max_new"] = ids[-1]
        if failed:
            retry.extend(failed)
            time.sleep(0.2)
        else:
            last_ok = time.time()
        if nxt > n and retry and time.time() - last_ok > give_up_s:
            print(f"здаюся: {len(retry)} документів не записано за {give_up_s}s", flush=True)
            break
    state["done"] = True


def reader(db, catalog, tl: Timeline, state):
    """Читання за id (secondaryPreferred, таймаут 2 с) і пошук в Elasticsearch без кешу — поки триває запис."""
    import pymongo
    from pymongo import ReadPreference
    from pymongo.errors import PyMongoError
    coll = db.failover_probe.with_options(read_preference=ReadPreference.SECONDARY_PREFERRED)
    words, k = ["пейзаж", "портрет", "колорит", "мазок", "композиція"], 0
    while not state["done"]:
        hi = max(state["max_new"] - 100, 1)
        t = time.perf_counter()
        try:
            with pymongo.timeout(2):
                coll.find_one({"_id": random.randint(1, hi)})
            tl.add("r", True, (time.perf_counter() - t) * 1000)
        except PyMongoError:
            tl.add("r", False)
        k += 1
        if catalog is not None and k % 10 == 0:
            try:
                catalog.search(random.choice(words), page=random.randint(1, 3))
                tl.add("s", True)
            except Exception:
                tl.add("s", False)
        time.sleep(0.02)


def failover(mode, target, n, batch, down_after, down_for):
    from artdb import ArtCatalog, Settings
    from artdb import mongo_store as ms
    s = Settings()
    db = ms.connect(s.mongo_uri, s.mongo_write_timeout_s)[s.mongo_db]
    catalog = ArtCatalog.from_settings(s)
    catalog.cache = None                                  # пошук без кешу: кожен запит реально йде в ES
    svcs = services_of(mode, target)
    print(f"== 0) стан до відмови; ціль {target} → сервіси {svcs}")
    for name, line in rs_report(mode).items():
        print(f"  [{name}] {line}")
    db.failover_probe.delete_many({})                     # НЕ drop(): інакше зникне шардування колекції
    tl, state = Timeline(), {"done": False, "max_new": 0, "first_try_failed": 0}
    threads = [threading.Thread(target=writer, args=(db, n, batch, tl, state), daemon=True),
               threading.Thread(target=reader, args=(db, catalog, tl, state), daemon=True)]
    for t in threads:
        t.start()
    printed = -1

    def tick(until):
        nonlocal printed
        while time.time() < until and not state["done"]:
            time.sleep(0.25)
            cur = int(time.time() - tl.t0) - 1
            for sec in range(printed + 1, cur + 1):
                ln = tl.line(sec)
                if ln:
                    print(ln, flush=True)
                printed = sec

    tick(time.time() + down_after)
    tl.mark(f"ВИМКНЕНО {target}: {' '.join(svcs)}")
    dc(mode, "stop", *svcs)
    tick(time.time() + down_for / 2)
    print("== стан реплік під час відмови:")
    for name, line in rs_report(mode).items():
        print(f"  [{name}] {line}")
    tick(time.time() + down_for / 2)
    tl.mark(f"УВІМКНЕНО {target}")
    dc(mode, "start", *svcs)
    while not state["done"]:
        tick(time.time() + 1)
    tick(time.time() + 1.5)
    tl.mark("запис завершено")
    print("== чекаємо, поки вузли повернуться (SECONDARY) і наздоженуть дані через oplog")
    try:
        wait_for("відновлення replica set", lambda: all_healthy(mode), timeout=180, every=3)
    except TimeoutError as e:
        print("УВАГА:", e)
    for name, line in rs_report(mode).items():
        print(f"  [{name}] {line}")
    path = tl.save(f"failover_{target.replace(':', '-')}")
    print(f"== посекундна статистика: {path}")
    print(f"== перший запис невдалий (потім повторено): {state['first_try_failed']}")
    verify(db, n)


def verify(db, n) -> int:
    from artdb import mongo_store as ms
    from pymongo import ReadPreference
    coll = db.failover_probe.with_options(read_preference=ReadPreference.PRIMARY)
    have = {d["_id"] for d in coll.find({}, {"_id": 1})}
    missing = [i for i in range(1, n + 1) if i not in have]
    d = ms.shard_distribution(db, "failover_probe")
    per = {x["shard"]: x["count"] for x in d["shards"]}
    print(f"== перевірка: записано {len(have)}/{n}; втрачено {len(missing)} {missing[:10]}")
    print(f"== документів по шардах: {per}" + (f"  ПОМИЛКА: {d['error']}" if d["error"] else ""))
    if d["sharded"] and len([c for c in per.values() if c]) < 3:
        print("УВАГА: запис пішов не на всі 3 шарди — демонстрація некоректна")
        return 2
    return 1 if missing else 0


def main(argv=None):
    global DRY_RUN
    ap = argparse.ArgumentParser(prog="python -m scripts.cluster", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="лише надрукувати docker-команди")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init"); p.add_argument("--mode", choices=["full", "lite"], default=None)
    sub.add_parser("status")
    for c in ("down", "up"):
        sub.add_parser(c).add_argument("target")
    p = sub.add_parser("failover")
    p.add_argument("target"); p.add_argument("--n", type=int, default=20000); p.add_argument("--batch", type=int, default=100)
    p.add_argument("--down-after", type=float, default=5); p.add_argument("--down-for", type=float, default=20)
    p = sub.add_parser("verify"); p.add_argument("--n", type=int, default=20000)
    a = ap.parse_args(argv)
    DRY_RUN = a.dry_run
    sys.path.insert(0, str(ROOT))
    mode = getattr(a, "mode", None) or detect_mode()
    if a.cmd == "init":
        init(mode)
    elif a.cmd == "status":
        print_status(mode)
    elif a.cmd in ("down", "up"):
        svcs = services_of(mode, a.target)
        dc(mode, "stop" if a.cmd == "down" else "start", *svcs)
        print(("вимкнено: " if a.cmd == "down" else "увімкнено: ") + " ".join(svcs))
    elif a.cmd == "failover":
        failover(mode, a.target, a.n, a.batch, a.down_after, a.down_for)
    elif a.cmd == "verify":
        from artdb import mongo_store as ms
        from artdb.config import Settings
        s = Settings()
        sys.exit(verify(ms.connect(s.mongo_uri)[s.mongo_db], a.n))


if __name__ == "__main__":
    main()
