"""Створює індекс books в Elasticsearch з мапінгом infra/es/books_index.json.   python -m scripts.setup_es"""
from elasticsearch import Elasticsearch
from bookdb.config import Settings
from bookdb.search import BookSearch

s = Settings()
print("створено" if BookSearch(Elasticsearch(s.es_url), s.es_index).ensure_index() else "індекс уже існує")
