import fakeredis

import src.energy_budget.settings as settings
from oar.lib.configuration import Configuration


def write_oar_conf(tmp_path):
    oar_conf = tmp_path / "oar.conf"
    oar_conf.write_text(
        'ENERGY_BUDGET_REDIS_HOSTNAME="redis.example"\n'
        'ENERGY_BUDGET_REDIS_PORT="6380"\n'
        'ENERGY_BUDGET_REDIS_PREFIX="sim:energy:"\n'
        'ENERGY_BUDGET_RETENTION="86400"\n'
        'ENERGY_BUDGET_TRIM="yes"\n'
    )
    return str(oar_conf)


def test_energy_budget_default_settings():
    config = settings.load_config(Configuration())

    assert config["ENERGY_BUDGET_REDIS_HOSTNAME"] == "localhost"
    assert int(config["ENERGY_BUDGET_REDIS_PORT"]) == 6379
    assert config["ENERGY_BUDGET_REDIS_PREFIX"] == "oar:energy:"
    assert settings.retention(config) == 604800
    assert not settings.trim_enabled(config)


def test_energy_budget_settings_from_oar_conf(tmp_path, monkeypatch):
    """Without config, the settings are read from oar.conf (OARCONFFILE)."""
    monkeypatch.setenv("OARCONFFILE", write_oar_conf(tmp_path))

    config = settings.load_config()

    assert config["ENERGY_BUDGET_REDIS_HOSTNAME"] == "redis.example"
    assert int(config["ENERGY_BUDGET_REDIS_PORT"]) == 6380
    assert config["ENERGY_BUDGET_REDIS_PREFIX"] == "sim:energy:"
    assert settings.retention(config) == 86400
    assert settings.trim_enabled(config)


def test_energy_budget_connect(tmp_path, monkeypatch):
    redis_arguments = {}

    def fake_redis(**kwargs):
        redis_arguments.update(kwargs)
        return fakeredis.FakeRedis(decode_responses=True)

    monkeypatch.setattr(settings.redis, "Redis", fake_redis)
    config = Configuration()
    config.load_file(write_oar_conf(tmp_path))

    store = settings.connect(settings.load_config(config))
    store.add_probe("node-1", 1000, 2500)

    assert redis_arguments == {
        "host": "redis.example",
        "port": 6380,
        "decode_responses": True,
    }
    assert store.redis.exists("sim:energy:probe:in")


def test_energy_budget_default_host_powers():
    config = settings.load_config(Configuration())

    powers = settings.load_host_powers(config)

    assert powers["node-1"] == settings.HostPower(150, 400)


def test_energy_budget_host_powers_from_file(tmp_path):
    power_file = tmp_path / "powers.json"
    power_file.write_text(
        '{"node-1": {"idle": 120, "max": 350}, "node-2": {"max": 500}}'
    )
    config = settings.load_config(Configuration())
    config["ENERGY_BUDGET_POWER_FILE"] = str(power_file)

    powers = settings.load_host_powers(config)

    assert powers["node-1"] == settings.HostPower(120, 350)
    assert powers["node-2"] == settings.HostPower(150, 500)
    assert powers["node-3"] == settings.HostPower(150, 400)


def test_energy_budget_host_powers_file_read_again(tmp_path):
    """The file is read at each call (each cycle of kao): no reload needed."""
    power_file = tmp_path / "powers.json"
    power_file.write_text('{"node-1": {"idle": 120, "max": 350}}')
    config = settings.load_config(Configuration())
    config["ENERGY_BUDGET_POWER_FILE"] = str(power_file)
    settings.load_host_powers(config)

    power_file.write_text('{"node-1": {"idle": 100, "max": 300}}')

    assert settings.load_host_powers(config)["node-1"] == settings.HostPower(100, 300)


def test_energy_budget_host_powers_bad_file(tmp_path):
    power_file = tmp_path / "powers.json"
    power_file.write_text('{"node-1": ')
    config = settings.load_config(Configuration())
    config["ENERGY_BUDGET_POWER_FILE"] = str(power_file)

    powers = settings.load_host_powers(config)

    assert powers["node-1"] == settings.HostPower(150, 400)
