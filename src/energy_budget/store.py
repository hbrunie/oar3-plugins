"""Access to the energy budget data kept in Redis.

Each key has a single writer:

- probe adapter (site specific, or the simulator):
    probe:in               stream of measures: host, t, joules
- subscriber:
    host:<host>:last       hash, last measure used: t, joules
    host:<host>:energy     sorted set of measured tranches, score = t_end
- kao (energy budget plugin):
    job:<id>:measured      hash, measured energy of the job: measured_j,
                           t_measured_until
    job:<id>:energy        sorted set of the parts of measured tranches given
                           to the job, member "<host>:<t_begin>:<t_end>:<joules>"
    jobs                   sorted set of job ids, score = t_measured_until
    budget                 hash, state of the budget windows at the last cycle
    budget:updated_at      date of that state

A tranche is the energy measured on a host (or given to a job) in
]t_begin, t_end], between two measures, stored as the member
"<t_begin>:<t_end>:<joules>". Nothing estimated is stored: kao estimates the
intervals without measure at each cycle."""

import json
from collections import namedtuple

import redis

SUBSCRIBER_GROUP = "subscriber"

Probe = namedtuple("Probe", ["entry_id", "host", "t", "joules"])
LastProbe = namedtuple("LastProbe", ["t", "joules"])
Tranche = namedtuple("Tranche", ["t_begin", "t_end", "joules"])
JobTranche = namedtuple("JobTranche", ["host", "t_begin", "t_end", "joules"])
JobEnergyMeasured = namedtuple("JobEnergyMeasured", ["measured_j", "t_measured_until"])


def to_number(text):
    """Redis gives back strings: "20" -> 20, "12.5" -> 12.5"""
    value = float(text)
    return int(value) if value.is_integer() else value


def tranche_to_member(tranche):
    return "{}:{}:{}".format(tranche.t_begin, tranche.t_end, tranche.joules)


def member_to_tranche(member):
    t_begin, t_end, joules = member.split(":")
    return Tranche(to_number(t_begin), to_number(t_end), to_number(joules))


def job_tranche_to_member(job_tranche):
    """With the host: two hosts measured at the same dates give two members."""
    return "{}:{}".format(job_tranche.host, tranche_to_member(job_tranche))


def member_to_job_tranche(member):
    host, t_begin, t_end, joules = member.rsplit(":", 3)
    return JobTranche(host, to_number(t_begin), to_number(t_end), to_number(joules))


