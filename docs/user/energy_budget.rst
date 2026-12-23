Energy budget for OAR
=====================

The energy budget plugin limits the energy used by the whole platform during
time windows. The budget is given in the temporal quotas of OAR, for example 800
kWh on working days from 08:00 to 19:00, and the scheduler only starts a job if
its energy fits in what is left.

It works in two parts:

-  **accounting**: the energy measured on the hosts is given to the jobs, and
   the state of each budget window (energy used, energy to come) is kept up to
   date at each scheduling;
-  **admission**: a job is only placed where its energy fits in the budget of
   the window where it starts. Otherwise it is placed after that window, and
   checked again at each scheduling.

How it works
------------

::

    your probes / simulator
           │  energy counter of each host
           ▼
    probe adapter (yours) ──► Redis  probe:in
                                      │
                                      ▼
                            energy subscriber (oar-energy-subscriber)
                                      │  energy of each host between two measures
                                      ▼
                             Redis  host:<host>:energy
                                      │
    OAR scheduler (kao), at each scheduling:
      1. before each queue: gives the measured energy to the jobs and writes the
         state of the budget windows in Redis (budget)
      2. for each job: places it only if its energy fits in the budget

-  The **probe adapter** is the only part to write: it reads your measures (real
   probes, simulator...) and writes them in Redis. An example is given below.
-  The **subscriber** is a small daemon given with the plugin. It turns the
   counters into energy per time interval.
-  Inside OAR, the plugin is called at each scheduling. Nothing else is needed.

What is a budget window
~~~~~~~~~~~~~~~~~~~~~~~

A window is one entry of the calendar of the temporal quotas, with its own
budget. In the example below, Monday to Friday 08:00-19:00 is one window per day
with 800 kWh, the night is another one. The energy not used in a window is not
carried over to the next one.

Energy of the platform
~~~~~~~~~~~~~~~~~~~~~~

The budget is for the **whole platform**, idle hosts included.

-  Measured energy is used whenever there is a measure.
-  Where there is no measure yet (after the last measure of a host, or for the
   future), the energy is estimated:

   -  a host which is up (``Alive``) uses ``P_idle`` when free, ``P_max`` when
      busy (in proportion of its busy cores);
   -  a host which is off or dead uses nothing;
   -  a job uses ``P_max`` of its part of each host, for its walltime.

-  ``P_idle`` and ``P_max`` have default values (150 W and 400 W), and can be
   given for each host in a JSON file.

A job counts from its start to ``start + walltime``. Energy unit: Joule.

What happens when...
~~~~~~~~~~~~~~~~~~~~

+--------------------------------------+--------------------------------------+
| Case                                 | Behaviour                            |
+======================================+======================================+
| a job fits in the budget             | placed and started as usual          |
+--------------------------------------+--------------------------------------+
| a job does not fit in the window     | placed from the end of that window   |
| where it would start                 | (in the next window where it fits),  |
|                                      | checked again at each scheduling     |
+--------------------------------------+--------------------------------------+
| a job fits in no window up to        | not placed for now, checked again at |
| ``QUOTAS_WINDOW_TIME_LIMIT``         | each scheduling                      |
+--------------------------------------+--------------------------------------+
| Redis does not answer                | **no new job is started** (running   |
|                                      | jobs go on); error in the OAR log    |
+--------------------------------------+--------------------------------------+
| besteffort jobs                      | as usual in OAR: they are killed     |
|                                      | when a job needs their resources;    |
|                                      | their energy is not counted for the  |
|                                      | other jobs; they go through the      |
|                                      | budget too                           |
+--------------------------------------+--------------------------------------+
| no temporal quotas with energy       | the plugin does nothing, jobs are    |
|                                      | scheduled as usual                   |
+--------------------------------------+--------------------------------------+

Current limits: a job is checked against the window where it starts only (not
the next windows it goes over); one OAR resource is counted as one core.

Admission policies
------------------

The policy decides how much energy a new job can still use in its window. Two
policies are given; **"all the remaining energy"** is used by default.

**1. All the remaining energy** (default)

::

   available = budget − used − committed

-  ``used``: energy already used in the window (measured, estimated where there
   is no measure);
-  ``committed``: energy the platform will use until the end of the window: idle
   consumption of the hosts that are up, running jobs, jobs already placed.

**2. Average power**

The budget is spread evenly over the window: after a quarter of the window, a
quarter of the budget is allowed. What was allowed and not used can be spent,
minus the energy of the jobs already placed.

::

   available = budget × (now − begin) / (end − begin) − used − energy of the placed jobs

Big jobs wait until enough energy has been saved; a window not begun gives
nothing yet.

Example: window of 10 h, 800 kWh. After 2 h, 120 kWh used, 400 kWh committed, no
job running. A job of 50 kWh:

