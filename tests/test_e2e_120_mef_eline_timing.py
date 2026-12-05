"""Regression tests for three mef_eline defects found with fault injection.

Each test asserts the correct behavior, so it fails while the defect is
present; it is marked as an expected failure (strict), so the suite stays
green until the fix, and the marker must be removed when the test passes.
REPRO_WAIT_S sets how long a test waits before judging (180 s by
default, longer than the flow consistency check needs to repair a transient
state).

test_001 needs production timers: with the shortened timers set by
kytos-init.sh the window closes and the test passes. It is skipped unless
E2E_PRODUCTION_TIMERS=1, set when kytosd runs with the default settings.

Issues: test_001 kytos-ng/mef_eline#735, test_002 kytos-ng/mef_eline#736,
test_004 kytos-ng/mef_eline#738.
"""

import os
import threading
import time

import pytest
import requests
from tests.helpers import NetworkTest

CONTROLLER = "127.0.0.1"
KYTOS_API = f"http://{CONTROLLER}:8181/api/kytos"
WAIT_S = float(os.environ.get("REPRO_WAIT_S", "180"))

DPID = {"Ampath1": "11", "Ampath2": "12", "SoL2": "13", "SanJuan": "14", "AL2": "15",
        "AL3": "16", "Ampath3": "17", "Ampath4": "18", "Ampath5": "19", "Ampath7": "20",
        "JAX1": "21", "JAX2": "22"}
HOSTS = {f"h{i + 1}": (sw, 16) for i, sw in enumerate(
    ["Ampath1", "Ampath2", "SoL2", "SanJuan", "AL2", "AL3", "Ampath3", "Ampath4", "Ampath5",
     "Ampath7", "JAX1", "JAX2"])}
HOSTS.update({"h13": ("Ampath1", 15), "h14": ("Ampath2", 15), "h15": ("AL2", 15)})


def dpid(switch):
    return "00:00:00:00:00:00:00:" + DPID[switch]


def intf(switch, port):
    return f"{dpid(switch)}:{port}"


def parallel(*calls):
    """Run the calls at the same time, as concurrent operations."""
    threads = [threading.Thread(target=c) for c in calls]
    for t in threads:
        t.start()
    for t in threads:
        t.join()


