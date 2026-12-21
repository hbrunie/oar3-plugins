from src.energy_budget.accounting import JobLoad, Window
from src.energy_budget.policies import average_power_energy, remaining_energy
from src.energy_budget.settings import HostPower

# 1 MJ for 1000 s: 1000 W on average
WINDOW = Window("quotas_workday", 1000, 2000, 1000000)
HOSTS = ("node-1", "node-2", "node-3")
HOST_CORES = {host: 32 for host in HOSTS}
POWERS = {host: HostPower(100, 400) for host in HOSTS}
ALIVE = {"node-1", "node-2"}  # node-3 is off

# a job on node-1 from 1400 to 1800
LOADS = [JobLoad(1, 1400, 1800, {"node-1": 32}, False)]


def test_remaining_energy():
    """node-1 busy until 1800 then free, node-2 free, node-3 off."""
    available = remaining_energy(WINDOW, 1500, 300000, LOADS, HOST_CORES, POWERS, ALIVE)

    committed = (400 * 300 + 100 * 200) + 100 * 500
    assert available == 1000000 - 300000 - committed


def test_average_power_energy():
    """Allowed until now: 1000 W x 500 s; the job until its end, not the idle."""
    available = average_power_energy(
        WINDOW, 1500, 300000, LOADS, HOST_CORES, POWERS, ALIVE
    )

    assert available == 1000 * 500 - 300000 - 400 * 300


def test_average_power_energy_grows_with_the_time():
    """A big job refused at the beginning of the window passes later."""
    assert (
        average_power_energy(WINDOW, 1100, 50000, [], HOST_CORES, POWERS, ALIVE)
        == 50000
    )
    assert (
        average_power_energy(WINDOW, 1800, 450000, [], HOST_CORES, POWERS, ALIVE)
        == 350000
    )


def test_average_power_energy_of_a_window_not_begun():
    assert average_power_energy(WINDOW, 900, 0, [], HOST_CORES, POWERS, ALIVE) == 0
