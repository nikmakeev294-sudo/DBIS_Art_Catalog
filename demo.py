"""Демонстрації шару БД (запускати з папки database/ на запущеному кластері):

  python -m scripts.demo setup                         # індекси MongoDB + індекс ES (ідемпотентно)
  python -m scripts.demo load --n 10000                # тестові твори + художники + музеї (Mongo → ES)
  python -m scripts.demo search "моне пейзаж" --style Імпресіонізм --sort -year
  python -m scripts.demo aggregate --by style          # агрегація по всіх шардах + explain (які шарди брали участь)
  python -m scripts.demo bench --n 20000 --threads 4   # швидкість запису: 1 шарда vs 3 шарди (однакові дані)
  python -m scripts.demo health                        # стан компонентів, кеш, шарди, репліки (JSON)
"""
import argparse
import json
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from artdb import ArtCatalog, Settings          # noqa: E402
from artdb import mongo_store as ms             # noqa: E402
from artdb import sample                        # noqa: E402


def _dump(x):
    print(json.dumps(x, ensure_ascii=False, indent=2, default=str))


def load(cat: ArtCatalog, n: int, batch: int, start: int):
    print("довідники:", cat.upsert_artists(sample.artists()), "художників,", cat.upsert_museums(sample.museums()), "музеїв")
    t0, ok, idx = time.time(), 0, 0
    for i in range(start, start + n, batch):
        r = cat.save_and_index(sample.batch(i, min(batch, start + n - i)))
        ok, idx = ok + r["ok"], idx + r["indexed"]
    dt = time.time() - t0
    print(f"записано в MongoDB: {ok}, проіндексовано в ES: {idx}, {dt:.1f} с ({ok / dt:.0f} док/с, батч {batch})")


def bench(cat: ArtCatalog, n: int, batch: int, threads: int, with_indexes: bool = False):
    """Ті самі n документів пишемо в незашардовану колекцію (уся лягає на ОДНУ шарду — primary-шарду бази)
    і в зашардовану за hashed(_id) (розподіляється на 3 шарди). w=majority в обох випадках."""
    db = cat.db
    admin = db.client.admin
    for name in ("bench_1shard", "bench_3shards"):
        db[name].drop()
    admin.command("shardCollection", f"{db.name}.bench_3shards", key={"_id": "hashed"})
    if with_indexes:                       # ті самі вторинні індекси, що в artworks: видно ціну індексів на запис
        for name in ("bench_1shard", "bench_3shards"):
            for keys, iname in ms.ARTWORK_INDEXES:
                db[name].create_index(keys, name=iname)
    docs = [ms.to_doc(d) for d in sample.batch(1, n, run_id="bench")]
    results = {}
    for name in ("bench_1shard", "bench_3shards"):
        coll, parts = db[name], [docs[i::threads] for i in range(threads)]

        def work(part):
            for j in range(0, len(part), batch):
                coll.insert_many(part[j:j + batch], ordered=False)
        ts = [threading.Thread(target=work, args=(p,)) for p in parts]
        t0 = time.perf_counter()
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        dt = time.perf_counter() - t0
        dist = ms.shard_distribution(db, name)
        results[name] = {"docs": n, "seconds": round(dt, 2), "docs_per_s": round(n / dt),
                         "per_shard": {s["shard"]: s["count"] for s in dist["shards"]}}
        print(f"{name:14} {n} док за {dt:6.2f} с = {n / dt:7.0f} док/с; по шардах: {results[name]['per_shard']}")
    for name in ("bench_1shard", "bench_3shards"):
        db[name].drop()
    out = ROOT / "results"
    out.mkdir(exist_ok=True)
    path = out / f"bench_write_{time.strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps({"batch": batch, "threads": threads, "with_indexes": with_indexes, **results}, ensure_ascii=False, indent=2),
                    encoding="utf-8")
    print("збережено:", path)
    print("Примітка: на одному ноутбуці всі шарди ділять ті самі CPU і диск — виграш від шардування тут менший,"
          " ніж на окремих машинах; пояснення див. DATABASE_HANDOFF.md, розділ 13.")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m scripts.demo", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("setup")
    p = sub.add_parser("load"); p.add_argument("--n", type=int, default=10000)
    p.add_argument("--batch", type=int, default=500); p.add_argument("--start", type=int, default=1)
    p = sub.add_parser("search"); p.add_argument("query", nargs="?", default="")
    for f in ("--style", "--material", "--country", "--sort"):
        p.add_argument(f)
    p.add_argument("--year-from", type=int); p.add_argument("--year-to", type=int)
    p.add_argument("--page", type=int, default=1); p.add_argument("--page-size", type=int, default=5)
    p = sub.add_parser("aggregate"); p.add_argument("--by", default="style", choices=sorted(ms.GROUP_BY))
    p = sub.add_parser("bench"); p.add_argument("--n", type=int, default=20000)
    p.add_argument("--batch", type=int, default=500); p.add_argument("--threads", type=int, default=4)
    p.add_argument("--indexes", action="store_true", help="додати вторинні індекси artworks в обидві колекції")
    sub.add_parser("health")
    a = ap.parse_args(argv)
    cat = ArtCatalog.from_settings(Settings())
    if a.cmd == "setup":
        _dump(cat.setup())
    elif a.cmd == "load":
        cat.setup()
        load(cat, a.n, a.batch, a.start)
    elif a.cmd == "search":
        t0 = time.perf_counter()
        res = cat.search(a.query, style=a.style, material=a.material, country=a.country, year_from=a.year_from,
                         year_to=a.year_to, sort=a.sort, page=a.page, page_size=a.page_size)
        print(f"знайдено {res['total']} (сторінок {res['pages']}), джерело {res['source']}, degraded={res['degraded']},"
              f" {1000 * (time.perf_counter() - t0):.1f} мс")
        for it in res["items"]:
            print(f"  {it['id']}  {it['year']}  {it['title_html']} — {it['artist_name']} ({it['museum_name']})")
            for sn in it.get("snippets", []):
                print("      …", sn)
        _dump(cat.cache_stats())
    elif a.cmd == "aggregate":
        t0 = time.perf_counter()
        rows = cat.aggregate_by(a.by)
        print(f"агрегація за {a.by}: {1000 * (time.perf_counter() - t0):.0f} мс")
        for r in rows:
            print(f"  {str(r['key']):40} {r['count']:>8}   роки {r['year_min']}–{r['year_max']}")
        try:
            _dump({"explain": ms.explain_aggregation(cat.db, a.by)})
        except Exception as e:
            print("explain недоступний:", e)
    elif a.cmd == "bench":
        bench(cat, a.n, a.batch, a.threads, a.indexes)
    elif a.cmd == "health":
        _dump({"health": cat.health(), "cache": cat.cache_stats(), "cluster": cat.cluster_stats()})


if __name__ == "__main__":
    main()
