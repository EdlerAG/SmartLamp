"""Після збірки шукає пари старий + новий драйвер ESP-IDF. З такою парою лампа падає ще до setup(), і код цього не покаже."""
import subprocess
import sys

PAIRS = {
    "RMT": ({"rmt_driver_install"}, {"rmt_new_tx_channel", "rmt_new_rx_channel"}),
    "I2S": ({"i2s_driver_install"}, {"i2s_new_channel"}),
    "ADC": ({"adc1_config_width", "adc1_get_raw"}, {"adc_oneshot_new_unit", "adc_continuous_new_handle"}),
    "датчик температури": ({"temp_sensor_start"}, {"temperature_sensor_install"}),
}


def conflicts(symbols: set[str]) -> list[str]:
    return [name for name, (old, new) in PAIRS.items() if old & symbols and new & symbols]


def symbols(nm: str, elf: str) -> set[str]:
    out = subprocess.run([nm, "--defined-only", elf], capture_output=True, text=True, check=True).stdout
    return {line.split()[-1] for line in out.splitlines() if line.strip()}


def _after_link(target, source, env):
    found = conflicts(symbols(env.subst("$CC").replace("gcc", "nm"), str(target[0])))
    if found:
        sys.stderr.write(f"Старий і новий драйвер разом: {', '.join(found)}. Така прошивка не запуститься.\n")
        env.Exit(1)


if "Import" in globals():
    Import("env")  # noqa: F821
    env.AddPostAction("$BUILD_DIR/${PROGNAME}.elf", _after_link)  # noqa: F821
