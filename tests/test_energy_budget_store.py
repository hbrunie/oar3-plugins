import fakeredis
import pytest

from src.energy_budget.store import (
    EnergyStore,
    JobEnergyMeasured,
    JobTranche,
    LastProbe,
    Tranche,
)


@pytest.fixture(scope="function")
def store():
    yield EnergyStore(fakeredis.FakeRedis(decode_responses=True), "oar:energy:")


def write_tranches(store, host, tranches):
    store.save_measures({host: tranches}, {host: LastProbe(tranches[-1].t_end, 0)})


# Probes and subscriber


def test_probes_read_once_by_subscriber(store):
    store.add_probe("node-1", 1797000000, 2500)
    store.add_probe("node-2", 1797000000.5, 1800.25)

    probes = store.read_probes("subscriber-1")
    store.ack_probes(probes)

    assert [(p.host, p.t, p.joules) for p in probes] == [
        ("node-1", 1797000000, 2500),
        ("node-2", 1797000000.5, 1800.25),
    ]
    assert store.read_probes("subscriber-1") == []


def test_save_measures(store):
    store.save_measures(
        {"node-1": [Tranche(0, 20, 2600)], "node-2": []},
        {"node-1": LastProbe(20, 5100), "node-2": LastProbe(20, 1800)},
    )

    assert store.host_tranches("node-1", 0, 20) == [Tranche(0, 20, 2600)]
    assert store.get_last_probe("node-1") == LastProbe(20, 5100)
    assert store.host_tranches("node-2", 0, 20) == []
    assert store.get_last_probe("node-2") == LastProbe(20, 1800)
    assert store.get_last_probe("node-3") is None


def test_host_tranches_overlapping_a_window(store):
    write_tranches(
        store,
        "node-1",
        [
            Tranche(0, 20, 100),
            Tranche(20, 40, 200),
            Tranche(40, 60, 300),
        ],
    )

    assert store.host_tranches("node-1", 25, 45) == [
        Tranche(20, 40, 200),
        Tranche(40, 60, 300),
    ]
    assert store.host_tranches("node-1", 20, 40) == [Tranche(20, 40, 200)]
    assert store.host_tranches("node-2", 0, 60) == []


# Jobs and budget (kao)


def test_save_job_energy(store):
    store.save_job_energy(7, [JobTranche("node-1", 100, 120, 4000)], 4000, 120)
    store.save_job_energy(7, [JobTranche("node-1", 120, 140, 4500)], 8500, 140)

    assert store.get_job_energy(7) == JobEnergyMeasured(8500, 140)
    assert store.job_tranches(7, 0, 200) == [
        JobTranche("node-1", 100, 120, 4000),
        JobTranche("node-1", 120, 140, 4500),
    ]
    assert store.get_job_energy(8) is None


def test_job_tranches_of_two_hosts_measured_at_the_same_dates(store):
    """The host in the member keeps both tranches (same dates, same energy)."""
    store.save_job_energy(
        7,
        [JobTranche("node-1", 100, 120, 2600), JobTranche("node-2", 100, 120, 2600)],
        5200,
        120,
    )

    assert store.job_tranches(7, 0, 200) == [
        JobTranche("node-1", 100, 120, 2600),
        JobTranche("node-2", 100, 120, 2600),
    ]


def test_save_budget_replaces_previous_state(store):
    store.save_budget(
        {"jour@1797000000": {"used_j": 100, "budget_j": 1000}}, 1797000000
    )
    store.save_budget({"nuit@1797030000": {"used_j": 5, "budget_j": 50}}, 1797000060)

    assert store.get_budget() == {"nuit@1797030000": {"used_j": 5, "budget_j": 50}}
    assert store.budget_updated_at() == 1797000060


# Cleanup


def test_trim_subscriber_data_uses_measure_dates(store):
    """Simulated dates (t = 1000..) are far from the Redis clock of the ids."""
    for t in (1000, 1020, 1040):
        store.add_probe("node-1", t, t)
    store.read_probes("subscriber-1")
    write_tranches(store, "node-1", [Tranche(1000, 1020, 20)])
    write_tranches(store, "node-1", [Tranche(1020, 1040, 20)])

    store.trim_subscriber_data(1030)

    assert [
        t
        for _, fields in store.redis.xrange("oar:energy:probe:in")
        for t in [int(fields["t"])]
    ] == [1040]
    assert store.host_tranches("node-1", 0, 2000) == [Tranche(1020, 1040, 20)]

    store.trim_subscriber_data(5000)
    store.add_probe("node-1", 5000, 5000)
    assert [p.t for p in store.read_probes("subscriber-1")] == [5000]


def test_trim_jobs_removes_jobs_measured_before(store):
    store.save_job_energy(1, [JobTranche("node-1", 0, 1000, 5000)], 5000, 1000)
    store.save_job_energy(2, [JobTranche("node-1", 2500, 3000, 2500)], 2500, 3000)

    store.trim_jobs(2000)

    assert store.get_job_energy(1) is None
    assert store.job_tranches(1, 0, 1000) == []
    assert store.get_job_energy(2) == JobEnergyMeasured(2500, 3000)
    assert store.job_tranches(2, 0, 3000) == [JobTranche("node-1", 2500, 3000, 2500)]
