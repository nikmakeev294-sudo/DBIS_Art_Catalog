// Шардування (виконується через mongos командою `python -m scripts.cluster init`).
// Вторинні індекси artworks створює Python (artdb.mongo_store.ensure_indexes) — одне джерело правди.
// Ключ шардування artworks — hashed(_id): рівномірний розподіл ЗАПИСУ по 3 шардах, читання за id — на одну шарду.
// Компроміс: фільтри за стилем/роком і пошук — scatter-gather по всіх шардах (виконуються паралельно).
const dbName = "art_catalog";
sh.enableSharding(dbName);
sh.shardCollection(dbName + ".artworks", { _id: "hashed" });
// Колекція для демонстрації відмов (python -m scripts.cluster failover ...): теж шардована, щоб запис ішов на ВСІ шарди.
sh.shardCollection(dbName + ".failover_probe", { _id: "hashed" });
// artists і museums — маленькі довідники: не шардуються, лежать на primary-шарді бази.
print("sharded: " + db.getSiblingDB("config").collections.find({ _id: /^art_catalog\./ }).map(c => c._id).toArray().join(", "));