class EnergyStore(object):
    def __init__(self, client, prefix="oar:energy:"):
        self.redis = client
        self.prefix = prefix
        self.subscriber_group_ready = False

    def key(self, *parts):
        return self.prefix + ":".join(str(part) for part in parts)

    # Probes: written by the probe adapter, read by the subscriber

    def add_probe(self, host, t, joules):
        """Add one measure: joules consumed by the host since the probe started."""
        return self.redis.xadd(
            self.key("probe", "in"), {"host": host, "t": t, "joules": joules}
        )

    def read_probes(self, consumer, count=1000, block=None, pending=False):
        """New measures for the subscriber, not yet read by its group.

        pending: the measures already read by this consumer but not acknowledged
                 (the subscriber stopped before ack_probes), to read at start
        """
        self.create_subscriber_group()
        answer = self.redis.xreadgroup(
            SUBSCRIBER_GROUP,
            consumer,
            {self.key("probe", "in"): "0" if pending else ">"},
            count=count,
            block=block,
        )
        probes = []
        for _stream, entries in answer:
            for entry_id, fields in entries:
                probes.append(
                    Probe(
                        entry_id,
                        fields["host"],
                        to_number(fields["t"]),
                        to_number(fields["joules"]),
                    )
                )
        return probes

    def ack_probes(self, probes):
        """Mark measures as processed by the subscriber."""
        if probes:
            self.redis.xack(
                self.key("probe", "in"),
                SUBSCRIBER_GROUP,
                *[probe.entry_id for probe in probes],
            )

    def create_subscriber_group(self):
        if self.subscriber_group_ready:
            return
        try:
            self.redis.xgroup_create(
                self.key("probe", "in"), SUBSCRIBER_GROUP, id="0", mkstream=True
            )
        except redis.exceptions.ResponseError as error:
            if "BUSYGROUP" not in str(error):  # the group already exists
                raise
        self.subscriber_group_ready = True

    # Hosts: written by the subscriber

    def get_last_probe(self, host):
        fields = self.redis.hgetall(self.key("host", host, "last"))
        if not fields:
            return None
        return LastProbe(to_number(fields["t"]), to_number(fields["joules"]))

    def save_measures(self, tranches, last_probes):
        """Write the measures read by the subscriber at once (MULTI/EXEC).

        tranches:    {host: [Tranche, ...]}, the new measured tranches of each host
        last_probes: {host: LastProbe}, the last measure used for each host
        """
        pipe = self.redis.pipeline(transaction=True)
        for host, host_tranches in tranches.items():
            if host_tranches:
                pipe.zadd(
                    self.key("host", host, "energy"),
                    {
                        tranche_to_member(tranche): tranche.t_end
                        for tranche in host_tranches
                    },
                )
        for host, last_probe in last_probes.items():
            pipe.hset(self.key("host", host, "last"), mapping=last_probe._asdict())
        pipe.execute()

    def host_tranches(self, host, t_from, t_to):
        """Measured tranches of a host that overlap ]t_from, t_to]"""
        return self.tranches(self.key("host", host, "energy"), t_from, t_to)

    # Jobs and budget: written by kao

    def save_job_energy(self, job_id, tranches, measured_j, t_measured_until):
        """Add the new measured tranches of a job and save its energy at once.

        Kept for the finished jobs too, until trim_jobs.

        tranches:         [JobTranche, ...], the parts of the host tranches given
                          to the job since the last call
        measured_j:       energy of the job measured so far
        t_measured_until: the energy of the job is measured up to this date
                          (final once it reaches the end of the job)
        """
        pipe = self.redis.pipeline(transaction=True)
        if tranches:
            pipe.zadd(
                self.key("job", job_id, "energy"),
                {job_tranche_to_member(part): part.t_end for part in tranches},
            )
        pipe.hset(
            self.key("job", job_id, "measured"),
            mapping={"measured_j": measured_j, "t_measured_until": t_measured_until},
        )
        pipe.zadd(self.key("jobs"), {job_id: t_measured_until})
        pipe.execute()

    def get_job_energy(self, job_id):
        fields = self.redis.hgetall(self.key("job", job_id, "measured"))
        if not fields:
            return None
        return JobEnergyMeasured(
            to_number(fields["measured_j"]), to_number(fields["t_measured_until"])
        )

    def job_tranches(self, job_id, t_from, t_to):
        """Tranches of a job that overlap ]t_from, t_to]"""
        return self.tranches(
            self.key("job", job_id, "energy"), t_from, t_to, member_to_job_tranche
        )

    def save_budget(self, entries, now):
        """Replace the state of the budget windows.

        entries: {"<rules set>@<window begin>": {"used_j": ..., "budget_j": ..., ...}}
        """
        pipe = self.redis.pipeline(transaction=True)
        pipe.delete(self.key("budget"))
        if entries:
            pipe.hset(
                self.key("budget"),
                mapping={field: json.dumps(value) for field, value in entries.items()},
            )
        pipe.set(self.key("budget", "updated_at"), now)
        pipe.execute()

    def get_budget(self):
        fields = self.redis.hgetall(self.key("budget"))
        return {field: json.loads(value) for field, value in fields.items()}

    def budget_updated_at(self):
        value = self.redis.get(self.key("budget", "updated_at"))
        return to_number(value) if value is not None else None

    # Cleanup: the subscriber cleans its keys, kao cleans the keys of the jobs

    def trim_subscriber_data(self, before):
        """Remove the measures and host tranches older than before."""
        self.trim_stream(self.key("probe", "in"), before)
        for key in self.redis.scan_iter(match=self.key("host", "*", "energy")):
            self.redis.zremrangebyscore(key, "-inf", "({}".format(before))

    def trim_jobs(self, before):
        """Remove the jobs whose energy is measured only before the date."""
        old_job_ids = self.redis.zrangebyscore(
            self.key("jobs"), "-inf", "({}".format(before)
        )
        if not old_job_ids:
            return
        pipe = self.redis.pipeline(transaction=True)
        for job_id in old_job_ids:
            pipe.delete(
                self.key("job", job_id, "measured"), self.key("job", job_id, "energy")
            )
        pipe.zrem(self.key("jobs"), *old_job_ids)
        pipe.execute()

    # Helpers

    def tranches(self, key, t_from, t_to, from_member=member_to_tranche):
        members = self.redis.zrangebyscore(key, "({}".format(t_from), "+inf")
        tranches = [from_member(member) for member in members]
        return [tranche for tranche in tranches if tranche.t_begin < t_to]

    def trim_stream(self, key, before):
        """Remove the entries whose date t is older than before.

        The entries are in arrival order, the dates t are expected to grow
        with them: the first entry with t >= before and all the next ones
        are kept. The ids come from the Redis clock, so they cannot be
        compared with before.
        """
        start = "-"
        while True:
            entries = self.redis.xrange(key, min=start, count=1000)
            if not entries:
                # every entry is old: empty the stream but keep it (and its
                # consumer group)
                self.redis.xtrim(key, maxlen=0, approximate=False)
                return
            for entry_id, fields in entries:
                if to_number(fields["t"]) >= before:
                    self.redis.xtrim(key, minid=entry_id, approximate=False)
                    return
            start = "({}".format(entries[-1][0])