+-------------------------+-------------------------+-------------------------+
| Policy                  | Available               | Job                     |
+=========================+=========================+=========================+
| all the remaining       | 800 − 120 − 400 = 280   | started                 |
| energy                  | kWh                     |                         |
+-------------------------+-------------------------+-------------------------+
| average power           | 800 × 2/10 − 120 = 40   | waits; one hour later   |
|                         | kWh                     | (190 kWh used): 800 ×   |
|                         |                         | 3/10 − 190 = 50 kWh,    |
|                         |                         | started                 |
+-------------------------+-------------------------+-------------------------+

Changing the policy
~~~~~~~~~~~~~~~~~~~

In ``src/energy_budget/admission.py``, change the line:

.. code:: python

   POLICY = policies.remaining_energy

to:

.. code:: python

   POLICY = policies.average_power_energy

then reinstall the plugin (see Installation).

Adding a policy
~~~~~~~~~~~~~~~

Write a function in ``src/energy_budget/policies.py`` with the same parameters
as the two others, which returns the energy (in Joule) a new job can still use:

.. code:: python

   def half_of_the_remaining_energy(window, now, used_j, loads, host_cores, powers, alive_hosts):
       """Keep half of what is left for later."""
       return remaining_energy(window, now, used_j, loads, host_cores, powers, alive_hosts) / 2

The parameters are described at the top of ``policies.py``: the window
(``window.begin``, ``window.end``, ``window.budget_j``), the date, the energy
already used, what is already placed, the cores and powers of the hosts, the
hosts that are up. Then use it in ``admission.py``:
``POLICY = policies.half_of_the_remaining_energy``.

Installation
------------

What is needed
~~~~~~~~~~~~~~

-  OAR 3 from the ``EnergyAware`` branch;
-  a Redis server;
-  the branch ``EnergyAware`` of oar3-plugins.

1. Install the plugin
~~~~~~~~~~~~~~~~~~~~~

.. code:: bash

   cd oar3-plugins
   nix develop # or pip intall -e .

If you install with the `pip install -e .` you don't need to reinstall. Same if you use `nix develop .` because in devShell hook the script does `uv pip install [...] -e .`.

Otherwise without the pip editable option enabled, after any change in the plugin (for example the policy), install it again (quit
and run ``nix develop`` again).

2. Settings in ``oar.conf``
~~~~~~~~~~~~~~~~~~~~~~~~~~~

.. code:: bash

   # energy budget plugin, called by the scheduler
   EXTRA_METASCHED="energy_budget"

   # temporal quotas: the budgets are in the quotas file
   QUOTAS="yes"
   QUOTAS_CONF_FILE="/etc/oar/quotas_conf.json"

   # Redis
   ENERGY_BUDGET_REDIS_HOSTNAME="localhost"
   ENERGY_BUDGET_REDIS_PORT="6379"
   ENERGY_BUDGET_REDIS_PREFIX="oar:energy:"

   # powers used for the estimations (Watt)
   ENERGY_BUDGET_POWER_IDLE="150"
   ENERGY_BUDGET_POWER_MAX="400"
   # JSON file with the power of some hosts (optional)
   ENERGY_BUDGET_POWER_FILE="/etc/oar/energy_powers.json"

   # keep all the measures ("no"), or remove those older than the retention ("yes")
   ENERGY_BUDGET_TRIM="no"
   ENERGY_BUDGET_RETENTION="604800"

Powers of some hosts (``ENERGY_BUDGET_POWER_FILE``), the others use the default
values; the file is read again at each scheduling:

.. code:: json

   {"node-1": {"idle": 120, "max": 350}, "node-2": {"max": 500}}

3. The budgets: temporal quotas
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The budget of a window is the 4th value of the rule ``"*,*,*,*"`` (whole
platform), in Joule. The three first values are the usual quotas (``-1``: no
limit). Example (``QUOTAS_CONF_FILE``), 800 kWh on working days, 200 kWh at
night and 1500 kWh for the week-end:

.. code:: json

   {
     "periodical": [
       ["08:00-19:00 mon-fri * *", "quotas_workday", "workdays"],
       ["19:00-00:00 mon-fri * *", "quotas_night", "night"],
       ["00:00-08:00 mon-fri * *", "quotas_night", "night"],
       ["* sat-sun * *", "quotas_weekend", "weekend"]
     ],
     "quotas_workday": {"*,*,*,*": [-1, -1, -1, 2880000000]},
     "quotas_night": {"*,*,*,*": [-1, -1, -1, 720000000]},
     "quotas_weekend": {"*,*,*,*": [-1, -1, -1, 5400000000]}
   }

4. Enable the admission rule
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The rule makes every job go through the energy budget. It is installed with OAR,
disabled (its name starts with ``OFF_``). To enable it (rules in files, the
default of OAR 3), remove ``OFF_`` from its name:

.. code:: bash

   mv /etc/oar/admission_rules.d/OFF_17_energy_budget.py \
      /etc/oar/admission_rules.d/17_energy_budget.py

It must stay after ``15_check_types.py``, which refuses the ``assign`` type when
a user gives it.

5. Start Redis and the subscriber
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

