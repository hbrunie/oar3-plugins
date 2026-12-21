# coding: utf-8
"""The energy budget plugin called by meta_schedule: accounting and admission
of the jobs."""
import json
import os
from datetime import datetime
from tempfile import mkstemp

import fakeredis
import pytest
from sqlalchemy.orm import scoped_session, sessionmaker

import oar.lib.tools  # for monkeypatching
from oar.kao.meta_sched import meta_schedule
from oar.kao.quotas import Quotas
from oar.lib.database import ephemeral_session
from oar.lib.job_handling import insert_job
from oar.lib.models import (
    AssignedResource,
    GanttJobsPrediction,
    Job,
    MoldableJobDescription,
    Queue,
    Resource,
)
from src.energy_budget import cycle, settings, subscriber
from src.energy_budget.store import EnergyStore, JobEnergyMeasured, JobTranche, Tranche

MONDAY = int(datetime(2026, 12, 14).timestamp())  # Monday 00:00, local time
NOW = MONDAY + 10 * 3600

# Monday: 100 MJ, the rest of the week: 500 MJ
CALENDAR = {
    "periodical": [
        ["* mon * *", "quotas_monday", "monday"],
        ["* tue-sun * *", "quotas_week", "rest of the week"],
    ],
    "quotas_monday": {"*,*,*,*": [-1, -1, -1, 100000000]},
    "quotas_week": {"*,*,*,*": [-1, -1, -1, 500000000]},
}

# the plugin default powers are used: 150 W for a free host, 400 W for a busy one


@pytest.fixture(scope="function", autouse=True)
def db(request, setup_config):
    _, engine = setup_config
    session_factory = sessionmaker(bind=engine)
    scoped = scoped_session(session_factory)

    with ephemeral_session(scoped, engine, bind=engine) as session:
        Queue.create(
            session,
            name="admin",
            priority=10,
            scheduler_policy="kamelot",
            state="Active",
        )
        Queue.create(
            session,
            name="default",
            priority=3,
            scheduler_policy="kamelot",
            state="Active",
        )
        for host in ("node-1", "node-1", "node-2", "node-2"):
            Resource.create(session, network_address=host)
        yield session


@pytest.fixture(scope="function", autouse=True)
def monkeypatch_tools(request, monkeypatch):
    monkeypatch.setattr(oar.lib.tools, "create_almighty_socket", lambda x, y: None)
    monkeypatch.setattr(oar.lib.tools, "notify_almighty", lambda x: True)
    monkeypatch.setattr(oar.lib.tools, "notify_bipbip_commander", lambda x: True)
    monkeypatch.setattr(
        oar.lib.tools, "notify_tcp_socket", lambda addr, port, msg: len(msg)
    )
    monkeypatch.setattr(
        oar.lib.tools, "notify_user", lambda job, state, msg: len(state + msg)
    )
    monkeypatch.setattr(oar.lib.tools, "get_date", lambda session: NOW)


@pytest.fixture(scope="function", autouse=True)
def oar_conf(request, setup_config):
    config, _ = setup_config
    config["EXTRA_METASCHED"] = "energy_budget"
    config["QUOTAS"] = "yes"
    _, config["QUOTAS_CONF_FILE"] = mkstemp()
    with open(config["QUOTAS_CONF_FILE"], "w") as quotas_file:
        json.dump(CALENDAR, quotas_file)

    yield config

    Quotas.enabled = False
    Quotas.calendar = None
    Quotas.default_rules = {}
    Quotas.job_types = ["*"]
    config["QUOTAS"] = "no"
    os.remove(config["QUOTAS_CONF_FILE"])
    del config["QUOTAS_CONF_FILE"]
    config["EXTRA_METASCHED"] = "default"


@pytest.fixture(scope="function")
def store(monkeypatch):
    store = EnergyStore(fakeredis.FakeRedis(decode_responses=True), "oar:energy:")
    monkeypatch.setattr(settings, "connect", lambda config: store)
    yield store


