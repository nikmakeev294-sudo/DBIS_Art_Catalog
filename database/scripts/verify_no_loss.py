"""Перевіряє, що після аварії жоден запис не втрачено, і показує розподіл документів по шардах.
python -m scripts.verify_no_loss 20000"""
import sys

from bookdb.config import Settings
from bookdb import mongo_store as ms

N = int(sys.argv[1]) if len(sys.argv) > 1 else 20000
s = Settings(); db = ms.connect(s.mongo_uri)[s.mongo_db]
have = {d["_id"] for d in db.failover_probe.find({}, {"_id": 1})}
missing = [i for i in range(1, N + 1) if i not in have]
print(f"записів: {len(have)}/{N}; втрачено: {len(missing)}", missing[:10])
stats = db.command("collStats", "failover_probe")
per_shard = {k: v["count"] for k, v in stats.get("shards", {}).items()}
print("документів по шардах:", per_shard or "(колекція не шардована!)")
if len(per_shard) < 3:
    print("УВАГА: запис пішов не на всі шарди — демонстрація некоректна"); sys.exit(2)
sys.exit(1 if missing else 0)
