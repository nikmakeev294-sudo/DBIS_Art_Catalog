# Database — інфраструктура для інтеграції

Архів містить повний database/ з оригінального database_update.zip + цільові виправлення:
- Порти Docker опубліковані лише на 127.0.0.1.
- Lite/full використовують окремі Compose projects і окремі томи; нічого не видаляємо.
- scripts/cluster.py використовує відповідний проект і кореневий .env (за наявності), а init перевіряє шардованість та не позначає кластер готовим при помилці setup.
- Додані два статичні тести. 79 passed / 38 skipped у середовищі без живих Redis і Mongo/Elasticsearch, 13/13 перевірок топології окремо після правок.
- Шар ArtCatalog збережено для тестів, CLI/демонстрації та бенчмарків. UI використовує асинхронні адаптери бекенду, узгоджені з моделями, індексами та мапінгом бази.
- Зберігаються всі три шарди. Lite без резервних членів; full має 3 учасники replica set на шарду.
- Не використовувати docker compose down -v, docker volume rm, prune, не видаляти дані.
- У Windows PowerShell виконуємо команди поетапно; живий запуск поки не перевірено.

З кореня CourseWork, лише за відсутності .env:
  Copy-Item .\database\.env.example .\.env

З папки database/infra:
  docker compose --env-file ..\..\.env -p art-catalog-lite --profile lite config --services
  docker compose --env-file ..\..\.env -p art-catalog-lite --profile lite up -d --build

З папки database (після встановлення requirements.txt в окреме .venv):
  $env:MONGO_URI = "mongodb://127.0.0.1:27017"
  .\.venv\Scripts\python.exe -m scripts.cluster init --mode lite

Зупинка lite без видалення даних:
  docker compose --env-file ..\..\.env -p art-catalog-lite --profile lite stop
Full: замінити -p та --profile на art-catalog-full та full; URI з двома mongos.
Не запускати обидва профілі одночасно. Під час зміни профілю зупинити бекенд, перемкнути ART_SPILL_DIR перед стартом.
Налаштування .env.example містить стандартні порти; перед стартом перевірити, чи вони вільні.
