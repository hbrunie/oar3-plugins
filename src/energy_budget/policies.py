"""Admission policies: the energy a new job can still use in a budget window.

A policy is a function
    policy(window, now, used_j, loads, host_cores, powers, alive_hosts) -> joules
  window:      the budget window where the job would start (Window)
  now:         date of the scheduling
  used_j:      energy already used in the window (0 if it has not begun)
  loads:       [JobLoad, ...], what is already placed: running jobs, the Gantt
               and the jobs accepted earlier in this scheduling
  host_cores:  {host: number of cores}
  powers:      {host: HostPower}
  alive_hosts: hosts which are Alive

A job is accepted if its energy in the window is not more than this value.
The policy used is POLICY in admission.py.
"""

from src.energy_budget.accounting import job_energy, model_energy


def remaining_energy(window, now, used_j, loads, host_cores, powers, alive_hosts):
    """All the energy left in the window: budget - used - committed.

    committed: what the Alive hosts will use until the window end, idle
    consumption and placed jobs.
    """
    t_from = max(now, window.begin)
    committed = 0
    for host, cores in host_cores.items():
        if host in alive_hosts:
            committed += model_energy(
                host, t_from, window.end, loads, cores, powers[host]
            )
    return window.budget_j - used_j - committed


def average_power_energy(window, now, used_j, loads, host_cores, powers, alive_hosts):
    """The budget spread evenly over the window: what was allowed until now and
    not used, minus the energy of the placed jobs until the window end.

    The idle consumption to come is not counted: it is paid by the hours to come.
    A window not begun gives nothing.
    """
    if now <= window.begin:
        return 0
    allowed = window.budget_j * (now - window.begin) / (window.end - window.begin)
    jobs = sum(job_energy(load, now, window.end, host_cores, powers) for load in loads)
    return allowed - used_j - jobs
