"""Settings of the energy budget, read from oar.conf (keys ENERGY_BUDGET_*).
"""

import json
from collections import defaultdict, namedtuple

import redis

from oar.lib.globals import get_logger, init_config
from src.energy_budget.store import EnergyStore

DEFAULT_CONFIG = {
    "ENERGY_BUDGET_REDIS_HOSTNAME": "localhost",
    "ENERGY_BUDGET_REDIS_PORT": "6379",
    "ENERGY_BUDGET_REDIS_PREFIX": "oar:energy:",
    "ENERGY_BUDGET_RETENTION": 604800, # in seconds, at least the longest period with an energy budget
    "ENERGY_BUDGET_POWER_IDLE": 150,  # in Watt, power of a free host
    "ENERGY_BUDGET_POWER_MAX": 400,  # in Watt, power of a busy host
    "ENERGY_BUDGET_POWER_FILE": "",  # JSON file: {"node-1": {"idle": 120, "max": 350}}
    "ENERGY_BUDGET_TRIM": "no",  # "yes": remove the data older than the retention
}

HostPower = namedtuple("HostPower", ["idle", "max"])


def load_config(config=None):
    if config is None:
        config = init_config()
    config.setdefault_config(DEFAULT_CONFIG)
    return config


def connect(config):
    """Open the energy store described by the configuration."""
    client = redis.Redis(
        host=config["ENERGY_BUDGET_REDIS_HOSTNAME"],
        port=int(config["ENERGY_BUDGET_REDIS_PORT"]),
        decode_responses=True,
    )
    return EnergyStore(client, config["ENERGY_BUDGET_REDIS_PREFIX"])


def retention(config):
    """How long (in seconds) the energy data are kept."""
    return int(config["ENERGY_BUDGET_RETENTION"])


def trim_enabled(config):
    """Remove the data older than the retention ("yes"), or keep everything."""
    return config["ENERGY_BUDGET_TRIM"] == "yes"


def load_host_powers(config):
    """Power of each host: from ENERGY_BUDGET_POWER_FILE, else the defaults.
    """
    default = HostPower(
        int(config["ENERGY_BUDGET_POWER_IDLE"]), int(config["ENERGY_BUDGET_POWER_MAX"])
    )
    powers = defaultdict(lambda: default)

    power_file = config["ENERGY_BUDGET_POWER_FILE"]
    if not power_file:
        return powers
    try:
        with open(power_file) as json_file:
            file_powers = json.load(json_file)
    except (OSError, ValueError) as error:
        get_logger("oar.kamelot").error(
            "Energy budget: power file {} not used, default powers taken: {}".format(
                power_file, error
            )
        )
        return powers

    for host, power in file_powers.items():
        powers[host] = HostPower(
            power.get("idle", default.idle), power.get("max", default.max)
        )
    return powers
