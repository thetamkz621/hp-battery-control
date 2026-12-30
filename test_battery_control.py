"""Tests against a fake sysfs tree. Nothing here touches real hardware."""

import errno
import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True

from batterycontrol import cli, firmware, monitor, safety, sysfs  # noqa: E402

REPO = Path(__file__).resolve().parent
HEALTH, AUTOMATIC, CAPACITY = (values[0] for values in firmware.PROFILES.values())
CHARGE_BATTERY = {"type": "Battery", "status": "Charging", "capacity": "76",
                  "voltage_now": "12515000", "current_now": "1944000",
                  "charge_now": "2303000", "charge_full": "3017000",
                  "charge_full_design": "4590000", "cycle_count": "189"}


class Fake(unittest.TestCase):
    """A fake HP laptop on a kernel with the driver fix."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for target, name, value in ((sysfs, "SYSFS", self.root / "sys"),
                                    (sysfs, "STATE", self.root / "state"),
                                    (sysfs, "PROC", self.root / "proc")):
            self.patch(target, name, value)
        self.release = self.patch(safety, "kernel_release",
                                  mock.Mock(return_value="7.0.0-56-generic"))
        self.boot("boot-1")
        self.signature("7.0.0-56")
        self.battery("BAT0", CHARGE_BATTERY)
        self.supply("AC", {"type": "Mains", "online": "1"})
        self.firmware(AUTOMATIC, [HEALTH, AUTOMATIC, CAPACITY])

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)
        return value

    def files(self, directory, values):
        directory.mkdir(parents=True, exist_ok=True)
        for name, value in values.items():
            (directory / name).write_text(value + "\n")

    def supply(self, name, values):
        self.files(sysfs.SYSFS / "class/power_supply" / name, values)

    battery = supply

    def firmware(self, current, offered):
        self.files(firmware.attributes() / firmware.ATTRIBUTE,
                   {"current_value": current, "possible_values": ";".join(offered)})

    def signature(self, abi):
        self.files(sysfs.PROC, {"version_signature": f"Ubuntu {abi}.56-generic 7.0.14"})

    def boot(self, ident):
        self.files(sysfs.PROC / "sys/kernel/random", {"boot_id": ident})

    def run_cli(self, *argv):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def original(self):
        return sysfs.STATE / "original-profile"


class Monitoring(Fake):
    def test_status_keeps_the_original_keys(self):
        data = cli.status()
        for key in ("ac_online", "status", "capacity_percent", "current_a", "voltage_v",
                    "battery_power_w", "charge_now_mah", "charge_full_mah",
                    "charge_full_design_mah", "charge_now_over_full_percent",
                    "health_percent", "cycle_count", "profile", "battery_health_manager",
                    "fast_charge", "adaptive_optimizer_status", "pending_reboot",
                    "restorable", "write_blocked"):
            self.assertIn(key, data)
        self.assertEqual(data["battery_power_w"], 24.33)
        self.assertEqual(data["health_percent"], 65.7)
        self.assertEqual(data["profile"], "automatic")

    def test_energy_reporting_battery(self):
        shutil.rmtree(sysfs.SYSFS / "class/power_supply/BAT0")
        self.battery("BAT1", {"type": "Battery", "energy_now": "20000000",
                              "energy_full": "40000000", "energy_full_design": "50000000",
                              "power_now": "7000000"})
        data = cli.status()
        self.assertEqual((data["health_percent"], data["battery_power_w"],
                          data["charge_now_over_full_percent"]), (80.0, 7.0, 50.0))
        self.assertIsNone(data["charge_full_mah"])

    def test_missing_and_garbage_values(self):
        directory = sysfs.SYSFS / "class/power_supply/BAT0"
        (directory / "voltage_now").unlink()
        (directory / "current_now").write_text("not a number\n")
        (directory / "charge_full").write_text("0\n")
        (directory / "status").write_bytes(b"\xff\xfe")
        data = cli.status()
        for key in ("voltage_v", "current_a", "battery_power_w", "status",
                    "charge_now_over_full_percent"):
            self.assertIsNone(data[key], key)
        self.assertEqual(self.run_cli("status")[0], 0)

    def test_several_batteries_and_peripherals(self):
        self.battery("BAT1", dict(CHARGE_BATTERY, capacity="10"))
        self.battery("hidpp_battery_0", {"type": "Battery", "scope": "Device"})
        self.battery("BAT2", {"type": "Battery", "present": "0"})
        data = cli.status()
        self.assertEqual([b["name"] for b in data["batteries"]], ["BAT0", "BAT1"])
        self.assertEqual(data["capacity_percent"], 76)

    def test_no_battery_is_a_structured_error(self):
        shutil.rmtree(sysfs.SYSFS / "class/power_supply/BAT0")
        code, out, err = self.run_cli("status", "--json")
        self.assertEqual(code, sysfs.EXIT_UNSUPPORTED)
        self.assertEqual(json.loads(out)["error"]["code"], "unsupported")
        self.assertIn("no battery", err)
        self.assertEqual(self.run_cli("capabilities")[0], 0)

    def test_mains_unknown(self):
        (sysfs.SYSFS / "class/power_supply/AC/online").unlink()
        self.assertIsNone(monitor.mains_online())


class Capabilities(Fake):
    def test_machine_without_hp_firmware(self):
        shutil.rmtree(firmware.attributes())
        data = cli.status()
        self.assertIsNone(data["profile"])
        self.assertEqual(data["available_profiles"], [])
        self.assertFalse(cli.capabilities()["firmware_driver"])
        self.assertEqual(self.run_cli("profile", "health")[0], sysfs.EXIT_UNSUPPORTED)
        self.assertFalse(sysfs.STATE.exists())

    def test_only_offered_profiles_are_available(self):
        self.firmware(AUTOMATIC, [HEALTH, AUTOMATIC])
        self.assertEqual(cli.status()["available_profiles"], ["health", "automatic"])
        self.assertEqual(self.run_cli("profile", "capacity")[0], sysfs.EXIT_UNSUPPORTED)
        self.assertEqual(firmware.current(), AUTOMATIC)

    def test_other_documented_value_strings(self):
        health, automatic, capacity = (v[1] for v in firmware.PROFILES.values())
        self.firmware(automatic, [health, automatic, capacity])
        self.assertEqual(self.run_cli("profile", "health")[0], 0)
        self.assertEqual(firmware.current(), health)
        self.assertEqual(self.run_cli("restore")[0], 0)
        self.assertEqual(firmware.current(), automatic)

    def test_read_only_attribute(self):
        (firmware.attributes() / firmware.ATTRIBUTE / "current_value").chmod(0o444)
        self.assertEqual(cli.status()["available_profiles"], [])
        self.assertEqual(self.run_cli("profile", "health")[0], sysfs.EXIT_UNSUPPORTED)

    def test_bypass_and_limits_are_never_faked(self):
        self.battery("BAT0", {"charge_control_end_threshold": "100"})
        before = self.snapshot()
        for argv in (("bypass", "on"), ("bypass", "off"), ("limit", "80")):
            self.assertEqual(self.run_cli(*argv)[0], sysfs.EXIT_UNSUPPORTED)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(cli.capabilities()["true_bypass"])

    def snapshot(self):
        return {p: p.read_bytes() for p in sysfs.SYSFS.rglob("*") if p.is_file()}


class KernelSafety(Fake):
    UNSAFE = ("7.0.0-44-generic", "7.0.0-31-generic", "7.0.0-56-lowlatency",
              "7.0.0-56-generic-custom", "7.1.0-50-generic", "6.8.0-90-generic",
              "7.0.14", "6.17.4-arch1-1", "")

    def test_unverified_kernels_are_never_written(self):
        for release in self.UNSAFE:
            for password in ("0", "1"):
                with self.subTest(release=release, password=password):
                    self.files(firmware.attributes().parent / "authentication/Setup Password",
                               {"is_enabled": password})
                    self.release.return_value = release
                    with mock.patch.object(os, "write") as write:
                        code, _, err = self.run_cli("profile", "health")
                    self.assertEqual(code, sysfs.EXIT_UNSUPPORTED)
                    self.assertIn("heap overflow", err)
                    write.assert_not_called()
                    self.assertFalse(self.original().exists())
        self.assertTrue(cli.status()["write_blocked"])

    def test_restore_is_blocked_too(self):
        self.run_cli("profile", "health")
        self.release.return_value = "7.0.0-44-generic"
        self.assertEqual(self.run_cli("restore")[0], sysfs.EXIT_UNSUPPORTED)
        self.assertEqual(firmware.current(), HEALTH)
        self.assertEqual(self.original().read_text().strip(), AUTOMATIC)

    def test_first_fixed_kernel(self):
        self.release.return_value = "7.0.0-45-generic"
        self.signature("7.0.0-45")
        self.assertIsNone(safety.write_block_reason())

    def test_release_string_alone_is_not_enough(self):
        signature = sysfs.PROC / "version_signature"
        for content in (None, "", "Ubuntu", "Debian 7.0.0-56.56-generic 7.0.14",
                        "Ubuntu 7.0.0-44.44-generic 7.0.1", "Ubuntu 7.0.0-560.1-generic 7.0"):
            with self.subTest(content=content):
                signature.unlink(missing_ok=True)
                if content is not None:
                    signature.write_text(content)
                self.assertIsNotNone(safety.write_block_reason())

    def test_malformed_and_edge_versions(self):
        self.signature("7.0.0-56")
        for release in ("7.0.0-045-generic ", " 7.0.0-56-generic", "7.0.0-56-generic\n",
                        "7.0.0--56-generic", "7.0.0-generic", "7.0.0-44.9-generic",
                        "17.0.0-56-generic", "7.0.0-56-GENERIC", "7.0.0-9-generic"):
            with self.subTest(release=release):
                self.release.return_value = release
                self.assertIsNotNone(safety.write_block_reason())

    def test_abi_is_compared_as_a_number(self):
        self.release.return_value = "7.0.0-100-generic"
        self.signature("7.0.0-100")
        self.assertIsNone(safety.write_block_reason())

    FEDORA_KERNEL = "7.3.11-300.fc45.x86_64"
    FEDORA_RELEASE = "Fedora release 45 (Forty Five)"
    FEDORA_OS_RELEASE = ('ID=fedora\nVERSION_ID=45\n'
                         'PRETTY_NAME="Fedora Linux 45 (KDE Plasma Desktop Edition)"')

    def fedora_identity(self):
        self.patch(sysfs, "ETC", self.root / "etc")
        self.files(sysfs.ETC, {"fedora-release": self.FEDORA_RELEASE,
                               "os-release": self.FEDORA_OS_RELEASE})

    def test_verified_fedora_kernel(self):
        self.fedora_identity()
        (sysfs.PROC / "version_signature").unlink(missing_ok=True)
        self.release.return_value = self.FEDORA_KERNEL
        self.assertIsNone(safety.write_block_reason())

    def test_fedora_allowlist_enables_profile_and_restore(self):
        self.fedora_identity()
        (sysfs.PROC / "version_signature").unlink(missing_ok=True)
        self.release.return_value = self.FEDORA_KERNEL
        code, _, err = self.run_cli("profile", "health")
        self.assertEqual(code, 0, err)
        self.assertEqual(firmware.current(), HEALTH)
        code, _, err = self.run_cli("restore")
        self.assertEqual(code, 0, err)
        self.assertEqual(firmware.current(), AUTOMATIC)

    def test_fedora_identity_is_required(self):
        self.fedora_identity()
        self.release.return_value = self.FEDORA_KERNEL
        release_file = sysfs.ETC / "fedora-release"
        os_release_file = sysfs.ETC / "os-release"
        cases = (
            (None, self.FEDORA_OS_RELEASE),
            ("Fedora release 44 (Forty Four)", self.FEDORA_OS_RELEASE),
            (self.FEDORA_RELEASE + " extra", self.FEDORA_OS_RELEASE),
            (self.FEDORA_RELEASE, "ID=rhel\nVERSION_ID=45"),
            (self.FEDORA_RELEASE, "ID=fedora\nVERSION_ID=44"),
        )
        for marker, os_release in cases:
            with self.subTest(marker=marker, os_release=os_release):
                release_file.unlink(missing_ok=True)
                if marker is not None:
                    release_file.write_text(marker + "\n")
                os_release_file.write_text(os_release + "\n")
                self.assertIsNotNone(safety.write_block_reason())

    def test_fedora_unlisted_kernels_are_refused(self):
        self.fedora_identity()
        for release in ("7.3.10-300.fc45.x86_64",
                        "7.3.11-300.fc45.x86_64.debug",
                        "7.3.11-300.fc44.x86_64",
                        "7.3.11-300.fc45.x86_64-custom",
                        "7.3.11-300.fc45.aarch64",
                        "7.4.0-1.fc45.x86_64"):
            with self.subTest(release=release):
                self.release.return_value = release
                self.assertIsNotNone(safety.write_block_reason())


class Writing(Fake):
    def test_profile_then_restore_keeps_the_first_original(self):
        for name in ("health", "capacity", "health"):
            self.assertEqual(self.run_cli("profile", name)[0], 0)
            self.assertEqual(self.original().read_text().strip(), AUTOMATIC)
        self.assertEqual(self.original().stat().st_mode & 0o777, 0o644)
        self.assertTrue(cli.status()["restorable"])
        self.assertEqual(self.run_cli("restore")[0], 0)
        self.assertEqual(firmware.current(), AUTOMATIC)
        self.assertFalse(self.original().exists())

    def test_only_one_attribute_is_touched(self):
        for name in ("Fast Charge", "Battery Safety Mode", "Disable Battery On Next Boot"):
            self.files(firmware.attributes() / name, {"current_value": "Disable"})
        self.run_cli("profile", "health")
        self.run_cli("restore")
        for name in ("Fast Charge", "Battery Safety Mode", "Disable Battery On Next Boot"):
            self.assertEqual(firmware.attribute(name), "Disable")

    def test_values_outside_the_allowlist_are_refused(self):
        self.firmware(AUTOMATIC, [AUTOMATIC, "Something Else"])
        with self.assertRaises(sysfs.CliError):
            firmware.write("Something Else")
        self.assertEqual(firmware.current(), AUTOMATIC)

    def test_unrestorable_current_value_is_left_alone(self):
        self.firmware("Vendor Special", [HEALTH, AUTOMATIC, "Vendor Special"])
        code, _, err = self.run_cli("profile", "health")
        self.assertEqual(code, sysfs.EXIT_UNSUPPORTED)
        self.assertIn("can restore", err)
        self.assertEqual(firmware.current(), "Vendor Special")

    def test_damaged_saved_profile(self):
        self.files(sysfs.STATE, {"original-profile": "garbage"})
        self.assertFalse(cli.status()["restorable"])
        code, _, err = self.run_cli("restore")
        self.assertEqual(code, sysfs.EXIT_FAILED)
        self.assertIn("F10", err)
        self.assertTrue(self.original().exists())

    def test_damaged_saved_profile_is_replaced_before_a_change(self):
        self.files(sysfs.STATE, {"original-profile": ""})
        self.run_cli("profile", "health")
        self.assertEqual(self.original().read_text().strip(), AUTOMATIC)

    def test_restore_does_not_write_needlessly(self):
        self.files(sysfs.STATE, {"original-profile": AUTOMATIC})
        with mock.patch.object(firmware, "write") as write:
            self.assertEqual(self.run_cli("restore")[0], 0)
        write.assert_not_called()

    def test_nothing_to_restore(self):
        code, out, _ = self.run_cli("restore")
        self.assertEqual((code, "nothing to restore" in out), (0, True))

    def test_bios_rejection_leaves_no_saved_state(self):
        with mock.patch.object(firmware.os, "open", self.rejecting(errno.EINVAL)):
            code, _, err = self.run_cli("profile", "health")
        self.assertEqual(code, sysfs.EXIT_FAILED)
        self.assertIn("BIOS rejected", err)
        self.assertEqual(firmware.current(), AUTOMATIC)
        self.assertFalse(self.original().exists())

    def test_firmware_permission_error(self):
        with mock.patch.object(firmware.os, "open", self.rejecting(errno.EACCES)):
            self.assertEqual(self.run_cli("profile", "health")[0], sysfs.EXIT_PERMISSION)

    def rejecting(self, number):
        """os.open that fails for the firmware attribute only."""
        real = os.open

        def fake(path, *args, **kwargs):
            if Path(path).name == "current_value":
                raise OSError(number, os.strerror(number))
            return real(path, *args, **kwargs)
        return fake

    def test_value_that_does_not_stick_is_reported(self):
        with mock.patch.object(firmware, "current", return_value=AUTOMATIC):
            code, _, err = self.run_cli("profile", "health")
        self.assertEqual(code, sysfs.EXIT_FAILED)
        self.assertIn("did not change", err)

    def test_saved_copy_survives_an_uncertain_failure(self):
        def half_done(value):
            self.firmware(value, [HEALTH, AUTOMATIC, CAPACITY])
            raise sysfs.CliError("lost contact")
        with mock.patch.object(firmware, "write", half_done):
            self.assertEqual(self.run_cli("profile", "health")[0], sysfs.EXIT_FAILED)
        self.assertEqual(self.original().read_text().strip(), AUTOMATIC)

    def test_concurrent_operation_is_refused(self):
        sysfs.STATE.mkdir()
        with open(sysfs.STATE / "lock", "w") as holder:
            fcntl.flock(holder, fcntl.LOCK_EX)
            code, _, err = self.run_cli("profile", "health")
        self.assertEqual(code, sysfs.EXIT_BUSY)
        self.assertIn("in progress", err)
        self.assertEqual(firmware.current(), AUTOMATIC)

    def test_lock_does_not_follow_symlinks(self):
        sysfs.STATE.mkdir()
        (sysfs.STATE / "lock").symlink_to(self.root / "elsewhere")
        self.assertEqual(self.run_cli("profile", "health")[0], sysfs.EXIT_FAILED)
        self.assertFalse((self.root / "elsewhere").exists())

    def test_verification_across_a_restart(self):
        self.assertIsNone(cli.status()["last_change"])
        self.run_cli("profile", "health")
        self.assertEqual(cli.status()["last_change"],
                         {"profile": "health", "verification": "pending_restart"})
        self.boot("boot-2")
        self.assertEqual(cli.status()["last_change"]["verification"], "confirmed")
        self.firmware(AUTOMATIC, [HEALTH, AUTOMATIC])
        self.assertEqual(cli.status()["last_change"]["verification"], "differs")
        self.assertEqual(self.run_cli("status")[0], 0)


class Privilege(Fake):
    def test_user_writable_code_is_detected(self):
        script = self.root / "code.py"
        script.write_text("")
        self.assertIsNotNone(safety.untrusted_code_path([script]))

    def test_system_files_are_trusted(self):
        self.assertIsNone(safety.untrusted_code_path(["/etc/passwd"]))

    def test_root_never_writes_from_a_checkout(self):
        with mock.patch.object(os, "geteuid", return_value=0), \
             mock.patch.object(safety, "untrusted_code_path", return_value=REPO):
            code, _, err = self.run_cli("profile", "health")
        self.assertEqual(code, sysfs.EXIT_PERMISSION)
        self.assertIn("user-writable", err)
        self.assertEqual(firmware.current(), AUTOMATIC)

    def test_root_does_not_even_import_a_user_writable_package(self):
        entry = self.root / "usr/libexec/hp-battery-control"
        entry.parent.mkdir(parents=True)
        shutil.copy(REPO / "battery-control", entry)
        package = self.root / "usr/lib/hp-battery-control/batterycontrol"
        package.mkdir(parents=True)
        marker = self.root / "imported"
        (package / "__init__.py").write_text(f"open({str(marker)!r}, 'w')\n")
        (package / "cli.py").write_text("def main(): return 0\n")
        code = ("import os, runpy, sys; os.geteuid = lambda: 0; "
                "runpy.run_path(sys.argv[1], run_name='__main__')")
        done = subprocess.run([sys.executable, "-I", "-c", code, str(entry)],
                              capture_output=True, text=True)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("user-writable", done.stderr)
        self.assertFalse(marker.exists())

    def test_passwords_are_never_read_or_written(self):
        role = firmware.attributes().parent / "authentication/Setup Password"
        self.files(role, {"is_enabled": "1", "current_password": "hunter2"})
        out = "".join(self.run_cli(*argv)[1] for argv in
                      (("status", "--json"), ("capabilities", "--json"),
                       ("profile", "health"), ("restore",)))
        self.assertNotIn("hunter2", out)
        self.assertEqual((role / "current_password").read_text(), "hunter2\n")
        for path in sysfs.STATE.iterdir():
            self.assertNotIn("hunter2", path.read_text())
        source = "".join(p.read_text() for p in (REPO / "batterycontrol").glob("*.py"))
        self.assertNotIn("current_password", source)

    def test_installed_layout_runs_in_isolated_mode(self):
        entry = self.root / "usr/libexec/hp-battery-control"
        entry.parent.mkdir(parents=True)
        shutil.copy(REPO / "battery-control", entry)
        shutil.copytree(REPO / "batterycontrol",
                        self.root / "usr/lib/hp-battery-control/batterycontrol")
        env = {"BATTERY_CONTROL_SYSFS": str(sysfs.SYSFS),
               "BATTERY_CONTROL_STATE": str(sysfs.STATE)}
        done = subprocess.run([sys.executable, "-I", str(entry), "status", "--json"],
                              capture_output=True, text=True, env=env, cwd=self.root)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["profile"], "automatic")


if __name__ == "__main__":
    unittest.main()
