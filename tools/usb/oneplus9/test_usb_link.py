# SPDX-License-Identifier: GPL-3.0-only
"""Exercise host restarts, composite interfaces and delayed UDC notifications."""

import contextlib
import importlib.machinery
import importlib.util
import io
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


path = Path(__file__).with_name("oneplus9-usb-link")
loader = importlib.machinery.SourceFileLoader("usb_link", str(path))
link = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(link)


class Clock:
    def __init__(self, duration):
        self.now = 0
        self.end = duration

    def is_set(self):
        return self.now >= self.end

    def wait(self, seconds):
        self.now += seconds


class UsbLinkTests(unittest.TestCase):
    def monitor(self, bus, online=lambda t: "1", duration=20, initial_cap=link.SUPER):
        clock = Clock(duration)
        attempts, arms = [], []
        cap = initial_cap

        def value(path):
            if path == link.UDC / "state":
                return bus(clock.now)
            if path == link.SUPPLY / "online":
                return online(clock.now)
            if path == link.GADGET / "max_speed":
                return cap
            if path == link.UDC / "current_speed":
                return link.HIGH
            self.fail(f"Unexpected dependency on {path}")

        def arm(speed, *, arm_detached=False, on_bus_reset=False):
            nonlocal cap
            if arm_detached:
                self.assertEqual(bus(clock.now), "not attached")
            else:
                self.assertTrue(on_bus_reset)
                self.assertIn(bus(clock.now), link.ENUMERATING)
            cap = speed
            arms.append(clock.now)

        with (patch.object(link, "value", value), patch.object(link.time, "monotonic", lambda: clock.now),
              patch.object(link, "recover", lambda: attempts.append(clock.now)),
              patch.object(link, "try_speed", arm), contextlib.redirect_stdout(io.StringIO())):
            link.monitor(clock)
        return attempts, arms

    def test_host_restart_with_continuous_power(self):
        def bus(t):
            if t < 2 or t >= 44:
                return "configured"
            if t < 12:
                return "not attached"
            return "addressed" if int(t) % 2 else "default"
        self.assertEqual(self.monitor(bus, duration=80), ([15, 23, 39], []))

    def test_new_host_after_retry_and_backoff_limit(self):
        bus = lambda t: "not attached" if 190 <= t < 192 else "addressed"
        self.assertEqual(self.monitor(bus, duration=201)[0], [3, 11, 27, 59, 119, 179, 195])

    def test_network_admin_down_and_suspend_preserve_composite(self):
        bus = lambda t: "suspended" if 3 <= t < 14 else "configured"
        self.assertEqual(self.monitor(bus, initial_cap=link.HIGH), ([], []))

    def test_power_without_host_and_transient_reset(self):
        def bus(t):
            if t < 3:
                return "addressed"
            if t < 10:
                return "powered"
            return "default" if 10 <= t < 12 else "not attached"
        self.assertEqual(self.monitor(bus, online=lambda t: "0" if t < 3 else "1"), ([], []))

    def test_restore_dual_speed_cap_only_on_detach(self):
        bus = lambda t: "configured" if t < 4 or t >= 10 else "not attached"
        self.assertEqual(self.monitor(bus, initial_cap=link.HIGH), ([], [4]))

    def test_restore_dual_cap_on_host_reset_with_continuous_power(self):
        bus = lambda t: "default" if 4 <= t < 5 else "configured"
        self.assertEqual(self.monitor(bus, initial_cap=link.HIGH), ([], [4]))

    def test_late_configuration_during_phy_recovery_is_left_in_place(self):
        for state in ("configured", "suspended"):
            with (patch.object(link, "value", side_effect=["addressed", state]),
                  patch.object(link, "try_speed", return_value=False) as attempt):
                link.recover()
                attempt.assert_called_once_with(link.HIGH, cycle_phys=True)

    def configuration(self, baseline_fresh, state, notify_at, speed=link.HIGH, cap=link.SUPER, bound=True):
        clock = Clock(7)
        events = Mock()
        fd = Mock()
        delivered = False

        def poll(timeout):
            nonlocal delivered
            clock.wait(timeout / 1000)
            return [] if delivered or clock.now < notify_at else [(1, 2)]

        def read():
            nonlocal delivered
            delivered |= clock.now >= notify_at
            return state(clock.now)

        fd.read.side_effect = read
        events.poll.side_effect = poll
        def value(path):
            if path == link.GADGET / "UDC":
                return link.UNIT if bound else ""
            return speed
        with (patch.object(link.time, "monotonic", lambda: clock.now),
              patch.object(link, "value", value)):
            return link.await_configuration(fd, events, baseline_fresh, cap)

    def test_stale_configured_requires_new_bus_evidence(self):
        self.assertFalse(self.configuration(False, lambda t: "configured", 100))
        self.assertTrue(self.configuration(False, lambda t: "configured", 1))
        self.assertTrue(self.configuration(False, lambda t: "default" if t < 1 else "configured", 100))
        self.assertFalse(self.configuration(True, lambda t: "configured", 100, speed=link.SUPER, cap=link.HIGH))
        self.assertFalse(self.configuration(True, lambda t: "configured", 100, bound=False))

    def test_dhcp_mode_change_is_consumed_once_and_requires_binding(self):
        for binding in (link.UNIT, ""):
            request = Mock()
            request.exists.side_effect = [True, False]
            paths = {link.UDC/"state": "configured", link.GADGET/"max_speed": link.SUPER,
                     link.GADGET/"UDC": binding}
            with (patch.object(link, "value", side_effect=paths.__getitem__),
                  patch.object(link, "try_speed") as attempt):
                link.monitor(Clock(1), lambda message: None, request)
            request.unlink.assert_called_once_with(missing_ok=True)
            if binding:
                attempt.assert_called_once_with(link.SUPER)
            else:
                attempt.assert_not_called()

    def test_brief_configured_state_is_insufficient(self):
        self.assertFalse(self.configuration(True, lambda t: "configured" if t < 0.2 else "addressed", 100))


if __name__ == "__main__":
    unittest.main()