def insert_job_on(db, host, state, start_time, walltime=3600, stop_time=0, types=()):
    """A job with its resources assigned on a whole host."""
    job_id = insert_job(
        db,
        res=[(walltime, [("resource_id=2", "")])],
        state=state,
        start_time=start_time,
        stop_time=stop_time,
        types=list(types),
    )
    moldable = db.query(MoldableJobDescription).filter_by(job_id=job_id).one()
    db.query(Job).filter(Job.id == job_id).update(
        {Job.assigned_moldable_job: moldable.id}, synchronize_session=False
    )
    for resource in db.query(Resource).filter_by(network_address=host).all():
        AssignedResource.create(db, moldable_id=moldable.id, resource_id=resource.id)
    db.commit()
    return job_id


def write_tranches(store, host, tranches):
    store.save_measures({host: tranches}, {})


# Admission of the jobs: assign=energy_budget

ASSIGN = ["assign=energy_budget"]


def write_budgets(oar_conf, monday_j, week_j=500000000):
    calendar = dict(
        CALENDAR,
        quotas_monday={"*,*,*,*": [-1, -1, -1, monday_j]},
        quotas_week={"*,*,*,*": [-1, -1, -1, week_j]},
    )
    with open(oar_conf["QUOTAS_CONF_FILE"], "w") as quotas_file:
        json.dump(calendar, quotas_file)


def submit(db, hours):
    return insert_job(
        db, res=[(hours * 3600, [("network_address=1", "")])], types=ASSIGN
    )


def gantt_start(db, job_id):
    moldable = db.query(MoldableJobDescription).filter_by(job_id=job_id).one()
    gantt = db.query(GanttJobsPrediction).filter_by(moldable_id=moldable.id).one()
    return gantt.start_time


def state(db, job_id):
    return db.query(Job).filter(Job.id == job_id).one().state


def test_budget_of_the_current_window(db, oar_conf, store):
    """No job: both hosts are free (150 W each), 10 hours used, 14 to come."""
    meta_schedule(db, oar_conf)

    assert store.get_budget() == {
        "quotas_monday@{}".format(MONDAY): {
            "used_j": 2 * 150 * 10 * 3600,
            "committed_j": 2 * 150 * 14 * 3600,
            "reclaimable_j": 0,
            "budget_j": 100000000,
            "begin": MONDAY,
            "end": MONDAY + 86400,
        }
    }
    assert store.budget_updated_at() == NOW


def test_budget_after_a_queue_group_counts_its_jobs(db, oar_conf, store):
    """The admin job is placed now on node-1 for one hour; the call before the
    default queue sees it in the Gantt (400 W instead of 150 W for one hour)."""
    insert_job(db, res=[(3600, [("network_address=1", "")])], queue_name="admin")

    meta_schedule(db, oar_conf)

    monday = store.get_budget()["quotas_monday@{}".format(MONDAY)]
    assert monday["committed_j"] == 2 * 150 * 14 * 3600 + (400 - 150) * 3600


def test_budget_of_the_next_windows_until_the_end_of_the_gantt(db, oar_conf, store):
    """A job of 20 hours ends on Tuesday: the Tuesday window is written too."""
    insert_job(db, res=[(20 * 3600, [("network_address=1", "")])], queue_name="admin")

    meta_schedule(db, oar_conf)

    assert sorted(store.get_budget()) == [
        "quotas_monday@{}".format(MONDAY),
        "quotas_week@{}".format(MONDAY + 86400),
    ]


def test_budget_counts_a_job_being_launched(db, oar_conf, store):
    """toLaunch, as Launching, Suspended...: the job has its resources (OAR
    counts it as a current job in gantt_init_with_running_jobs)."""
    insert_job_on(db, "node-1", "toLaunch", start_time=NOW)

    meta_schedule(db, oar_conf)

    monday = store.get_budget()["quotas_monday@{}".format(MONDAY)]
    assert monday["committed_j"] == 2 * 150 * 14 * 3600 + (400 - 150) * 3600


def test_running_besteffort_job_is_reclaimable(db, oar_conf, store):
    """besteffort is a job type in OAR, whatever the queue."""
    insert_job_on(db, "node-1", "Running", start_time=NOW - 600, types=["besteffort"])

    meta_schedule(db, oar_conf)

    monday = store.get_budget()["quotas_monday@{}".format(MONDAY)]
    assert monday["reclaimable_j"] == (400 - 150) * 3000