.. code:: bash

   redis-server &                          # if it is not already a service
   OARCONFFILE=/etc/oar/oar.conf oar-energy-subscriber

As a service (systemd), for example
``/etc/systemd/system/oar-energy-subscriber.service``:

.. code:: ini

   [Unit]
   Description=OAR energy budget: probe subscriber
   After=redis.service

   [Service]
   Environment=OARCONFFILE=/etc/oar/oar.conf
   ExecStart=/usr/local/bin/oar-energy-subscriber
   Restart=always
   User=oar

   [Install]
   WantedBy=multi-user.target

6. Send the measures (probe adapter)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

See next section. Once measures arrive, everything else is automatic.

7. Check
~~~~~~~~

.. code:: bash

   # state of the budget windows, written at each scheduling
   redis-cli HGETALL oar:energy:budget
   redis-cli GET oar:energy:budget:updated_at

   # measured energy of job 42
   redis-cli HGETALL oar:energy:job:42:measured

In the OAR log (``oar.kamelot``), the lines starting with ``Energy budget:`` say
why a job was not placed.

Probe side: the adapter
-----------------------

The adapter sends, for each host, the **total energy consumed since the probe
started** (a counter in Joule), with the date of the measure:

+------------+----------------------------------------------------------------+
| Field      | Value                                                          |
+============+================================================================+
| ``host``   | name of the host, as ``network_address`` in the OAR resources  |
|            | (``oarnodes``)                                                 |
+------------+----------------------------------------------------------------+
| ``t``      | date of the measure, in seconds (epoch), the clock of the      |
|            | measures (or of the simulator)                                 |
+------------+----------------------------------------------------------------+
| ``joules`` | energy consumed by the host since the probe started            |
+------------+----------------------------------------------------------------+

-  There is no expected period: send the measures when you have them.
-  If a counter goes back (reboot of the host or of the probe), the subscriber
   starts again from the new value; the missing interval is estimated.
-  A measure older than the last one of the same host is ignored.

Example in Python (needs the ``redis`` package only):

.. code:: python

   import redis

   PREFIX = "oar:energy:"


   def push_probe_results(client, results):
       """Write probe results in Redis.

       results: list of (host, t, joules)
         host:   host name, as network_address in the OAR resources
         t:      date of the measure (epoch seconds)
         joules: energy consumed by the host since the probe started
       """
       pipe = client.pipeline()
       for host, t, joules in results:
           pipe.xadd(PREFIX + "probe:in", {"host": host, "t": t, "joules": joules})
       pipe.execute()


   client = redis.Redis(host="localhost", port=6379, decode_responses=True)

   # for example, after each step of the simulation:
   push_probe_results(client, [("node-1", 1797000000, 2500), ("node-2", 1797000000, 1800)])
   push_probe_results(client, [("node-1", 1797000020, 5100), ("node-2", 1797000020, 3500)])

With these two calls, the subscriber records 2600 J for ``node-1`` and 1700 J
for ``node-2`` between 1797000000 and 1797000020 (the first measure of each host
is only a starting point).

If your source gives the energy of each interval instead of a counter, add the
values of each host before sending them.

The same with ``redis-cli``, to try by hand:

.. code:: bash

   redis-cli XADD oar:energy:probe:in '*' host node-1 t 1797000000 joules 2500
   redis-cli XADD oar:energy:probe:in '*' host node-1 t 1797000020 joules 5100
   redis-cli ZRANGE oar:energy:host:node-1:energy 0 -1

Data in Redis
-------------

All keys start with the prefix (``oar:energy:`` by default). Each key is written
by one program only.

.. list-table::
   :header-rows: 1
   :widths: 25 18 57

   * - Key
     - Written by
     - Content
   * - ``probe:in``
     - probe adapter
     - the measures as sent (stream)
   * - ``host:<host>:last``
     - subscriber
     - last measure used for the host
   * - ``host:<host>:energy``
     - subscriber
     - energy of the host between two measures: members ``"<t_begin>:<t_end>:<joules>"``
   * - ``job:<id>:measured``
     - scheduler
     - measured energy of the job: ``measured_j``, up to the date ``t_measured_until`` (final once it reaches the end of the job)
   * - ``job:<id>:energy``
     - scheduler
     - the parts of the host measures given to the job: ``"<host>:<t_begin>:<t_end>:<joules>"``
   * - ``jobs``
     - scheduler
     - ids of the jobs with an energy
   * - ``budget``
     - scheduler
     - state of each budget window: ``"<rules>@<window begin>"`` → ``{used_j, committed_j, reclaimable_j, budget_j, begin, end}``
   * - ``budget:updated_at``
     - scheduler
     - date of the scheduling which wrote ``budget``

In ``budget``: ``used_j`` is the energy used from the beginning of the window to
``budget:updated_at``, ``committed_j`` the energy to come until the end of the
window, ``reclaimable_j`` the part of it that killing the running besteffort
jobs would save. The energy of the finished jobs is kept (unless
``ENERGY_BUDGET_TRIM="yes"``).