class TestE2EMefElineTiming:
    net = None

    @classmethod
    def setup_class(cls):
        cls.net = NetworkTest(CONTROLLER, topo_name="amlight")
        cls.net.start(start_controller=False)

    @classmethod
    def teardown_class(cls):
        cls.net.stop()

    def setup_method(self, method):
        self.net.config_all_links_up()
        for sw in self.net.net.switches:
            for i in sw.intfList():
                if i.name != "lo":
                    sw.cmd(f"tc qdisc del dev {i.name} root 2>/dev/null")
        self.net.restart_kytos_clean()
        self.net.wait_kytos_links(status="UP")
        self.net.wait_kytos_buff_low_usage()
        time.sleep(10)

    # helpers
    def create_evc(self, a, z, vlan_a, vlan_z, dynamic=True, expect_created=True):
        sw_a, port_a = HOSTS[a]
        sw_z, port_z = HOSTS[z]
        payload = {"name": f"timing_{a}_{z}", "enabled": True, "dynamic_backup_path": dynamic,
                   "uni_a": {"interface_id": intf(sw_a, port_a),
                             "tag": {"tag_type": "vlan", "value": vlan_a}},
                   "uni_z": {"interface_id": intf(sw_z, port_z),
                             "tag": {"tag_type": "vlan", "value": vlan_z}}}
        resp = requests.post(f"{KYTOS_API}/mef_eline/v2/evc/", json=payload)
        if not expect_created:
            return resp.json().get("circuit_id") if resp.status_code == 201 else None
        assert resp.status_code == 201, resp.text
        return resp.json()["circuit_id"]

    def evc(self, evc_id):
        return requests.get(f"{KYTOS_API}/mef_eline/v2/evc/{evc_id}").json()

    def wait_active(self, evc_id, timeout=60):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.evc(evc_id).get("active"):
                return
            time.sleep(1)
        raise AssertionError(f"EVC {evc_id} did not become active")

    def set_interface(self, switch, port, enabled):
        action = "enable" if enabled else "disable"
        resp = requests.post(f"{KYTOS_API}/topology/v3/interfaces/{intf(switch, port)}/{action}")
        assert resp.status_code == 200, resp.text

    def redeploy(self, evc_id):
        return requests.patch(f"{KYTOS_API}/mef_eline/v2/evc/{evc_id}/redeploy", timeout=300)

    def switch_connection(self, switch, connected):
        sw = self.net.net.get(switch)
        if connected:
            sw.vsctl(f"set-controller {switch} tcp:127.0.0.1:6653")
        else:
            sw.vsctl(f"del-controller {switch}")
        sw.controllerUUIDs(update=True)

    def link(self, a, b, status, port_a=None, port_b=None):
        self.net.net.configLinkStatus(a, b, status, port_a, port_b)

    def netem(self, a, b, delay_ms):
        for ia, ib in self.net.net.get(a).connectionsTo(self.net.net.get(b)):
            for i in (ia, ib):
                i.node.cmd(f"tc qdisc add dev {i.name} root netem delay {delay_ms}ms")

    def links(self):
        return requests.get(f"{KYTOS_API}/topology/v3/links").json()["links"]

    def path_exists(self, sw_a, sw_z):
        """Is there a path of enabled, UP links between two switches?"""
        adj = {}
        for link in self.links().values():
            if link.get("status") != "UP" or not link.get("enabled", True):
                continue
            a = link["endpoint_a"]["switch"]
            b = link["endpoint_b"]["switch"]
            adj.setdefault(a, set()).add(b)
            adj.setdefault(b, set()).add(a)
        seen, todo = {dpid(sw_a)}, [dpid(sw_a)]
        while todo:
            node = todo.pop()
            for nxt in adj.get(node, ()):
                if nxt not in seen:
                    seen.add(nxt)
                    todo.append(nxt)
        return dpid(sw_z) in seen

    def flows_with_cookie(self, switch, evc_id):
        out = self.net.net.get(switch).cmd(f"ovs-ofctl -O OpenFlow13 dump-flows {switch}")
        return out.count(f"cookie=0xaa{evc_id}")

    # defects
    @pytest.mark.skipif(os.environ.get("E2E_PRODUCTION_TIMERS") != "1",
                        reason="needs production timers (see the module docstring)")
    @pytest.mark.xfail(strict=True, reason="kytos-ng/mef_eline#735")
    def test_001_link_down_right_after_restart(self):
        """A link of the EVC's path fails right after the controller restarts:
        the EVC must fail over (or become inactive), never stay active on it."""
        evc_id = self.create_evc("h10", "h12", 3868, 3699)
        self.wait_active(evc_id)
        time.sleep(10)
        self.net.start_controller(clean_config=False, enable_all=True)
        self.net.wait_switches_connect()
        self.link("Ampath4", "Ampath7", "down")
        time.sleep(WAIT_S)
        evc = self.evc(evc_id)
        links = self.links()
        down = [l["id"] for l in evc.get("current_path", [])
                if links.get(l["id"], {}).get("status") != "UP"]
        assert not (evc["active"] and down), f"active EVC uses links that are not UP: {down}"

    @pytest.mark.xfail(strict=True, reason="kytos-ng/mef_eline#736")
    def test_002_redeploy_with_interface_disable(self):
        """A redeploy concurrent with an interface disable must not leave an
        active EVC without flows on its path."""
        self.set_interface("Ampath2", 6, False)
        self.link("Ampath2", "AL2", "down", 5, 5)
        evc_id = self.create_evc("h4", "h14", 3798, 1541)
        parallel(lambda: self.set_interface("SoL2", 2, False), lambda: self.redeploy(evc_id))
        time.sleep(WAIT_S)
        evc = self.evc(evc_id)
        if evc["active"]:
            switches = {l[e]["switch"] for l in evc["current_path"]
                        for e in ("endpoint_a", "endpoint_b")}
            names = {dpid(n): n for n in DPID}
            missing = [names[s] for s in switches if self.flows_with_cookie(names[s], evc_id) == 0]
            assert not missing, f"active EVC has no flows on {missing}"

    @pytest.mark.xfail(strict=True, reason="kytos-ng/mef_eline#738")
    def test_004_evc_redeployed_when_path_returns(self):
        """An enabled EVC with dynamic backup path must become active again
        when a path exists."""
        evc_id = self.create_evc("h5", "h10", 100, 200)
        time.sleep(2)
        parallel(lambda: self.redeploy(evc_id),
                 lambda: self.switch_connection("Ampath2", False),
                 lambda: self.set_interface("AL2", 1, False))
        time.sleep(3)
        self.switch_connection("Ampath2", True)
        time.sleep(2)
        self.set_interface("AL2", 1, True)
        time.sleep(5)
        self.link("Ampath2", "Ampath5", "down")
        time.sleep(10 + WAIT_S)
        evc = self.evc(evc_id)
        assert evc["active"] or not self.path_exists("AL2", "Ampath7"), \
            "EVC enabled and inactive although a path exists"
