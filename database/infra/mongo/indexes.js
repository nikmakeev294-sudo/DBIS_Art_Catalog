// Виконується через mongos. Ключ шардування books — hashed(_id): рівномірний розподіл запису по 3 шардах.
// Компроміс: запити за жанром/автором — scatter-gather по всіх шардах (прийнятно для читання; запис масштабується).
const d = db.getSiblingDB("bookstore");
sh.enableSharding("bookstore");

d.books.createIndex({ genres: 1, year: -1 }, { name: "genres_year" });
d.books.createIndex({ year: -1 }, { name: "year" });
d.books.createIndex({ author_ids: 1, title: 1 }, { name: "author_title" });
d.books.createIndex({ awards: 1 }, { name: "awards" });
d.authors.createIndex({ name: 1 }, { name: "name" });

db.adminCommand({ shardCollection: "bookstore.books", key: { _id: "hashed" }, numInitialChunks: 6 });
// Тестова колекція для демонстрації відмовостійкості (scripts/failover_*): теж шардована, щоб запис ішов на ВСІ шарди.
db.adminCommand({ shardCollection: "bookstore.failover_probe", key: { _id: "hashed" }, numInitialChunks: 6 });
// authors — невелика довідкова колекція, лишається на primary-шарді (не шардуємо).
