"""Energy of the budget windows and of the jobs, from the measured tranches.
Power model of a host of n cores with c busy cores (Alive host):
    P = P_idle * (n - c) / n + P_max * c / n
A host which is not Alive (off, dead) counts 0 W.
"""

from collections import namedtuple

from src.energy_budget.store import JobTranche

Window = namedtuple("Window", ["rules", "begin", "end", "budget_j"])
# hosts: {host: cores of the job on the host}
JobLoad = namedtuple("JobLoad", ["job_id", "begin", "end", "hosts", "besteffort"])


def host_power(power, cores, busy_cores):
    """Power of an Alive host with busy_cores of its cores used by jobs."""
    return power.idle * (cores - busy_cores) / cores + power.max * busy_cores / cores


def model_energy(host, t_from, t_to, jobs, cores, power):
    """Energy of an Alive host on ]t_from, t_to], by the power model."""
    host_jobs = [job for job in jobs if host in job.hosts]
    # cut the interval where a job begins or ends: the power is constant between
    dates = {t_from, t_to}
    for job in host_jobs:
        dates.update(t for t in (job.begin, job.end) if t_from < t < t_to)
    dates = sorted(dates)

    energy = 0
    for t0, t1 in zip(dates, dates[1:]):
        busy = sum(
            job.hosts[host] for job in host_jobs if job.begin <= t0 and t1 <= job.end
        )
        energy += host_power(power, cores, min(busy, cores)) * (t1 - t0)
    return energy


def host_used_energy(host, tranches, t_from, t_to, jobs, cores, power, alive):
    """Energy of a host on ]t_from, t_to]: its measured tranches, and the power model
    where there is no measure"""
    energy = 0
    t = t_from
    for tranche in sorted(tranches, key=lambda tranche: tranche.t_begin):
        inside = min(tranche.t_end, t_to) - max(tranche.t_begin, t_from)
        if inside <= 0:
            continue
        if alive and tranche.t_begin > t:
            energy += model_energy(host, t, tranche.t_begin, jobs, cores, power)
        energy += tranche.joules * inside / (tranche.t_end - tranche.t_begin)
        t = max(t, tranche.t_end)
    if alive and t < t_to:
        energy += model_energy(host, t, t_to, jobs, cores, power)
    return energy


def window_state(window, now, tranches, jobs, host_cores, powers, alive_hosts):
    """State of a budget window at the date now.

    tranches:    {host: [Tranche, ...]}, measured tranches of the hosts
    jobs:        [JobLoad, ...], jobs running, finished or in the Gantt
    host_cores:  {host: number of cores}
    powers:      {host: HostPower}
    alive_hosts: hosts which are Alive, the others count 0 W
    """
    past_end = min(now, window.end)
    future_begin = max(now, window.begin)

    used = 0
    committed = 0
    for host, cores in host_cores.items():
        alive = host in alive_hosts
        if window.begin < past_end:
            used += host_used_energy(
                host,
                tranches.get(host, []),
                window.begin,
                past_end,
                jobs,
                cores,
                powers[host],
                alive,
            )
        if alive and future_begin < window.end:
            committed += model_energy(
                host, future_begin, window.end, jobs, cores, powers[host]
            )

    # killed, a besteffort job leaves its host free, not off
    reclaimable = 0
    for job in jobs:
        if not job.besteffort:
            continue
        duration = min(job.end, window.end) - max(job.begin, future_begin)
        if duration <= 0:
            continue
        for host, job_cores in job.hosts.items():
            if host in alive_hosts:
                power = powers[host]
                reclaimable += (
                    (power.max - power.idle) * job_cores / host_cores[host] * duration
                )

    return {
        "used_j": used,
        "committed_j": committed,
        "reclaimable_j": reclaimable,
        "budget_j": window.budget_j,
        "begin": window.begin,
        "end": window.end,
    }


def job_energy(job, t_from, t_to, host_cores, powers):
    """Estimated energy of a job on ]t_from, t_to]: P_max of its part of each host."""
    duration = min(job.end, t_to) - max(job.begin, t_from)
    if duration <= 0:
        return 0
    power = sum(
        powers[host].max * cores / host_cores[host] for host, cores in job.hosts.items()
    )
    return power * duration


def job_new_tranches(job, t_measured_until, tranches, jobs, host_cores, powers):
    """New parts of the measured tranches for a job, after t_measured_until.

    Returns ([JobTranche, ...], new t_measured_until).
    """
    if any(not tranches.get(host) for host in job.hosts):
        return [], t_measured_until
    new_until = min(tranches[host][-1].t_end for host in job.hosts)

    parts = []
    for host, job_cores in job.hosts.items():
        cores = host_cores[host]
        power = powers[host]
        for tranche in tranches[host]:
            if not t_measured_until < tranche.t_end <= new_until:
                continue
            job_time = min(job.end, tranche.t_end) - max(job.begin, tranche.t_begin)
            model = model_energy(
                host, tranche.t_begin, tranche.t_end, jobs, cores, power
            )
            if job_time > 0 and model:
                job_model = power.max * job_cores / cores * job_time
                parts.append(
                    JobTranche(
                        host,
                        tranche.t_begin,
                        tranche.t_end,
                        tranche.joules * job_model / model,
                    )
                )
    return parts, max(new_until, t_measured_until)
