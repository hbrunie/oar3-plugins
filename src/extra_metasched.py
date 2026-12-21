# coding: utf-8
"""Extra metascheduling functions which can be called between each queue handling
"""

from oar.lib.globals import init_config, get_logger
from oar.lib.models import Resource
from src.energy_budget import cycle as energy_cycle

config = init_config()
logger = get_logger("oar.kamelot")

def extra_metasched_default(
    db_session,
    prev_queue,
    plt,
    scheduled_jobs,
    all_slot_sets,
    job_security_time,
    queue,
    initial_time_sec,
    extra_metasched_config,
):
    logger.info("ExtraMetaSched : plugin successfully called ;)")
    pass


def extra_metasched_logger(
    db_session,
    prev_queue,
    plt,
    scheduled_jobs,
    all_slot_sets,
    job_security_time,
    queue,
    initial_time_sec,
    extra_metasched_config,
):
    logger.info("ExtraMetaSched : plugin successfully called ;)")

    
def extra_metasched_foo(
    db_session,
    prev_queue,
    plt,
    scheduled_jobs,
    all_slot_sets,
    job_security_time,
    queue,
    initial_time_sec,
    extra_metasched_config,
):

    if prev_queue is None:
        # set first resource deployable
        first_id = db_session.query(Resource).first().id
        db_session.query(Resource).filter(Resource.id == first_id).update(
            {Resource.deploy: "YES"}, synchronize_session=False
        )
        db_session.commit()


def extra_metasched_energy_budget(
    db_session,
    prev_queue,
    plt,
    scheduled_jobs,
    all_slot_sets,
    job_security_time,
    queue,
    initial_time_sec,
    extra_metasched_config,
):
    """Energy budget, step 1: give the measured energy to the jobs and write the
    state of the budget windows in Redis. The scheduling is not changed here."""
    energy_cycle.run(db_session, plt, job_security_time, initial_time_sec)
