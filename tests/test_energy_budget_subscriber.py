import fakeredis
import pytest

from src.energy_budget import subscriber
from src.energy_budget.store import EnergyStore, LastProbe, Tranche


@pytest.fixture(scope="function")
def store():
    yield EnergyStore(fakeredis.FakeRedis(decode_responses=True), "oar:energy:")


def add_probes(store, host, measures):
    for t, joules in measures:
        store.add_probe(host, t, joules)


def test_first_measure_is_only_a_reference(store):
    add_probes(store, "node-1", [(1000, 2500)])

    subscriber.run_once(store, "subscriber")

    assert store.host_tranches("node-1", 0, 2000) == []
    assert store.get_last_probe("node-1") == LastProbe(1000, 2500)


def test_counter_increase_gives_a_tranche(store):
    add_probes(store, "node-1", [(1000, 2500), (1020, 5100)])

    subscriber.run_once(store, "subscriber")

    assert store.host_tranches("node-1", 0, 2000) == [Tranche(1000, 1020, 2600)]
    assert store.get_last_probe("node-1") == LastProbe(1020, 5100)


def test_measures_of_several_hosts_and_reads(store):
    """The last measure of a read is the reference of the next read."""
    store.add_probe("node-1", 1000, 0)
    store.add_probe("node-2", 1000, 100)
    store.add_probe("node-1", 1020, 4000)
    subscriber.run_once(store, "subscriber")

    store.add_probe("node-2", 1030, 3100)
    store.add_probe("node-1", 1040, 9000)
    subscriber.run_once(store, "subscriber")

    assert store.host_tranches("node-1", 0, 2000) == [
        Tranche(1000, 1020, 4000),
        Tranche(1020, 1040, 5000),
    ]
    assert store.host_tranches("node-2", 0, 2000) == [Tranche(1000, 1030, 3000)]


def test_counter_decrease_is_a_new_reference(store):
    """Restart of the machine or of the probe: no tranche, kao estimates it."""
    add_probes(
        store, "node-1", [(1000, 10000), (1020, 12000), (1040, 300), (1060, 2300)]
    )

    subscriber.run_once(store, "subscriber")

    assert store.host_tranches("node-1", 0, 2000) == [
        Tranche(1000, 1020, 2000),
        Tranche(1040, 1060, 2000),
    ]
    assert store.get_last_probe("node-1") == LastProbe(1060, 2300)


def test_measure_not_after_the_last_one_is_ignored(store):
    """A duplicate or a late measure is already counted by the counters."""
    add_probes(
        store, "node-1", [(1000, 2500), (1020, 5100), (1010, 3000), (1020, 5100)]
    )

    subscriber.run_once(store, "subscriber")

    assert store.host_tranches("node-1", 0, 2000) == [Tranche(1000, 1020, 2600)]
    assert store.get_last_probe("node-1") == LastProbe(1020, 5100)


def test_probes_handled_once(store):
    add_probes(store, "node-1", [(1000, 2500), (1020, 5100)])

    assert subscriber.run_once(store, "subscriber") == 2
    assert subscriber.run_once(store, "subscriber") == 0


def test_probes_not_acknowledged_handled_again_after_restart(store):
    """The subscriber stopped after reading, before the acknowledgement."""
    add_probes(store, "node-1", [(1000, 2500), (1020, 5100)])
    probes = store.read_probes("subscriber")
    subscriber.handle_probes(store, probes[:1])

    subscriber.run_once(store, "subscriber", pending=True)

    assert store.host_tranches("node-1", 0, 2000) == [Tranche(1000, 1020, 2600)]
    assert subscriber.run_once(store, "subscriber", pending=True) == 0


def test_old_data_trimmed_with_measure_dates(store):
    """Simulated dates (t = 1000..): with the clock of the machine, everything
    would be older than the retention."""
    add_probes(store, "node-1", [(t, t - 1000) for t in range(1000, 1220, 20)])

    subscriber.run_once(store, "subscriber", retention=100)

    tranches = store.host_tranches("node-1", 0, 2000)
    assert tranches[0] == Tranche(1080, 1100, 20)
    assert tranches[-1] == Tranche(1180, 1200, 20)


def test_nothing_trimmed_without_retention(store):
    add_probes(store, "node-1", [(t, t - 1000) for t in range(1000, 1220, 20)])

    subscriber.run_once(store, "subscriber")

    assert store.host_tranches("node-1", 0, 2000)[0] == Tranche(1000, 1020, 20)
