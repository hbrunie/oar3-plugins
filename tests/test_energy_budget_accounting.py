from src.energy_budget.accounting import (
    JobLoad,
    Window,
    host_power,
    job_energy,
    job_new_tranches,
    window_state,
)
from src.energy_budget.settings import HostPower
from src.energy_budget.store import JobTranche, Tranche

# hosts of 32 cores, 100 W when free, 400 W when busy
POWER = HostPower(100, 400)
WINDOW = Window("quotas_workday", 1000, 2000, 10000000)


def powers(*hosts):
    return {host: POWER for host in hosts}


def whole_host_job(job_id, host, begin, end, besteffort=False):
    return JobLoad(job_id, begin, end, {host: 32}, besteffort)


def test_host_power():
    assert host_power(POWER, 32, 0) == 100
    assert host_power(POWER, 32, 16) == 250
    assert host_power(POWER, 32, 32) == 400


# Budget windows


def test_used_energy_cuts_tranches_at_window_begin():
    tranches = {"node-1": [Tranche(990, 1010, 2000), Tranche(1010, 1030, 2000)]}

    state = window_state(
        WINDOW, 1030, tranches, [], {"node-1": 32}, powers("node-1"), {"node-1"}
    )

    assert state["used_j"] == 1000 + 2000


def test_used_energy_estimates_after_the_last_measure():
    """node-1 is busy after its last measure (400 W); node-2 is off (0 W)."""
    tranches = {
        "node-1": [Tranche(1000, 1020, 8000)],
        "node-2": [Tranche(1000, 1020, 2000)],
    }
    jobs = [whole_host_job(1, "node-1", 900, 1500)]

    state = window_state(
        WINDOW,
        1050,
        tranches,
        jobs,
        {"node-1": 32, "node-2": 32},
        powers("node-1", "node-2"),
        {"node-1"},
    )

    assert state["used_j"] == (8000 + 400 * 30) + 2000


def test_committed_energy():
    """node-1: running job from 1000 to 1800; 
    node-2: running job from 1700 to out the budget window;
    node-3: free; node-4: off"""
    jobs = [
        whole_host_job(1, "node-1", 1000, 1800),
        whole_host_job(2, "node-2", 1700, 2500),
    ]
    hosts = ("node-1", "node-2", "node-3", "node-4")

    state = window_state(
        WINDOW,
        1500,
        {},
        jobs,
        {host: 32 for host in hosts},
        powers(*hosts),
        {"node-1", "node-2", "node-3"},
    )

    assert state == {
        # no measure: all estimated
        "used_j": 400 * 500 + 100 * 500 + 100 * 500,
        "committed_j": (400 * 300 + 100 * 200) + (100 * 200 + 400 * 300) + 100 * 500,
        "reclaimable_j": 0,
        "budget_j": 10000000,
        "begin": 1000,
        "end": 2000,
    }


def test_reclaimable_energy_of_besteffort_jobs():
    """Killed, a besteffort job leaves its host free (100 W), not off."""
    jobs = [
        whole_host_job(1, "node-1", 1400, 3000, besteffort=True),
        whole_host_job(2, "node-2", 1400, 3000),
    ]

    state = window_state(
        WINDOW,
        1500,
        {},
        jobs,
        {"node-1": 32, "node-2": 32},
        powers("node-1", "node-2"),
        {"node-1", "node-2"},
    )

    assert state["committed_j"] == 400 * 500 * 2
    assert state["reclaimable_j"] == (400 - 100) * 500


def test_window_after_now():
    window = Window("quotas_night", 2000, 3000, 5000000)

    state = window_state(
        window, 1500, {}, [], {"node-1": 32}, powers("node-1"), {"node-1"}
    )

    assert state["used_j"] == 0
    assert state["committed_j"] == 100 * 1000


# Energy of the jobs


def test_job_energy_in_an_interval():
    """P_max of its part of each host, only inside ]t_from, t_to]."""
    job = JobLoad(7, 1500, 3000, {"node-1": 32, "node-2": 16}, False)

    energy = job_energy(
        job, 1000, 2000, {"node-1": 32, "node-2": 32}, powers("node-1", "node-2")
    )

    assert energy == (400 + 400 / 2) * 500


def test_job_new_tranches_shares_a_tranche_between_jobs():
    """Job 1 ends at 110, node-1 is free until job 2 starts at 115.
    Power model: 400 W x 10 s + 100 W x 5 s + 400 W x 5 s = 6500 J,
    the measure is 13000 J: twice the model."""
    job_1 = whole_host_job(1, "node-1", 50, 110)
    job_2 = whole_host_job(2, "node-1", 115, 300)
    tranches = {"node-1": [Tranche(100, 120, 13000)]}
    host = {"node-1": 32}

    parts_1, _ = job_new_tranches(
        job_1, 50, tranches, [job_1, job_2], host, powers("node-1")
    )
    parts_2, _ = job_new_tranches(
        job_2, 115, tranches, [job_1, job_2], host, powers("node-1")
    )

    assert parts_1 == [JobTranche("node-1", 100, 120, 8000)]
    assert parts_2 == [JobTranche("node-1", 100, 120, 4000)]


def test_job_new_tranches_measured_on_all_its_hosts():
    """Measured until 120: node-2 has no measure after 120 yet."""
    job = JobLoad(7, 100, 1000, {"node-1": 32, "node-2": 32}, False)
    tranches = {
        "node-1": [Tranche(100, 120, 8000), Tranche(120, 140, 8000)],
        "node-2": [Tranche(100, 120, 8000)],
    }
    host_cores = {"node-1": 32, "node-2": 32}

    parts, t_measured_until = job_new_tranches(
        job, 100, tranches, [job], host_cores, powers("node-1", "node-2")
    )

    assert parts == [
        JobTranche("node-1", 100, 120, 8000),
        JobTranche("node-2", 100, 120, 8000),
    ]
    assert t_measured_until == 120

    # later, node-2 is measured until 140: only the new tranches
    tranches["node-2"].append(Tranche(120, 140, 8000))
    parts, t_measured_until = job_new_tranches(
        job, 120, tranches, [job], host_cores, powers("node-1", "node-2")
    )

    assert parts == [
        JobTranche("node-1", 120, 140, 8000),
        JobTranche("node-2", 120, 140, 8000),
    ]
    assert t_measured_until == 140


def test_job_new_tranches_host_without_measure():
    job = JobLoad(7, 100, 1000, {"node-1": 32, "node-3": 32}, False)
    tranches = {"node-1": [Tranche(100, 120, 8000)]}

    parts, t_measured_until = job_new_tranches(
        job,
        100,
        tranches,
        [job],
        {"node-1": 32, "node-3": 32},
        powers("node-1", "node-3"),
    )

    assert (parts, t_measured_until) == ([], 100)
