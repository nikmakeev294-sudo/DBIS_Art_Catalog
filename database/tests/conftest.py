import os
import shutil
import socket
import subprocess
import time

import pytest
import redis


def _free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


@pytest.fixture(scope="session")
def redis_server(tmp_path_factory):
    """Справжній redis-server на вільному порту (тести кешу не використовують моки)."""
    exe = shutil.which("redis-server")
    if not exe:
        pytest.skip("redis-server не встановлено")
    port = _free_port()
    proc = subprocess.Popen([exe, "--port", str(port), "--save", "", "--appendonly", "no",
                             "--dir", str(tmp_path_factory.mktemp("redis"))],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    client = redis.Redis(port=port, decode_responses=True)
    for _ in range(50):
        try:
            client.ping(); break
        except redis.ConnectionError:
            time.sleep(0.1)
    yield port
    proc.terminate(); proc.wait(timeout=5)


@pytest.fixture
def rclient(redis_server):
    c = redis.Redis(port=redis_server, decode_responses=True)
    c.flushall()
    return c