def test_measured_tranches_of_a_running_job(db, oar_conf, store):
    job_id = insert_job_on(db, "node-1", "Running", start_time=NOW - 1200)
    write_tranches(
        store,
        "node-1",
        [Tranche(NOW - 1200, NOW - 600, 240000), Tranche(NOW - 600, NOW, 250000)],
    )

    meta_schedule(db, oar_conf)

    assert store.get_job_energy(job_id) == JobEnergyMeasured(490000, NOW)
    assert store.job_tranches(job_id, 0, NOW) == [
        JobTranche("node-1", NOW - 1200, NOW - 600, 240000),
        JobTranche("node-1", NOW - 600, NOW, 250000),
    ]


def test_last_tranches_of_a_finished_job(db, oar_conf, store):
    """The job ended before its last tranche was measured."""
    job_id = insert_job_on(
        db, "node-1", "Terminated", start_time=NOW - 3000, stop_time=NOW - 1800
    )
    store.save_job_energy(job_id, [], 100000, NOW - 2400)
    write_tranches(store, "node-1", [Tranche(NOW - 2400, NOW - 1800, 200000)])

    meta_schedule(db, oar_conf)

    assert store.get_job_energy(job_id) == JobEnergyMeasured(300000, NOW - 1800)


def test_without_redis_the_scheduling_goes_on(db, oar_conf, monkeypatch):
    """Accounting only (no assign type): an error in the log, the jobs are
    still launched."""
    server = fakeredis.FakeServer()
    server.connected = False
    down = EnergyStore(fakeredis.FakeRedis(server=server, decode_responses=True))
    monkeypatch.setattr(settings, "connect", lambda config: down)
    errors = []
    monkeypatch.setattr(cycle.logger, "error", errors.append)
    insert_job(db, res=[(60, [("resource_id=1", "")])])

    meta_schedule(db, oar_conf)

    assert [job.state for job in db.query(Job).all()] == ["toLaunch"]
    assert errors


def test_without_energy_in_the_quotas_nothing_is_written(db, oar_conf, store):
    oar_conf["QUOTAS"] = "no"

    meta_schedule(db, oar_conf)

    assert store.redis.keys() == []



def test_job_fitting_in_the_budget_is_launched(db, oar_conf, store):
    write_budgets(oar_conf, 30000000)
    job_id = submit(db, 1)  # 1.44 MJ

    meta_schedule(db, oar_conf)

    assert state(db, job_id) == "toLaunch"


def test_job_not_fitting_is_placed_after_the_window(db, oar_conf, store):
    write_budgets(oar_conf, 30000000)
    job_id = submit(db, 3)  # 4.32 MJ

    meta_schedule(db, oar_conf)

    assert state(db, job_id) == "Waiting"
    assert gantt_start(db, job_id) == MONDAY + 86400


def test_jobs_accepted_earlier_in_the_scheduling_count(db, oar_conf, store):
    """The first job (2.88 MJ) leaves 2.28 MJ: the second one waits Tuesday."""
    write_budgets(oar_conf, 30000000)
    first = submit(db, 2)
    second = submit(db, 2)

    meta_schedule(db, oar_conf)

    assert state(db, first) == "toLaunch"
    assert state(db, second) == "Waiting"
    assert gantt_start(db, second) == MONDAY + 86400


def test_job_refused_in_every_window_is_not_placed(db, oar_conf, store):
    """Up to QUOTAS_WINDOW_TIME_LIMIT; checked again at the next scheduling."""
    write_budgets(oar_conf, 30000000, week_j=1000000)
    job_id = submit(db, 3)

    meta_schedule(db, oar_conf)

    assert state(db, job_id) == "Waiting"
    assert db.query(GanttJobsPrediction).count() == 0


def test_without_redis_no_job_is_launched(db, oar_conf, monkeypatch):
    server = fakeredis.FakeServer()
    server.connected = False
    down = EnergyStore(fakeredis.FakeRedis(server=server, decode_responses=True))
    monkeypatch.setattr(settings, "connect", lambda config: down)
    job_id = submit(db, 1)

    meta_schedule(db, oar_conf)

    assert state(db, job_id) == "Waiting"


def test_without_energy_in_the_quotas_the_job_is_placed_as_usual(db, oar_conf, store):
    oar_conf["QUOTAS"] = "no"
    job_id = submit(db, 1)

    meta_schedule(db, oar_conf)

    assert state(db, job_id) == "toLaunch"
