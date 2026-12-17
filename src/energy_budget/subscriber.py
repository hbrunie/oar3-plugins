"""Probe subscriber: reads the measures of probe:in, writes the host tranches.

A daemon on the OAR server, the same for every site: the probe adapter of the
site writes the measures in probe:in.
"""

from src.energy_budget import settings
from src.energy_budget.store import LastProbe, Tranche


def handle_probes(store, probes):
    """Write a tranche for each counter that went up since the last measure.
    Returns the last measure of each host that changed.
    """
    tranches = {}
    last_probes = {}
    for probe in probes:
        last = last_probes.get(probe.host) or store.get_last_probe(probe.host)
        if last is not None and probe.t <= last.t:
            continue
        if last is not None and probe.joules >= last.joules:
            tranches.setdefault(probe.host, []).append(
                Tranche(last.t, probe.t, probe.joules - last.joules)
            )
        last_probes[probe.host] = LastProbe(probe.t, probe.joules)
    store.save_measures(tranches, last_probes)
    return last_probes


def run_once(store, consumer, retention=None, block=None, pending=False):
    """Read, handle and acknowledge the measures.

    retention: remove the data older than the last measure minus retention
                None keeps everything
    Returns the number of measures read.
    """
    probes = store.read_probes(consumer, block=block, pending=pending)
    if not probes:
        return 0
    last_probes = handle_probes(store, probes)
    store.ack_probes(probes)
    if retention is not None and last_probes:
        latest = max(last_probe.t for last_probe in last_probes.values())
        store.trim_subscriber_data(latest - retention)
    return len(probes)


def run(store, consumer, retention=None, block=5000):
    # measures read before a stop, not acknowledged
    while run_once(store, consumer, retention, pending=True):
        pass
    while True:
        run_once(store, consumer, retention, block=block)


def main():
    config = settings.load_config()
    retention = settings.retention(config) if settings.trim_enabled(config) else None
    run(settings.connect(config), "subscriber", retention)

if __name__ == "__main__":
    main()
