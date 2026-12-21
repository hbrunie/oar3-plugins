"""Admission of the jobs in the energy budget: called by the assign function
assign_energy_budget (src/custom_scheduling.py) for each job.

The job is placed where OAR would place it if its energy fits in the budget
window where it starts. If not, it is placed from the end of that window
"""

from collections import Counter

import redis
from procset import ProcSet
from sqlalchemy.orm import object_session

from oar.kao.scheduling import (
    assign_resources_mld_job_split_slots,
    find_first_suitable_contiguous_slots,
)
from oar.lib.globals import get_logger
from oar.lib.resource import ResourceSet
from src.energy_budget import cycle, policies, settings
from src.energy_budget.accounting import JobLoad, job_energy

logger = get_logger("oar.kamelot")

# the admission policy, see policies.py
POLICY = policies.remaining_energy


def assign(slots_set, job, hy, min_start_time):
    if not cycle.energy_calendar():
        return assign_resources_mld_job_split_slots(slots_set, job, hy, min_start_time)

    config = settings.load_config()
    resource_set = ResourceSet(object_session(job), config)
    host_cores, alive_hosts = cycle.read_hosts(resource_set)
    powers = settings.load_host_powers(config)
    try:
        budget = settings.connect(config).get_budget()
    except redis.RedisError as error:
        logger.error(
            "Energy budget: job {} not placed, Redis not reachable: {}".format(
                job.id, error
            )
        )
        return leave_waiting(job)

    now = slots_set.slots[1].b
    limit = now + int(config["QUOTAS_WINDOW_TIME_LIMIT"])
    loads = slot_loads(slots_set, resource_set)

    t = min_start_time
    while True:
        place = first_place(slots_set, job, hy, t)
        if place is None:
            # no resources for this job: OAR leaves it waiting
            return assign_resources_mld_job_split_slots(slots_set, job, hy, t)
        start, end, res_set = place
        if start > limit:
            logger.info(
                "Energy budget: job {} does not fit in the budget windows "
                "until {}".format(job.id, limit)
            )
            return leave_waiting(job)

        windows = cycle.budget_windows(start, start)
        if not windows:  # no energy budget at this date
            return assign_resources_mld_job_split_slots(slots_set, job, hy, start)
        window = windows[0]

        used_j = 0
        if window.begin < now:
            entry = budget.get("{}@{}".format(window.rules, window.begin))
            if entry is None:
                logger.error(
                    "Energy budget: job {} not placed, no used energy for the "
                    "window {}@{}".format(job.id, window.rules, window.begin)
                )
                return leave_waiting(job)
            used_j = entry["used_j"]

        hosts = Counter(resource_set.roid_2_network_address[roid] for roid in res_set)
        load = JobLoad(job.id, start, end, dict(hosts), False)
        energy = job_energy(load, window.begin, window.end, host_cores, powers)
        available = POLICY(
            window,
            now,
            used_j,
            loads,
            host_cores,
            powers,
            alive_hosts,
        )
        if energy <= available:
            return assign_resources_mld_job_split_slots(slots_set, job, hy, start)

        logger.info(
            "Energy budget: job {} needs {:.0f} J, {:.0f} J available in "
            "{}@{}".format(job.id, energy, available, window.rules, window.begin)
        )
        t = window.end


def first_place(slots_set, job, hy, min_start_time):
    """(start, end, resources) where OAR would place the job, without placing
    it: as assign_resources_mld_job_split_slots, the moldable which finishes
    first. None if no resources fit."""
    place = None
    for res_rqt in job.mld_res_rqts:
        walltime = res_rqt[1]
        res_set, sid_left, _ = find_first_suitable_contiguous_slots(
            slots_set, job, res_rqt, hy, min_start_time
        )
        if len(res_set) == 0:
            continue
        start = slots_set.slots[sid_left].b
        if place is None or start + walltime < place[1]:
            place = (start, start + walltime, res_set)
    return place


def slot_loads(slots_set, resource_set):
    """What is placed in the slot set, as loads: the busy cores of each host in
    each slot (running jobs, the Gantt, the jobs placed earlier in this
    scheduling; besteffort jobs only for the besteffort queue, as in OAR)."""
    loads = []
    sid = 1
    while sid:
        slot = slots_set.slots[sid]
        busy = resource_set.roid_itvs - slot.itvs
        hosts = Counter(resource_set.roid_2_network_address[roid] for roid in busy)
        if hosts:
            loads.append(JobLoad(None, slot.b, slot.e + 1, dict(hosts), False))
        sid = slot.next
    return loads


def leave_waiting(job):
    """Not placed in this scheduling, as OAR does for a job it can not place."""
    job.res_set = ProcSet()
    job.start_time = -1
    job.moldable_id = -1
