"""Розклад реплік: docker-compose.yml і scripts/cluster.py описують ОДНУ топологію, і втрата будь-якого
одного сервера лишає кожному replica set більшість. Перевіряється статично (без Docker)."""
import re
from pathlib import Path

import pytest
import yaml

from scripts import cluster

COMPOSE = yaml.safe_load((Path(__file__).resolve().parents[1] / "infra" / "docker-compose.yml").read_text("utf-8"))
SERVICES = COMPOSE["services"]


@pytest.mark.parametrize("mode", ["full", "lite"])
def test_compose_matches_topology(mode):
    top = cluster.TOPOLOGY[mode]
    for rs, spec in top["rs"].items():
        for m in spec["members"]:
            svc = SERVICES[m]
            assert svc["profiles"] == [mode]
            assert f"--replSet {rs} " in svc["command"] and f"--port {spec['port']}" in svc["command"]
            assert ("--configsvr" in svc["command"]) == (rs == "cfg")
            assert "--wiredTigerCacheSizeGB 0.25" in svc["command"] and "--oplogSize" in svc["command"]
    for m in top["mongos"]:
        cfg_hosts = re.search(r"--configdb cfg/(\S+)", SERVICES[m]["command"]).group(1).split(",")
        assert cfg_hosts == [f"{h}:27019" for h in top["rs"]["cfg"]["members"]]
    in_profile = {n for n, s in SERVICES.items() if s.get("profiles") == [mode]}
    expected = {m for spec in top["rs"].values() for m in spec["members"]} | set(top["mongos"])
    assert in_profile == expected


def test_es_and_redis_run_in_both_profiles():
    assert "profiles" not in SERVICES["elasticsearch"] and "profiles" not in SERVICES["redis"]


def test_each_replica_set_has_three_members_on_different_servers():
    for rs, spec in cluster.TOPOLOGY["full"]["rs"].items():
        servers = [m[3] for m in spec["members"]]
        assert len(spec["members"]) == 3 and len(set(servers)) == 3, rs


@pytest.mark.parametrize("server", "ABCD")
def test_any_single_server_loss_keeps_majority_everywhere(server):
    down = set(cluster.services_of("full", f"server:{server}"))
    assert down and all(s.startswith(f"srv{server}-") for s in down)
    for rs, spec in cluster.TOPOLOGY["full"]["rs"].items():
        alive = [m for m in spec["members"] if m not in down]
        assert len(alive) >= 2, f"{rs} втрачає більшість без сервера {server}"


def test_two_servers_down_breaks_some_shard():
    """Чесна межа: два сервери (напр. A і C) — sh1 лишається з 1 вузлом з 3 → без primary (запис на sh1 стоїть)."""
    down = set(cluster.services_of("full", "server:A")) | set(cluster.services_of("full", "server:C"))
    alive = [m for m in cluster.TOPOLOGY["full"]["rs"]["sh1"]["members"] if m not in down]
    assert len(alive) == 1


def test_targets():
    assert cluster.services_of("full", "shard:sh2") == ["srvB-sh2", "srvC-sh2", "srvD-sh2"]
    assert cluster.services_of("lite", "shard:sh2") == ["lite-sh2"]
    assert cluster.services_of("full", "replica:srvB-sh1") == ["srvB-sh1"]
    assert cluster.services_of("full", "service:elasticsearch") == ["elasticsearch"]
    for bad in ("replica:nope", "shard:sh9", "planet:x"):
        with pytest.raises(SystemExit):
            cluster.services_of("full", bad)
    with pytest.raises(SystemExit):
        cluster.services_of("lite", "server:A")


def test_preferred_primaries_are_on_different_servers():
    firsts = [spec["members"][0][3] for rs, spec in cluster.TOPOLOGY["full"]["rs"].items() if rs != "cfg"]
    assert len(set(firsts)) == 3            # primary sh1/sh2/sh3 на різних серверах → запис розподілений

def test_profiles_use_separate_compose_projects(monkeypatch):
    calls = []
    import subprocess
    def run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")
    monkeypatch.setattr(cluster.subprocess, "run", run)
    for mode in ("lite", "full"):
        cluster.dc(mode, "ps")
        assert calls[-1][calls[-1].index("-p") + 1] == f"art-catalog-{mode}"
    assert calls[0] != calls[1]


def test_published_ports_are_local():
    for svc in SERVICES.values():
        assert all(port.startswith("127.0.0.1:") for port in svc.get("ports", []))
