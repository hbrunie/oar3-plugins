"""Energy budget in a kao cycle: accounting.

Called by extra_metasched_energy_budget (src/extra_metasched.py): the measured
tranches of the hosts are given to the jobs, and the state of the budget
windows is written in Redis. The scheduling is not changed.
"""

from collections import Counter, defaultdict

import redis

from oar.kao.quotas import Quotas
from oar.lib.globals import get_logger
from oar.lib.job_handling import get_scheduled_jobs
from oar.lib.models import (
    AssignedResource,
    Job,
    JobType,
    MoldableJobDescription,
    Resource,
)
from src.energy_budget import settings
from src.energy_budget.accounting import (
    JobLoad,
    Window,
    job_new_tranches,
    window_state,
)

logger = get_logger("oar.kamelot")

ENERGY_RULE = ("*", "*", "*", "*")
# jobs with resources: the current jobs of gantt_init_with_running_jobs in OAR,
# and the finished ones
STARTED_STATES = (
    "toLaunch",
    "Launching",
    "Running",
    "Finishing",
    "Suspended",
    "Resuming",
    "Terminated",
    "Error",
)


def run(db_session, plt, job_security_time, now):
    """Give the new measured tranches to the jobs, then write the state of the
    budget windows with the Gantt as it is now.

    Everything is read again at each call, like OAR does.
    """
    if not energy_calendar():
        logger.info("Energy budget: no temporal quotas with energy, nothing done")
        return

    config = settings.load_config()
    resource_set = plt.resource_set(db_session, config)
    host_cores, alive_hosts = read_hosts(resource_set)
    powers = settings.load_host_powers(config)
    jobs = jobs_with_resources(db_session, now - settings.retention(config))
    gantt_jobs = [
        gantt_job_load(job, resource_set, job_security_time)
        for job in get_scheduled_jobs(db_session, resource_set, job_security_time, now)
        if job.state == "Waiting"
    ]

    try:
        store = settings.connect(config)
        for job in jobs:
            save_job_new_tranches(store, job, jobs, host_cores, powers)

        entries = {}
        last_end = max([job.end for job in jobs + gantt_jobs] + [now])
        for window in budget_windows(now, last_end):
            tranches = {}
            if window.begin < now:
                tranches = {
                    host: store.host_tranches(host, window.begin, now)
                    for host in host_cores
                }
            state = window_state(
                window,
                now,
                tranches,
                jobs + gantt_jobs,
                host_cores,
                powers,
                alive_hosts,
            )
            entries["{}@{}".format(window.rules, window.begin)] = state
        store.save_budget(entries, now)
    except redis.RedisError as error:
        logger.error("Energy budget: Redis not reachable: {}".format(error))


def energy_calendar():
    """The quotas calendar, if one of its rules sets has an energy budget."""
    calendar = Quotas.calendar
    if not (Quotas.enabled and calendar):
        return None
    for rules in calendar.quotas_rules_list:
        if len(rules.get(ENERGY_RULE, [])) > 3:
            return calendar
    return None


def budget_windows(now, until):
    """Windows of the calendar from now to until, with an energy budget."""
    calendar = Quotas.calendar
    windows = []
    t = now
    while True:
        rules_id, begin, end = calendar.period_at(t)
        rules = calendar.quotas_rules_list[rules_id].get(ENERGY_RULE, [])
        if len(rules) > 3:
            name = calendar.quotas_id2rules[rules_id]
            windows.append(Window(name, begin, end, rules[3]))
        if end >= until or end <= t:
            return windows
        t = end


def save_job_new_tranches(store, job, jobs, host_cores, powers):
    measured = store.get_job_energy(job.job_id)
    measured_j, t_measured_until = measured if measured else (0, job.begin)
    if t_measured_until >= job.end:
        return  # its energy is final

    tranches = {
        host: store.host_tranches(host, t_measured_until, float("inf"))
        for host in job.hosts
    }
    parts, new_until = job_new_tranches(
        job, t_measured_until, tranches, jobs, host_cores, powers
    )
    if new_until > t_measured_until:
        measured_j += sum(part.joules for part in parts)
        store.save_job_energy(job.job_id, parts, measured_j, new_until)


def jobs_with_resources(db_session, since):
    """Started jobs, and jobs finished since this date, with their hosts."""
    # Resource.id keeps one row per resource (the same rows would be merged)
    rows = (
        db_session.query(
            Job,
            MoldableJobDescription.walltime,
            Resource.id,
            Resource.network_address,
        )
        .filter(Job.state.in_(STARTED_STATES))
        .filter(Job.start_time > 0)
        .filter((Job.stop_time == 0) | (Job.stop_time >= since))
        .filter(MoldableJobDescription.id == Job.assigned_moldable_job)
        .filter(AssignedResource.moldable_id == Job.assigned_moldable_job)
        .filter(Resource.id == AssignedResource.resource_id)
        .all()
    )

    hosts = defaultdict(Counter)
    jobs = {}
    for job, walltime, _, host in rows:
        hosts[job.id][host] += 1
        jobs[job.id] = (job, walltime)

    # besteffort is a job type, as in OAR
    besteffort_ids = {
        job_id
        for (job_id,) in db_session.query(JobType.job_id)
        .filter(JobType.job_id.in_(list(jobs)))
        .filter(JobType.type == "besteffort")
    }

    loads = []
    for job_id, (job, walltime) in jobs.items():
        end = job.stop_time if job.stop_time else job.start_time + walltime
        besteffort = job_id in besteffort_ids
        loads.append(
            JobLoad(job_id, job.start_time, end, dict(hosts[job_id]), besteffort)
        )
    return loads


def gantt_job_load(job, resource_set, job_security_time):
    """The walltime given by get_scheduled_jobs includes the security time."""
    hosts = Counter(resource_set.roid_2_network_address[roid] for roid in job.res_set)
    end = job.start_time + job.walltime - job_security_time
    besteffort = "besteffort" in job.types
    return JobLoad(job.id, job.start_time, end, dict(hosts), besteffort)


def read_hosts(resource_set):
    """Cores of each host (one resource is one core), and the Alive hosts."""
    resources = resource_set.resources_db
    host_cores = Counter(r.network_address for r in resources)
    alive_hosts = {r.network_address for r in resources if r.state == "Alive"}
    return host_cores, alive_hosts
