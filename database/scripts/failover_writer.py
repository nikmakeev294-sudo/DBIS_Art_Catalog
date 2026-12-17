"""Безперервний запис з номерами seq=1..N (w=majority). Під час роботи вимкніть сервер:  docker compose stop srvB-sh1 srvB-sh2 srvB-cfg
python -m scripts.failover_writer 20000"""
import sys
import time

from pymongo.errors import PyMongoError

from bookdb.config import Settings
from bookdb import mongo_store as ms

N = int(sys.argv[1]) if len(sys.argv) > 1 else 20000
s = Settings(); db = ms.connect(s.mongo_uri)[s.mongo_db]
db.failover_probe.delete_many({})     # НЕ drop(): інакше зникне шардування колекції
fails = 0
t0 = time.time()
for seq in range(1, N + 1):
    for attempt in range(30):
        try:
            db.failover_probe.insert_one({"_id": seq, "payload": "x" * 100})
            break
        except PyMongoError as e:
            fails += 1; time.sleep(0.5)
    else:
        print(f"seq={seq}: не вдалося записати за 30 спроб"); sys.exit(1)
    if seq % 1000 == 0:
        print(f"{seq}/{N}  помилок/повторів: {fails}  {time.time()-t0:.0f}s", flush=True)
print("готово, повторів:", fails)
