"""End-to-end tests for telemetry_int: EVC shapes and convergence.

Flow-count expectations are ``{switch_name: FlowCounts(mef=..., int=...)}``,
split by cookie owner (mef_eline 0xaa, telemetry_int 0xa8) so a regression that
drops every INT flow cannot hide behind a combined total.

The three paths between the UNI switches s1 and s6, in the order mef_eline
picks them: ``PRIMARY`` is s1:7--s6:7, ``BACKUP`` is s1:5--s5:5--s6:8, ``THIRD``
is s1:6--s2:6--s6:5.

A single static EVC only has flows on the UNI switches
(``STATIC_PRIMARY_FLOWS``). With EP041 a ``backup_path`` is kept installed as a
standby, so a dual static EVC also has its flows (``STATIC_DUAL_FLOWS``), and a
swap only moves the UNI ingress and INT source. On a full failure only the UNI
ingress and INT source are removed (``STATIC_*_INACTIVE_FLOWS``).

With ``dynamic_backup_path`` too, a single static EVC pre-installs a dynamic
``failover_path`` (``BACKUP``) while on primary (``STATIC_DYNAMIC_FLOWS``), and a
dual static one cold-computes an escape once both statics are down, keeping
them installed (``STATIC_DUAL_ESCAPE_FLOWS``).
"""

import json
import os
import time
from pathlib import Path

import pytest

from .helpers import NetworkTest
from .int_helpers import FlowCounts, INTHelper


@pytest.mark.skipif(
    os.environ.get("SWITCH_CLASS") not in ("NoviSwitch", "P4OfSwitch")
    or (
        os.environ.get("SWITCH_CLASS") == "NoviSwitch"
        and os.environ.get("NOVIVERSION") != "NW570.6.1"
    ),
    reason="NoviSwitch does not support interface removal",
)
class TestE2ETelemtryINT(INTHelper):
    """End-to-end tests for telemetry_int."""

    controller = "127.0.0.1"
    net = None
    SCRIPTS_DIR = str(Path(__file__).resolve().parents[1] / "scripts")
    INT_COLLECTOR_LOG = "/tmp/int_collector.log"
    UNI_A1 = "00:00:00:00:00:00:00:01:1"
    UNI_Z1 = "00:00:00:00:00:00:00:06:1"
    UNI_A2 = "00:00:00:00:00:00:00:01:2"
    UNI_Z2 = "00:00:00:00:00:00:00:06:2"
    DPID_S1 = "00:00:00:00:00:00:00:01"
    DPID_S2 = "00:00:00:00:00:00:00:02"
    DPID_S5 = "00:00:00:00:00:00:00:05"
    DPID_S6 = "00:00:00:00:00:00:00:06"
    PRIMARY = [["00:00:00:00:00:00:00:01:7", "00:00:00:00:00:00:00:06:7"]]
    BACKUP = [
        ["00:00:00:00:00:00:00:01:5", "00:00:00:00:00:00:00:05:5"],
        ["00:00:00:00:00:00:00:05:8", "00:00:00:00:00:00:00:06:8"],
    ]
    THIRD = [
        ["00:00:00:00:00:00:00:01:6", "00:00:00:00:00:00:00:02:6"],
        ["00:00:00:00:00:00:00:02:5", "00:00:00:00:00:00:00:06:5"],
    ]
    NO_FLOWS = {f"s{i}": FlowCounts(mef=0, int=0) for i in range(1, 7)}
    STATIC_PRIMARY_FLOWS = {
        "s1": FlowCounts(mef=2, int=6),
        "s2": FlowCounts(mef=0, int=0),
        "s3": FlowCounts(mef=0, int=0),
        "s4": FlowCounts(mef=0, int=0),
        "s5": FlowCounts(mef=0, int=0),
        "s6": FlowCounts(mef=2, int=6),
    }
    STATIC_PRIMARY_INACTIVE_FLOWS = {
        "s1": FlowCounts(mef=1, int=3),
        "s2": FlowCounts(mef=0, int=0),
        "s3": FlowCounts(mef=0, int=0),
        "s4": FlowCounts(mef=0, int=0),
        "s5": FlowCounts(mef=0, int=0),
        "s6": FlowCounts(mef=1, int=3),
    }
    STATIC_DUAL_FLOWS = {
        "s1": FlowCounts(mef=3, int=9),
        "s2": FlowCounts(mef=0, int=0),
        "s3": FlowCounts(mef=0, int=0),
        "s4": FlowCounts(mef=0, int=0),
        "s5": FlowCounts(mef=2, int=4),
        "s6": FlowCounts(mef=3, int=9),
    }
    STATIC_DUAL_INACTIVE_FLOWS = {
        "s1": FlowCounts(mef=2, int=6),
        "s2": FlowCounts(mef=0, int=0),
        "s3": FlowCounts(mef=0, int=0),
        "s4": FlowCounts(mef=0, int=0),
        "s5": FlowCounts(mef=2, int=4),
        "s6": FlowCounts(mef=2, int=6),
    }
    # single static + dynamic on primary or on its failover, the same shape as
    # dual static, the dynamic failover_path being BACKUP
    STATIC_DYNAMIC_FLOWS = STATIC_DUAL_FLOWS
    # dual static + dynamic on the THIRD escape, both statics kept installed,
    # so a UNI switch has the UNI ingress plus one NNI ingress per path
    STATIC_DUAL_ESCAPE_FLOWS = {
        "s1": FlowCounts(mef=4, int=12),
        "s2": FlowCounts(mef=2, int=4),
        "s3": FlowCounts(mef=0, int=0),
        "s4": FlowCounts(mef=0, int=0),
        "s5": FlowCounts(mef=2, int=4),
        "s6": FlowCounts(mef=4, int=12),
    }
    # INT flows on a UNI switch, by table. Each mef_eline flow there becomes two
    # table 0 flows (TCP and UDP) plus one table X flow, so the totals only depend
    # on how many mef_eline flows the switch has: 3 on a dynamic EVC (UNI ingress,
    # current and failover NNI ingress), 2 on a static one (no failover).
    #
    # Table X is chosen per mef_eline flow from its own dl_vlan
    # (FlowBuilder.get_table_id), not per EVC. An EPL's UNI-ingress flow has no
    # dl_vlan, so its source goes to table 3, while its NNI-ingress flow carries
    # the s-vlan, so its sink stays on table 2.
    EVPL_DYNAMIC_TABLES = {0: 6, 2: 3}
    EVPL_STATIC_TABLES = {0: 4, 2: 2}
    EPL_STATIC_TABLES = {0: 4, 2: 1, 3: 1}
    EVPL_DUAL_STATIC_TABLES = {0: 6, 2: 3}
    EPL_DUAL_STATIC_TABLES = {0: 6, 2: 2, 3: 1}

    def setup_method(self, method):  # pylint: disable=unused-argument
        """
        It is called at the beginning of every class method execution
        """
        # Since some tests may set a link to down state, we should reset
        # the link state to up (for all links)
        self.net.config_all_links_up()
        self.net.restart_kytos_clean()
        time.sleep(5)
        self.wait_nni_links_up(self.net)

    def teardown_method(self, method):  # pylint: disable=unused-argument
        """Undo the host-side traffic setup a test did, last first."""
        for host, cmd in reversed(self.__dict__.get("_host_cleanup", [])):
            host.cmd(cmd)

    @classmethod
    def setup_class(cls):
        """Called once before all test methods within a class are run."""
        cls.net = NetworkTest(cls.controller, topo_name="amlight_intlab")
        cls.net.start(start_controller=False)
        cls.switches = [cls.net.net.get(f"s{i}") for i in range(1, 7)]

    @classmethod
    def teardown_class(cls):
        """Called once after all tests in the class have finished for cleanup."""
        cls.net.stop()

    def create_evc(
        self,
        vlan_id,
        uni_a=UNI_A1,
        uni_z=UNI_Z1,
        tag_a=None,
        tag_z=None,
        **kwargs,
    ):
        """Create an EVC and return its EVC ID."""
        payload = {
            "name": "EPL" if vlan_id is None else f"Vlan_{vlan_id}",
            "dynamic_backup_path": True,
            "uni_a": {"interface_id": uni_a},
            "uni_z": {"interface_id": uni_z},
        }
        tag_a = vlan_id if tag_a is None else tag_a
        tag_z = vlan_id if tag_z is None else tag_z
        if tag_a is not None:
            payload["uni_a"]["tag"] = {"tag_type": "vlan", "value": tag_a}
        if tag_z is not None:
            payload["uni_z"]["tag"] = {"tag_type": "vlan", "value": tag_z}
        payload.update(kwargs)
        return self.mef_create_evc(payload)

    def create_int_evc(self, vlan_id, **kwargs):
        """Create an EVC, wait for it to deploy and enable INT on it.

        For a dynamic EVC the failover path is waited for *before* the enable,
        which avoids the race ``test_125`` pins.
        """
        evc_id = self.create_evc(vlan_id, **kwargs)
        self.wait_evc_active(evc_id)
        if kwargs.get("dynamic_backup_path", True):
            self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=self.BACKUP)
        self.enable_int_and_wait_up(evc_id)
        return evc_id

    @staticmethod
    def path_payload(path):
        """Turn a ``[[endpoint_a_id, endpoint_b_id], ...]`` path into a payload."""
        return [
            {"endpoint_a": {"id": link[0]}, "endpoint_b": {"id": link[1]}}
            for link in path
        ]

    def enable_int_and_wait_up(self, evc_id):
        """Enable INT on an EVC and wait for it to come UP without errors
        (``wait_int_enabled_up``)."""
        self.wait_evc_failover_ready(evc_id)
        response = self.int_enable([evc_id])
        assert response.status_code == 201, response.text
        return self.wait_int_enabled_up(evc_id)

    def on_teardown(self, host, cmd):
        """Run ``cmd`` on ``host`` in ``teardown_method``."""
        self.__dict__.setdefault("_host_cleanup", []).append((host, cmd))

    def config_host_ip_vlan(self, host, ip, vlan, port=1):
        """Configure a VLAN subinterface on the host port facing a UNI."""
        intf = f"vlan{vlan}"
        host.cmd(
            f"ip link add link {host.name}-eth{port} name {intf} type vlan id {vlan}"
        )
        host.cmd(f"ip link set up {intf}")
        host.cmd(f"ip addr add {ip}/24 dev {intf}")
        self.on_teardown(host, f"ip link del {intf}")
        host.test_ip = ip
        host.test_intf = intf

    def config_host_ip(self, host, ip, port):
        """Configure an untagged address on the host port facing a UNI."""
        intf = f"{host.name}-eth{port}"
        host.cmd(f"ip addr add {ip}/24 dev {intf}")
        self.on_teardown(host, f"ip addr del {ip}/24 dev {intf}")
        host.test_ip = ip
        host.test_intf = intf

    def start_capture(self, host, timeout=10):
        """Capture TCP and UDP on the host's test interface."""
        host.capture_log = f"/tmp/{host.name}-capture.log"
        host.cmd(
            f"tcpdump -i {host.test_intf} -n -l -e tcp or udp "
            f">{host.capture_log} 2>&1 &"
        )
        self.on_teardown(host, f"kill {host.lastPid}")
        deadline = time.time() + timeout
        while "listening on" not in host.cmd(f"cat {host.capture_log}"):
            assert time.time() < deadline, host.cmd(f"cat {host.capture_log}")
            time.sleep(0.5)

    def start_int_collector(self):
        """Have s1 and s6 send their INT reports to h2 and collect them there."""
        s1, h2, s6 = self.net.net.get("s1", "h2", "s6")
        if os.environ.get("SWITCH_CLASS") == "NoviSwitch":
            s1.novi_cmd(
                "set config int monitor portno 3 ethdst 00:00:00:00:02:01 ethsrc 00:00:00:aa:aa:01 "
                "ipv4src 10.255.255.1 ipv4dst 10.255.255.254 udpsrc 6000 udpdst 5900 maxlen 320"
            )
            s1.novi_cmd("set config int maxhopcount 10")
            s6.novi_cmd(
                "set config int monitor portno 3 ethdst 00:00:00:00:02:03 ethsrc 00:00:00:aa:aa:06 "
                "ipv4src 10.255.255.6 ipv4dst 10.255.255.254 udpsrc 6000 udpdst 5900 maxlen 320"
            )
            s6.novi_cmd("set config int maxhopcount 10")
        elif os.environ.get("SWITCH_CLASS") == "P4OfSwitch":
            s1.cmd(
                "p4ofagent set config int --of_port_no 3 --src_mac 00:00:00:aa:aa:01 --dst_mac 00:00:00:00:02:01 "
                "--src_ip 10.255.255.1 --dst_ip 10.255.255.254 --dst_udp 5900 --max_pkt_len 320"
            )
            s6.cmd(
                "p4ofagent set config int --of_port_no 3 --src_mac 00:00:00:aa:aa:06 --dst_mac 00:00:00:00:02:03 "
                "--src_ip 10.255.255.6 --dst_ip 10.255.255.254 --dst_udp 5900 --max_pkt_len 320"
            )
        else:
            pytest.fail(
                "Unsupported SWITCH_CLASS. Supported values: NoviSwitch, P4OfSwitch"
            )
        h2.cmd(
            f"python3 {self.SCRIPTS_DIR}/int_collector.py -i h2-eth1 -i h2-eth3 "
            f">{self.INT_COLLECTOR_LOG} 2>&1 &"
        )
        self.on_teardown(h2, f"kill {h2.lastPid}")

    def assert_int_flow_actions_on_paths(self, evc_id):
        """``assert_int_flow_actions`` with the hops read off the EVC's paths."""
        evc = self.get_evc(evc_id)
        hops = set()
        for key in ("current_path", "failover_path"):
            links = self.path_links(evc.get(key, []))
            if links:
                hops.update(self.path_dpids(links, self.DPID_S1)[1:-1])
        self.assert_int_flow_actions(
            evc_id, [self.DPID_S1, self.DPID_S6], hop_dpids=sorted(hops)
        )

    def validate_switch_flows(self, evc_id, expected_counts):
        """
        Validates flow counts across switches, split by cookie owner.

        expected_counts: dict mapping a switch name to a
        ``FlowCounts(mef=..., int=...)``. Keeping the two
        apart matters: a single ``cookie=0xa.`` regex conflates mef_eline (0xaa)
        with telemetry_int (0xa8), so a regression that drops every INT flow
        while duplicating mef flows would go unnoticed.
        """
        return self.assert_evc_flow_counts(self.switches, evc_id, expected_counts)

    def send_tcp_udp(self, src, dst):
        """Send one TCP and one UDP packet to port 80, the INT flows' match."""
        for udp in ("", " -u"):
            src.cmd(
                f"python3 {self.SCRIPTS_DIR}/sendp.py -i {src.test_intf} "
                f"-s 127.0.0.1 -d {dst.test_ip} -c1 -p 80{udp}"
            )

    @staticmethod
    def captured_tcp_udp(host):
        """Return ``(n_tcp, n_udp)`` packets to port 80 in the host's capture."""
        lines = [
            line
            for line in host.cmd(f"cat {host.capture_log}").splitlines()
            if f"> {host.test_ip}.80:" in line
        ]
        n_udp = sum("UDP," in line for line in lines)
        return len(lines) - n_udp, n_udp

    def assert_traffic(self, host_a, host_z, reports, timeout=30):
        """Send TCP and UDP both ways and check delivery and the INT reports.

        ``reports`` maps a collector key such as ``"ip_dst=10.1.98.3
        tcp_dport=80"`` to its INT stack, and must match exactly; ``{}``
        asserts there are none. The packets are resent until all of them are
        through, since the capture and collector may not be listening yet and
        INT may still be converging, but never more than once per round, so a
        duplicate still shows up as more packets than were sent.
        """
        hosts = (host_a, host_z)
        for src, dst in (hosts, hosts[::-1]):
            result = src.cmd(f"ping -c1 -W2 {dst.test_ip}")
            assert ", 0% packet loss," in result, result
        h2 = self.net.net.get("h2")
        h2.cmd(f"truncate -s0 {self.INT_COLLECTOR_LOG}")
        for host in hosts:
            host.cmd(f"truncate -s0 {host.capture_log}")

        deadline = time.time() + timeout
        rounds = 0
        while True:
            for src, dst in (hosts, hosts[::-1]):
                self.send_tcp_udp(src, dst)
            rounds += 1
            time.sleep(2)
            captured = {host.name: self.captured_tcp_udp(host) for host in hosts}
            for host in hosts:
                assert max(captured[host.name]) <= rounds, (
                    f"{host.name} received more packets than were sent in "
                    f"{rounds} rounds: {captured}"
                )
            delivered = all(min(counts) for counts in captured.values())
            int_pkts = self.parse_int_collector(
                h2.cmd(f"cat {self.INT_COLLECTOR_LOG}")
            )
            if delivered and (not reports or int_pkts == reports):
                break
            if time.time() >= deadline:
                raise AssertionError(
                    f"traffic never fully went through after {rounds} rounds.\n"
                    f"  captured (tcp, udp): {captured}\n"
                    f"  expected reports: {reports}\n  INT reports: {int_pkts}"
                )
        if not reports:
            # the sink reports as it delivers, so by now any report has landed
            assert int_pkts == {}, int_pkts

    def test_001_dynamic_evc_without_proxy(self):
        # pylint: disable=too-many-locals, too-many-statements
        """Test enabling INT on a dynamic EVC without proxy port."""
        h1, h3 = self.net.net.get("h1", "h3")

        evc_id = self.create_evc(198)
        self.wait_evc_active(evc_id)

        self.config_host_ip_vlan(h1, "10.1.98.1", 198)
        self.config_host_ip_vlan(h3, "10.1.98.3", 198)
        self.start_capture(h1)
        self.start_capture(h3)
        self.start_int_collector()

        expected_current = [
            ["00:00:00:00:00:00:00:01:7", "00:00:00:00:00:00:00:06:7"],
        ]
        expected_failover = [
            ["00:00:00:00:00:00:00:01:5", "00:00:00:00:00:00:00:05:5"],
            ["00:00:00:00:00:00:00:05:8", "00:00:00:00:00:00:00:06:8"],
        ]
        self.wait_evc_paths(
            evc_id, current=expected_current, failover=expected_failover
        )

        # no INT yet, so the traffic must go through without any report
        self.assert_traffic(h1, h3, {})

        # check flows
        # s1:
        #  - mef_eline: 2 current_path + 1 failover_path
        # s5:
        #  - mef_eline: 2 failover_path
        # s6:
        #  - mef_eline: 2 current_path + 1 failover_path
        self.validate_switch_flows(
            evc_id,
            {
                "s1": FlowCounts(mef=3, int=0),
                "s2": FlowCounts(mef=0, int=0),
                "s3": FlowCounts(mef=0, int=0),
                "s4": FlowCounts(mef=0, int=0),
                "s5": FlowCounts(mef=2, int=0),
                "s6": FlowCounts(mef=3, int=0),
            },
        )

        # enable INT
        response = self.int_enable([evc_id])
        assert response.status_code == 201, response.text
        self.wait_int_enabled_up(evc_id)

        self.assert_traffic(
            h1,
            h3,
            {
                "ip_dst=10.1.98.3 tcp_dport=80": [
                    "sw_id=0x1,ig_port=1,eg_port=7,queue=0",
                ],
                "ip_dst=10.1.98.3 udp_dport=80": [
                    "sw_id=0x1,ig_port=1,eg_port=7,queue=0",
                ],
                "ip_dst=10.1.98.1 tcp_dport=80": [
                    "sw_id=0x6,ig_port=1,eg_port=7,queue=0",
                ],
                "ip_dst=10.1.98.1 udp_dport=80": [
                    "sw_id=0x6,ig_port=1,eg_port=7,queue=0",
                ],
            },
        )

        # check flows
        # s1:
        #  - mef_eline: 2 current_path + 1 failover_path
        #  - telemetry_int: 6 current_path (4 table0 2 tab2) + 3 failover_path (2 tab0 + 1 tab2)
        # s5:
        #  - mef_eline: 2 failover_path
        #  - telemetry_int: 4 failover_path
        # s6:
        #  - mef_eline: 2 current_path + 1 failover_path
        #  - telemetry_int: 6 current_path (4 tab0 2 tab2) + 3 failover_path (2 tab0 + 1 tab2)
        self.validate_switch_flows(
            evc_id,
            {
                "s1": FlowCounts(mef=3, int=9),
                "s2": FlowCounts(mef=0, int=0),
                "s3": FlowCounts(mef=0, int=0),
                "s4": FlowCounts(mef=0, int=0),
                "s5": FlowCounts(mef=2, int=4),
                "s6": FlowCounts(mef=3, int=9),
            },
        )

        #####################################################
        ## simulate link down on current path: s1:7 -- s6:7
        #####################################################
        self.net.net.configLinkStatus("s1", "s6", "down")
        self.net.wait_kytos_links("s1", "s6", status="DOWN")

        expected_current = [
            ["00:00:00:00:00:00:00:01:5", "00:00:00:00:00:00:00:05:5"],
            ["00:00:00:00:00:00:00:05:8", "00:00:00:00:00:00:00:06:8"],
        ]
        expected_failover = [
            ["00:00:00:00:00:00:00:01:6", "00:00:00:00:00:00:00:02:6"],
            ["00:00:00:00:00:00:00:02:5", "00:00:00:00:00:00:00:06:5"],
        ]
        self.wait_evc_paths(
            evc_id, current=expected_current, failover=expected_failover
        )

        self.assert_traffic(
            h1,
            h3,
            {
                "ip_dst=10.1.98.3 tcp_dport=80": [
                    "sw_id=0x5,ig_port=5,eg_port=8,queue=0",
                    "sw_id=0x1,ig_port=1,eg_port=5,queue=0",
                ],
                "ip_dst=10.1.98.3 udp_dport=80": [
                    "sw_id=0x5,ig_port=5,eg_port=8,queue=0",
                    "sw_id=0x1,ig_port=1,eg_port=5,queue=0",
                ],
                "ip_dst=10.1.98.1 tcp_dport=80": [
                    "sw_id=0x5,ig_port=8,eg_port=5,queue=0",
                    "sw_id=0x6,ig_port=1,eg_port=8,queue=0",
                ],
                "ip_dst=10.1.98.1 udp_dport=80": [
                    "sw_id=0x5,ig_port=8,eg_port=5,queue=0",
                    "sw_id=0x6,ig_port=1,eg_port=8,queue=0",
                ],
            },
        )

        # check flows
        # s1:
        #  - mef_eline: 2 current_path + 1 failover_path
        #  - telemetry_int: 6 current_path (4 tab0 2 tab2) + 3 failover_path (2 tab0 + 1 tab2)
        # s2:
        #  - mef_eline: 2 failover_path
        #  - telemetry_int: 4 failover_path
        # s5:
        #  - mef_eline: 2 current_path
        #  - telemetry_int: 4 current_path
        # s6:
        #  - mef_eline: 2 current_path + 1 failover_path
        #  - telemetry_int: 6 current_path (4 tab0 2 tab2) + 3 failover_path (2 tab0 + 1 tab2)
        self.validate_switch_flows(
            evc_id,
            {
                "s1": FlowCounts(mef=3, int=9),
                "s2": FlowCounts(mef=2, int=4),
                "s3": FlowCounts(mef=0, int=0),
                "s4": FlowCounts(mef=0, int=0),
                "s5": FlowCounts(mef=2, int=4),
                "s6": FlowCounts(mef=3, int=9),
            },
        )

        #####################################################
        ## simulate link down on current path: s1:5 -- s5:5
        #####################################################
        self.net.net.configLinkStatus("s1", "s5", "down")
        self.net.wait_kytos_links("s1", "s5", status="DOWN")

        expected_current = [
            ["00:00:00:00:00:00:00:01:6", "00:00:00:00:00:00:00:02:6"],
            ["00:00:00:00:00:00:00:02:5", "00:00:00:00:00:00:00:06:5"],
        ]
        expected_failover = [
            ["00:00:00:00:00:00:00:01:6", "00:00:00:00:00:00:00:02:6"],
            ["00:00:00:00:00:00:00:02:3", "00:00:00:00:00:00:00:05:3"],
            ["00:00:00:00:00:00:00:05:8", "00:00:00:00:00:00:00:06:8"],
        ]
        self.wait_evc_paths(
            evc_id, current=expected_current, failover=expected_failover
        )

        self.assert_traffic(
            h1,
            h3,
            {
                "ip_dst=10.1.98.3 tcp_dport=80": [
                    "sw_id=0x2,ig_port=6,eg_port=5,queue=0",
                    "sw_id=0x1,ig_port=1,eg_port=6,queue=0",
                ],
                "ip_dst=10.1.98.3 udp_dport=80": [
                    "sw_id=0x2,ig_port=6,eg_port=5,queue=0",
                    "sw_id=0x1,ig_port=1,eg_port=6,queue=0",
                ],
                "ip_dst=10.1.98.1 tcp_dport=80": [
                    "sw_id=0x2,ig_port=5,eg_port=6,queue=0",
                    "sw_id=0x6,ig_port=1,eg_port=5,queue=0",
                ],
                "ip_dst=10.1.98.1 udp_dport=80": [
                    "sw_id=0x2,ig_port=5,eg_port=6,queue=0",
                    "sw_id=0x6,ig_port=1,eg_port=5,queue=0",
                ],
            },
        )

        # check flows
        # s1:
        #  - mef_eline: 2 current_path + 1 failover_path
        #  - telemetry_int: 6 current_path (4 tab0 2 tab2) + 3 failover_path (2 tab0 + 1 tab2)
        # s2:
        #  - mef_eline: 2 current_path + 2 failover_path
        #  - telemetry_int: 4 current_path + 4 failover_path
        # s5:
        #  - mef_eline: 2 current_path
        #  - telemetry_int: 4 current_path
        # s6:
        #  - mef_eline: 2 current_path + 1 failover_path
        #  - telemetry_int: 6 current_path (4 tab0 2 tab2) + 3 failover_path (2 tab0 + 1 tab2)
        self.validate_switch_flows(
            evc_id,
            {
                "s1": FlowCounts(mef=3, int=9),
                "s2": FlowCounts(mef=4, int=8),
                "s3": FlowCounts(mef=0, int=0),
                "s4": FlowCounts(mef=0, int=0),
                "s5": FlowCounts(mef=2, int=4),
                "s6": FlowCounts(mef=3, int=9),
            },
        )

        #####################################################
        ## simulate link down on current path: s2:5 -- s6:5
        #####################################################
        self.net.net.configLinkStatus("s2", "s6", "down")
        self.net.wait_kytos_links("s2", "s6", status="DOWN")

        expected_current = [
            ["00:00:00:00:00:00:00:01:6", "00:00:00:00:00:00:00:02:6"],
            ["00:00:00:00:00:00:00:02:3", "00:00:00:00:00:00:00:05:3"],
            ["00:00:00:00:00:00:00:05:8", "00:00:00:00:00:00:00:06:8"],
        ]
        expected_failover = [
            ["00:00:00:00:00:00:00:01:6", "00:00:00:00:00:00:00:02:6"],
            ["00:00:00:00:00:00:00:02:4", "00:00:00:00:00:00:00:03:4"],
            ["00:00:00:00:00:00:00:03:6", "00:00:00:00:00:00:00:04:6"],
            ["00:00:00:00:00:00:00:04:7", "00:00:00:00:00:00:00:05:7"],
            ["00:00:00:00:00:00:00:05:9", "00:00:00:00:00:00:00:06:9"],
        ]
        self.wait_evc_paths(
            evc_id, current=expected_current, failover=expected_failover
        )

        self.assert_traffic(
            h1,
            h3,
            {
                "ip_dst=10.1.98.3 tcp_dport=80": [
                    "sw_id=0x5,ig_port=3,eg_port=8,queue=0",
                    "sw_id=0x2,ig_port=6,eg_port=3,queue=0",
                    "sw_id=0x1,ig_port=1,eg_port=6,queue=0",
                ],
                "ip_dst=10.1.98.3 udp_dport=80": [
                    "sw_id=0x5,ig_port=3,eg_port=8,queue=0",
                    "sw_id=0x2,ig_port=6,eg_port=3,queue=0",
                    "sw_id=0x1,ig_port=1,eg_port=6,queue=0",
                ],
                "ip_dst=10.1.98.1 tcp_dport=80": [
                    "sw_id=0x2,ig_port=3,eg_port=6,queue=0",
                    "sw_id=0x5,ig_port=8,eg_port=3,queue=0",
                    "sw_id=0x6,ig_port=1,eg_port=8,queue=0",
                ],
                "ip_dst=10.1.98.1 udp_dport=80": [
                    "sw_id=0x2,ig_port=3,eg_port=6,queue=0",
                    "sw_id=0x5,ig_port=8,eg_port=3,queue=0",
                    "sw_id=0x6,ig_port=1,eg_port=8,queue=0",
                ],
            },
        )

        # check flows
        # s1:
        #  - mef_eline: 2 current_path + 1 failover_path
        #  - telemetry_int: 6 current_path (4 tab0 2 tab2) + 3 failover_path (2 tab0 + 1 tab2)
        # s2:
        #  - mef_eline: 2 current_path + 2 failover_path
        #  - telemetry_int: 4 current_path + 4 failover_path
        # s3:
        #  - mef_eline: 2 failover_path
        #  - telemetry_int: 4 failover_path
        # s4:
        #  - mef_eline: 2 failover_path
        #  - telemetry_int: 4 failover_path
        # s5:
        #  - mef_eline: 2 current_path + 2 failover
        #  - telemetry_int: 4 current_path + 4 failover
        # s6:
        #  - mef_eline: 2 current_path + 1 failover_path
        #  - telemetry_int: 6 current_path (4 tab0 2 tab2) + 3 failover_path (2 tab0 + 1 tab2)
        self.validate_switch_flows(
            evc_id,
            {
                "s1": FlowCounts(mef=3, int=9),
                "s2": FlowCounts(mef=4, int=8),
                "s3": FlowCounts(mef=2, int=4),
                "s4": FlowCounts(mef=2, int=4),
                "s5": FlowCounts(mef=4, int=8),
                "s6": FlowCounts(mef=3, int=9),
            },
        )

        #####################################################
        ## simulate link down on current path: s5:8 -- s6:8
        #####################################################
        self.net.net.configLinkStatus("s5", "s6", "down", port1=8, port2=8)
        self.net.wait_kytos_links("s5", "s6", port1=8, port2=8, status="DOWN")

        expected_current = [
            ["00:00:00:00:00:00:00:01:6", "00:00:00:00:00:00:00:02:6"],
            ["00:00:00:00:00:00:00:02:4", "00:00:00:00:00:00:00:03:4"],
            ["00:00:00:00:00:00:00:03:6", "00:00:00:00:00:00:00:04:6"],
            ["00:00:00:00:00:00:00:04:7", "00:00:00:00:00:00:00:05:7"],
            ["00:00:00:00:00:00:00:05:9", "00:00:00:00:00:00:00:06:9"],
        ]
        expected_failover = [
            ["00:00:00:00:00:00:00:01:6", "00:00:00:00:00:00:00:02:6"],
            ["00:00:00:00:00:00:00:02:3", "00:00:00:00:00:00:00:05:3"],
            ["00:00:00:00:00:00:00:05:9", "00:00:00:00:00:00:00:06:9"],
        ]
        self.wait_evc_paths(
            evc_id, current=expected_current, failover=expected_failover
        )

        self.assert_traffic(
            h1,
            h3,
            {
                "ip_dst=10.1.98.3 tcp_dport=80": [
                    "sw_id=0x5,ig_port=7,eg_port=9,queue=0",
                    "sw_id=0x4,ig_port=6,eg_port=7,queue=0",
                    "sw_id=0x3,ig_port=4,eg_port=6,queue=0",
                    "sw_id=0x2,ig_port=6,eg_port=4,queue=0",
                    "sw_id=0x1,ig_port=1,eg_port=6,queue=0",
                ],
                "ip_dst=10.1.98.3 udp_dport=80": [
                    "sw_id=0x5,ig_port=7,eg_port=9,queue=0",
                    "sw_id=0x4,ig_port=6,eg_port=7,queue=0",
                    "sw_id=0x3,ig_port=4,eg_port=6,queue=0",
                    "sw_id=0x2,ig_port=6,eg_port=4,queue=0",
                    "sw_id=0x1,ig_port=1,eg_port=6,queue=0",
                ],
                "ip_dst=10.1.98.1 tcp_dport=80": [
                    "sw_id=0x2,ig_port=4,eg_port=6,queue=0",
                    "sw_id=0x3,ig_port=6,eg_port=4,queue=0",
                    "sw_id=0x4,ig_port=7,eg_port=6,queue=0",
                    "sw_id=0x5,ig_port=9,eg_port=7,queue=0",
                    "sw_id=0x6,ig_port=1,eg_port=9,queue=0",
                ],
                "ip_dst=10.1.98.1 udp_dport=80": [
                    "sw_id=0x2,ig_port=4,eg_port=6,queue=0",
                    "sw_id=0x3,ig_port=6,eg_port=4,queue=0",
                    "sw_id=0x4,ig_port=7,eg_port=6,queue=0",
                    "sw_id=0x5,ig_port=9,eg_port=7,queue=0",
                    "sw_id=0x6,ig_port=1,eg_port=9,queue=0",
                ],
            },
        )

        # check flows
        # s1:
        #  - mef_eline: 2 current_path + 1 failover_path
        #  - telemetry_int: 6 current_path (4 tab0 2 tab2) + 3 failover_path (2 tab0 + 1 tab2)
        # s2:
        #  - mef_eline: 2 current_path + 2 failover_path
        #  - telemetry_int: 4 current_path + 4 failover_path
        # s3:
        #  - mef_eline: 2 current_path
        #  - telemetry_int: 4 current_path
        # s4:
        #  - mef_eline: 2 current_path
        #  - telemetry_int: 4 current_path
        # s5:
        #  - mef_eline: 2 current_path + 2 failover
        #  - telemetry_int: 4 current_path + 4 failover
        # s6:
        #  - mef_eline: 2 current_path + 1 failover_path
        #  - telemetry_int: 6 current_path (4 tab0 2 tab2) + 3 failover_path (2 tab0 + 1 tab2)
        self.validate_switch_flows(
            evc_id,
            {
                "s1": FlowCounts(mef=3, int=9),
                "s2": FlowCounts(mef=4, int=8),
                "s3": FlowCounts(mef=2, int=4),
                "s4": FlowCounts(mef=2, int=4),
                "s5": FlowCounts(mef=4, int=8),
                "s6": FlowCounts(mef=3, int=9),
            },
        )

        #####################################################
        ## simulate link down on current path: s2:4 -- s3:4
        #####################################################
        self.net.net.configLinkStatus("s2", "s3", "down")
        self.net.wait_kytos_links("s2", "s3", status="DOWN")

        expected_current = [
            ["00:00:00:00:00:00:00:01:6", "00:00:00:00:00:00:00:02:6"],
            ["00:00:00:00:00:00:00:02:3", "00:00:00:00:00:00:00:05:3"],
            ["00:00:00:00:00:00:00:05:9", "00:00:00:00:00:00:00:06:9"],
        ]
        expected_failover = []
        self.wait_evc_paths(
            evc_id, current=expected_current, failover=expected_failover
        )

        self.assert_traffic(
            h1,
            h3,
            {
                "ip_dst=10.1.98.3 tcp_dport=80": [
                    "sw_id=0x5,ig_port=3,eg_port=9,queue=0",
                    "sw_id=0x2,ig_port=6,eg_port=3,queue=0",
                    "sw_id=0x1,ig_port=1,eg_port=6,queue=0",
                ],
                "ip_dst=10.1.98.3 udp_dport=80": [
                    "sw_id=0x5,ig_port=3,eg_port=9,queue=0",
                    "sw_id=0x2,ig_port=6,eg_port=3,queue=0",
                    "sw_id=0x1,ig_port=1,eg_port=6,queue=0",
                ],
                "ip_dst=10.1.98.1 tcp_dport=80": [
                    "sw_id=0x2,ig_port=3,eg_port=6,queue=0",
                    "sw_id=0x5,ig_port=9,eg_port=3,queue=0",
                    "sw_id=0x6,ig_port=1,eg_port=9,queue=0",
                ],
                "ip_dst=10.1.98.1 udp_dport=80": [
                    "sw_id=0x2,ig_port=3,eg_port=6,queue=0",
                    "sw_id=0x5,ig_port=9,eg_port=3,queue=0",
                    "sw_id=0x6,ig_port=1,eg_port=9,queue=0",
                ],
            },
        )

        # check flows
        # s1:
        #  - mef_eline: 2 current_path
        #  - telemetry_int: 6 current_path (4 tab0 2 tab2)
        # s2:
        #  - mef_eline: 2 current_path
        #  - telemetry_int: 4 current_path
        # s5:
        #  - mef_eline: 2 current_path
        #  - telemetry_int: 4 current_path
        # s6:
        #  - mef_eline: 2 current_path
        #  - telemetry_int: 6 current_path (4 tab0 2 tab2)
        self.validate_switch_flows(
            evc_id,
            {
                "s1": FlowCounts(mef=2, int=6),
                "s2": FlowCounts(mef=2, int=4),
                "s3": FlowCounts(mef=0, int=0),
                "s4": FlowCounts(mef=0, int=0),
                "s5": FlowCounts(mef=2, int=4),
                "s6": FlowCounts(mef=2, int=6),
            },
        )

        #####################################################
        ## simulate link down on current path: s5:9 -- s6:9
        #####################################################
        self.net.net.configLinkStatus("s5", "s6", "down", port1=9, port2=9)
        self.net.wait_kytos_links("s5", "s6", port1=9, port2=9, status="DOWN")

        self.wait_evc_paths(evc_id, current=[], failover=[])

        # test ping and flows
        result = h1.cmd("ping -c1 10.1.98.3")
        assert ", 100% packet loss," in result

        # check flows
        self.validate_switch_flows(evc_id, self.NO_FLOWS)

        #####################################################
        ## simulate link UP on s1 -- s6 to check if the EVC will recover
        #####################################################
        self.net.net.configLinkStatus("s1", "s6", "up")
        self.net.wait_kytos_links("s1", "s6", status="UP")

        expected_current = [
            ["00:00:00:00:00:00:00:01:7", "00:00:00:00:00:00:00:06:7"],
        ]
        expected_failover = []
        self.wait_evc_paths(
            evc_id, current=expected_current, failover=expected_failover
        )

        self.assert_traffic(
            h1,
            h3,
            {
                "ip_dst=10.1.98.3 tcp_dport=80": [
                    "sw_id=0x1,ig_port=1,eg_port=7,queue=0",
                ],
                "ip_dst=10.1.98.3 udp_dport=80": [
                    "sw_id=0x1,ig_port=1,eg_port=7,queue=0",
                ],
                "ip_dst=10.1.98.1 tcp_dport=80": [
                    "sw_id=0x6,ig_port=1,eg_port=7,queue=0",
                ],
                "ip_dst=10.1.98.1 udp_dport=80": [
                    "sw_id=0x6,ig_port=1,eg_port=7,queue=0",
                ],
            },
        )

        # check flows
        # s1:
        #  - mef_eline: 2 current_path
        #  - telemetry_int: 6 current_path (4 tab0 2 tab2)
        # s5:
        #  - mef_eline: 2 current_path
        #  - telemetry_int: 4 current_path
        # s6:
        #  - mef_eline: 2 current_path
        #  - telemetry_int: 6 current_path (4 tab0 2 tab2)
        self.validate_switch_flows(
            evc_id,
            {
                "s1": FlowCounts(mef=2, int=6),
                "s2": FlowCounts(mef=0, int=0),
                "s3": FlowCounts(mef=0, int=0),
                "s4": FlowCounts(mef=0, int=0),
                "s5": FlowCounts(mef=0, int=0),
                "s6": FlowCounts(mef=2, int=6),
            },
        )

    def test_010_shape_evpl_symmetric_vlan(self):
        """Dynamic EVPL, same VLAN on both UNIs, no proxy port."""
        evc_id = self.create_evc(100)
        self.wait_evc_active(evc_id)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=self.BACKUP)

        self.validate_switch_flows(
            evc_id,
            {
                "s1": FlowCounts(mef=3, int=0),
                "s2": FlowCounts(mef=0, int=0),
                "s3": FlowCounts(mef=0, int=0),
                "s4": FlowCounts(mef=0, int=0),
                "s5": FlowCounts(mef=2, int=0),
                "s6": FlowCounts(mef=3, int=0),
            },
        )

        self.enable_int_and_wait_up(evc_id)

        self.validate_switch_flows(
            evc_id,
            {
                "s1": FlowCounts(mef=3, int=9),
                "s2": FlowCounts(mef=0, int=0),
                "s3": FlowCounts(mef=0, int=0),
                "s4": FlowCounts(mef=0, int=0),
                "s5": FlowCounts(mef=2, int=4),
                "s6": FlowCounts(mef=3, int=9),
            },
        )
        self.assert_int_flows_match_expected(evc_id, self.switches)
        self.assert_int_flow_actions(
            evc_id, [self.DPID_S1, self.DPID_S6], hop_dpids=[self.DPID_S5]
        )
        self.assert_int_consistent(evc_id)

        by_table = self.count_evc_flows_by_table(self.switches[0], evc_id)
        assert by_table == self.EVPL_DYNAMIC_TABLES, by_table

        assert evc_id in self.int_list_evcs()
        assert self.int_compare() == [], self.int_compare()

        self.assert_int_trace_matches_control(
            self.DPID_S1, 1, 100, [self.DPID_S1, self.DPID_S6]
        )
        self.assert_int_trace_matches_control(
            self.DPID_S6, 1, 100, [self.DPID_S6, self.DPID_S1]
        )

    def test_015_shape_evpl_asymmetric_vlan(self):
        """Dynamic EVPL with different VLANs on each UNI (VLAN translation).

        Asymmetric VLANs make ``utils.has_vlan_translation`` true, so the EVC
        is not QinQ. That only changes the proxy-port sink builder, but it does
        change the mef_eline flows the INT flows are derived from, so the shape
        is worth pinning on its own.
        """
        evc_id = self.create_evc(200, tag_a=200, tag_z=201)
        self.wait_evc_active(evc_id)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=self.BACKUP)

        self.enable_int_and_wait_up(evc_id)

        self.validate_switch_flows(
            evc_id,
            {
                "s1": FlowCounts(mef=3, int=9),
                "s2": FlowCounts(mef=0, int=0),
                "s3": FlowCounts(mef=0, int=0),
                "s4": FlowCounts(mef=0, int=0),
                "s5": FlowCounts(mef=2, int=4),
                "s6": FlowCounts(mef=3, int=9),
            },
        )
        self.assert_int_flows_match_expected(evc_id, self.switches)
        self.assert_int_flow_actions(
            evc_id, [self.DPID_S1, self.DPID_S6], hop_dpids=[self.DPID_S5]
        )
        self.assert_int_consistent(evc_id)

        control, int_result = self.assert_int_trace_matches_control(
            self.DPID_S1, 1, 200, [self.DPID_S1, self.DPID_S6]
        )
        assert control[-1]["out"]["vlan"] == 201, control
        assert int_result[-1]["out"]["vlan"] == 201, int_result

        control, int_result = self.assert_int_trace_matches_control(
            self.DPID_S6, 1, 201, [self.DPID_S6, self.DPID_S1]
        )
        assert control[-1]["out"]["vlan"] == 200, control
        assert int_result[-1]["out"]["vlan"] == 200, int_result

    def test_020_shape_evpl_single_static_path(self):
        """EVPL with a single static primary_path and no backup.

        With no failover_path the INT flow count is strictly current_path only
        -- a tighter assertion than any dynamic EVC can give, because nothing
        is pre-provisioned on a second path.
        """
        evc_id = self.create_evc(
            110, dynamic_backup_path=False, primary_path=self.path_payload(self.PRIMARY)
        )
        self.wait_evc_active(evc_id)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=[])

        self.enable_int_and_wait_up(evc_id)

        self.validate_switch_flows(evc_id, self.STATIC_PRIMARY_FLOWS)
        self.assert_int_flows_match_expected(evc_id, self.switches)
        self.assert_int_flow_actions(evc_id, [self.DPID_S1, self.DPID_S6])
        self.assert_int_consistent(evc_id)
        by_table = self.count_evc_flows_by_table(self.switches[0], evc_id)
        assert by_table == self.EVPL_STATIC_TABLES, by_table

        self.assert_int_trace_matches_control(
            self.DPID_S1, 1, 110, [self.DPID_S1, self.DPID_S6]
        )
        self.assert_int_trace_matches_control(
            self.DPID_S6, 1, 110, [self.DPID_S6, self.DPID_S1]
        )

    def test_025_shape_evpl_dual_static_paths(self):
        """EVPL with both a static primary_path and a static backup_path.

        With EP041 the backup is a standby, so it gets INT sink and hop
        flows, while the INT source still outputs to the primary.
        """
        evc_id = self.create_evc(
            115,
            dynamic_backup_path=False,
            primary_path=self.path_payload(self.PRIMARY),
            backup_path=self.path_payload(self.BACKUP),
        )
        self.wait_evc_active(evc_id)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=[])
        self.validate_switch_flows(evc_id, self.mef_only(self.STATIC_DUAL_FLOWS))

        self.enable_int_and_wait_up(evc_id)

        self.validate_switch_flows(evc_id, self.STATIC_DUAL_FLOWS)
        self.assert_int_flows_match_expected(evc_id, self.switches)
        self.assert_int_flow_actions(
            evc_id, [self.DPID_S1, self.DPID_S6], hop_dpids=[self.DPID_S5]
        )
        self.assert_int_consistent(evc_id)
        self.wait_int_source_out_ports(evc_id, {self.DPID_S1: {7}, self.DPID_S6: {7}})
        by_table = self.count_evc_flows_by_table(self.switches[0], evc_id)
        assert by_table == self.EVPL_DUAL_STATIC_TABLES, by_table

        self.assert_int_trace_matches_control(
            self.DPID_S1, 1, 115, [self.DPID_S1, self.DPID_S6]
        )
        self.assert_int_trace_matches_control(
            self.DPID_S6, 1, 115, [self.DPID_S6, self.DPID_S1]
        )

    def test_030_shape_epl_single_static_path(self):
        """EPL (no tag on either UNI) with a single static primary_path.

        An EPL's UNI-ingress flow has no dl_vlan, so get_table_id maps the INT
        *source* table X flow to the ``epl`` group -- table 3. The sink is built
        from the NNI-ingress flow, which always carries the s-vlan, so it stays
        on table 2: the table group follows each flow's own match, not the EVC's
        shape. This is the first shape that reaches table 3 at all.
        """
        evc_id = self.create_evc(
            None,
            uni_a=self.UNI_A2,
            uni_z=self.UNI_Z2,
            dynamic_backup_path=False,
            primary_path=self.path_payload(self.PRIMARY),
        )
        self.wait_evc_active(evc_id)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=[])

        self.enable_int_and_wait_up(evc_id)

        self.validate_switch_flows(evc_id, self.STATIC_PRIMARY_FLOWS)
        self.assert_int_flows_match_expected(evc_id, self.switches)
        self.assert_int_flow_actions(evc_id, [self.DPID_S1, self.DPID_S6])
        self.assert_int_consistent(evc_id)

        for switch in (self.switches[0], self.switches[5]):
            by_table = self.count_evc_flows_by_table(switch, evc_id)
            assert by_table == self.EPL_STATIC_TABLES, f"{switch.name}: {by_table}"

        self.assert_int_trace_matches_control(
            self.DPID_S1, 2, None, [self.DPID_S1, self.DPID_S6]
        )
        self.assert_int_trace_matches_control(
            self.DPID_S6, 2, None, [self.DPID_S6, self.DPID_S1]
        )

        # the only proof the pipeline runs a table 3 INT source, not just
        # accepts it: s1 and s6 only report what carries INT metadata
        h1, h3 = self.net.net.get("h1", "h3")
        self.config_host_ip(h1, "10.2.0.1", 2)
        self.config_host_ip(h3, "10.2.0.3", 2)
        self.start_capture(h1)
        self.start_capture(h3)
        self.start_int_collector()
        to_z, to_a = ["sw_id=0x1,ig_port=2,eg_port=7,queue=0"], ["sw_id=0x6,ig_port=2,eg_port=7,queue=0"]
        self.assert_traffic(
            h1,
            h3,
            {
                "ip_dst=10.2.0.3 tcp_dport=80": to_z,
                "ip_dst=10.2.0.3 udp_dport=80": to_z,
                "ip_dst=10.2.0.1 tcp_dport=80": to_a,
                "ip_dst=10.2.0.1 udp_dport=80": to_a,
            },
        )

    def test_035_shape_epl_dual_static_paths(self):
        """EPL with both a static primary_path and a static backup_path.

        As test_025, plus the split table placement holds for the standby.
        """
        evc_id = self.create_evc(
            None,
            uni_a=self.UNI_A2,
            uni_z=self.UNI_Z2,
            dynamic_backup_path=False,
            primary_path=self.path_payload(self.PRIMARY),
            backup_path=self.path_payload(self.BACKUP),
        )
        self.wait_evc_active(evc_id)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=[])

        self.enable_int_and_wait_up(evc_id)

        self.validate_switch_flows(evc_id, self.STATIC_DUAL_FLOWS)
        self.assert_int_flows_match_expected(evc_id, self.switches)
        self.assert_int_flow_actions(
            evc_id, [self.DPID_S1, self.DPID_S6], hop_dpids=[self.DPID_S5]
        )
        self.assert_int_consistent(evc_id)
        for switch in (self.switches[0], self.switches[5]):
            by_table = self.count_evc_flows_by_table(switch, evc_id)
            assert by_table == self.EPL_DUAL_STATIC_TABLES, f"{switch.name}: {by_table}"
        assert set(self.count_evc_flows_by_table(self.switches[4], evc_id)) == {
            0
        }, self.count_evc_flows_by_table(self.switches[4], evc_id)

        self.assert_int_trace_matches_control(
            self.DPID_S1, 2, None, [self.DPID_S1, self.DPID_S6]
        )

    def test_040_shape_evpl_vlan_range(self):
        """EVPL with a VLAN range on both UNIs.

        A range produces a masked dl_vlan on the UNI-ingress flow, which
        get_table_id maps to the ``evpl_vlan_range`` group (table 3); as in
        test_030 the sink stays on table 2. It also produces more than one
        ingress flow per UNI, and the INT source builder turns each of those
        into three flows, so the totals come from expected_flows rather than
        from literals.
        """
        evc_id = self.create_evc(10, tag_a=[[10, 15]], tag_z=[[10, 15]])
        self.wait_evc_active(evc_id)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=self.BACKUP)

        mef_stored = self.get_stored_flows(self.mef_cookie_prefix, evc_id)
        uni_vlans = sorted(
            {
                str(flow["flow"]["match"].get("dl_vlan"))
                for flow in mef_stored.get(self.DPID_S1, [])
                if flow["flow"]["match"].get("in_port") == 1
            }
        )
        print(f"\nvlan range dl_vlan representation on s1 UNI: {uni_vlans}")

        self.enable_int_and_wait_up(evc_id)

        expected = self.assert_int_flows_match_expected(evc_id, self.switches)
        self.assert_int_consistent(evc_id)
        self.assert_int_flow_actions_on_paths(evc_id)
        by_table = {int(k): v for k, v in expected["count_table"].items()}
        assert by_table.get(3), f"vlan range INT flows did not use table 3: {by_table}"
        print(f"\nvlan range INT flow total: {expected['count_total']}")

        # same as test_030, for the evpl_vlan_range table 3 group
        h1, h3 = self.net.net.get("h1", "h3")
        self.config_host_ip_vlan(h1, "10.1.10.1", 10)
        self.config_host_ip_vlan(h3, "10.1.10.3", 10)
        self.start_capture(h1)
        self.start_capture(h3)
        self.start_int_collector()
        to_z, to_a = ["sw_id=0x1,ig_port=1,eg_port=7,queue=0"], ["sw_id=0x6,ig_port=1,eg_port=7,queue=0"]
        self.assert_traffic(
            h1,
            h3,
            {
                "ip_dst=10.1.10.3 tcp_dport=80": to_z,
                "ip_dst=10.1.10.3 udp_dport=80": to_z,
                "ip_dst=10.1.10.1 tcp_dport=80": to_a,
                "ip_dst=10.1.10.1 udp_dport=80": to_a,
            },
        )

    def test_045_shape_evpl_any(self):
        """EVPL with the special ``any`` tag on both UNIs.

        ``any`` is a fully masked dl_vlan, so get_table_id sends the INT source
        table X flow to the ``evpl_vlan_range`` group (table 3). The assertion that
        matters beyond placement is that the INT table 0 flows still carry
        dl_type/nw_proto on top of the wildcard VLAN match -- without that the
        INT flows would steal all traffic, not just TCP/UDP.
        """
        evc_id = self.create_evc(0, tag_a="any", tag_z="any")
        self.wait_evc_active(evc_id)

        self.enable_int_and_wait_up(evc_id)

        expected = self.assert_int_flows_match_expected(evc_id, self.switches)
        self.assert_int_consistent(evc_id)
        self.assert_int_flow_actions_on_paths(evc_id)
        by_table = {int(k): v for k, v in expected["count_table"].items()}
        assert by_table.get(3), f"'any' INT flows did not use table 3: {by_table}"

        int_stored = self.get_stored_flows(self.int_cookie_prefix, evc_id)
        table_0 = [
            flow
            for flows in int_stored.values()
            for flow in flows
            if flow["flow"]["table_id"] == 0
        ]
        assert table_0, int_stored
        for flow in table_0:
            match = flow["flow"]["match"]
            assert match.get("dl_type") == self.ipv4, flow
            assert match.get("nw_proto") in (self.tcp, self.udp), flow

    def test_050_shape_evpl_untagged(self):
        """EVPL with the special ``untagged`` tag on both UNIs.

        ``untagged`` is dl_vlan 0, which get_table_id also routes the INT
        source to the ``evpl_vlan_range`` group (table 3). No trace assertion:
        its trace schema only accepts dl_vlan 1-4095, so an untagged match
        cannot be expressed as a trace request.
        """
        evc_id = self.create_evc(0, tag_a="untagged", tag_z="untagged")
        self.wait_evc_active(evc_id)

        self.enable_int_and_wait_up(evc_id)

        expected = self.assert_int_flows_match_expected(evc_id, self.switches)
        self.assert_int_consistent(evc_id)
        self.assert_int_flow_actions_on_paths(evc_id)
        by_table = {int(k): v for k, v in expected["count_table"].items()}
        assert by_table.get(3), f"'untagged' INT flows did not use table 3: {by_table}"

    def test_055_shape_mixed_any_untagged(self):
        """EVPL with ``any`` on one UNI and ``untagged`` on the other.

        A cheap smoke test for the asymmetric special-tag combination
        mef_eline supports; the per-shape detail is already covered by 045/050.
        """
        evc_id = self.create_evc(0, tag_a="any", tag_z="untagged")
        self.wait_evc_active(evc_id)

        self.enable_int_and_wait_up(evc_id)
        self.assert_int_consistent(evc_id)
        self.assert_int_flows_match_expected(evc_id, self.switches)
        self.assert_int_flow_actions_on_paths(evc_id)
        assert evc_id in self.int_list_evcs()

    def down_link(self, node_a, node_b, port1=None, port2=None):
        """Bring a link down and wait for kytos to see it as DOWN."""
        self.net.net.configLinkStatus(node_a, node_b, "down", port1=port1, port2=port2)
        self.net.wait_kytos_links(
            node_a, node_b, port1=port1, port2=port2, status="DOWN"
        )

    def down_link_and_settle(self, evc_id, node_a, node_b, port1=None, port2=None):
        """Bring a link down and wait for the EVC to finish reacting to it.

        Downing the next link while telemetry_int is still installing the INT
        subset for the previous failover leaves stale hop flows behind: the
        install lands *after* ``remove_int_flows`` queried stored_flows, so the
        removal never saw them and nothing deletes them afterwards. Observed on
        s5 with 4 orphaned hop flows for a failover path that no longer existed.

        Real link flaps are not back-to-back, so settle between steps: wait for
        the paths to stop changing, then for INT to be consistent -- which is
        precisely the condition that the install has reached stored_flows.
        """
        self.down_link(node_a, node_b, port1=port1, port2=port2)

        deadline = time.time() + 90
        previous = None
        while time.time() < deadline:
            evc = self.get_evc(evc_id)
            snapshot = (
                self.path_links(evc.get("current_path", [])),
                self.path_links(evc.get("failover_path", [])),
            )
            if snapshot == previous:
                break
            previous = snapshot
            time.sleep(5)

        if previous and previous[0]:
            self.assert_int_consistent(evc_id)

    def up_link(self, node_a, node_b, port1=None, port2=None):
        """Bring a link up and wait for kytos to see it as UP."""
        self.net.net.configLinkStatus(node_a, node_b, "up", port1=port1, port2=port2)
        self.net.wait_kytos_links(node_a, node_b, port1=port1, port2=port2, status="UP")

    def test_100_converge_dyn_current_path_link_down(self):
        """Dynamic EVC: a current_path link goes down and the failover takes over.

        This is the fast path (``mef_eline.failover_link_down``): the failover
        flows are already installed, so telemetry_int only has to promote the
        INT subset rather than rebuild everything. The INT flows must end up
        exactly where expected_flows says they should be.
        """
        evc_id = self.create_int_evc(120)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=self.BACKUP)
        self.assert_int_consistent(evc_id)

        self.down_link("s1", "s6")
        self.wait_evc_paths(evc_id, current=self.BACKUP, failover=self.THIRD)

        self.validate_switch_flows(
            evc_id,
            {
                "s1": FlowCounts(mef=3, int=9),
                "s2": FlowCounts(mef=2, int=4),
                "s3": FlowCounts(mef=0, int=0),
                "s4": FlowCounts(mef=0, int=0),
                "s5": FlowCounts(mef=2, int=4),
                "s6": FlowCounts(mef=3, int=9),
            },
        )
        self.assert_int_flows_match_expected(evc_id, self.switches)
        self.assert_int_flow_actions(
            evc_id, [self.DPID_S1, self.DPID_S6], hop_dpids=[self.DPID_S5, self.DPID_S2]
        )
        self.assert_int_consistent(evc_id)
        self.assert_telemetry_metadata(evc_id, True, status="UP", status_reason=[])
        self.assert_int_trace_matches_control(
            self.DPID_S1, 1, 120, [self.DPID_S1, self.DPID_S5, self.DPID_S6]
        )

    def test_105_converge_dyn_failover_path_link_down(self):
        """Dynamic EVC: only the failover_path is hit, current_path is untouched.

        Exercises ``mef_eline.failover_old_path`` / ``failover_deployed``: the
        INT flows for the stale failover have to be removed and new ones
        installed, all while the EVC keeps forwarding. The replacement failover
        is not asserted literally because more than one equal-cost path exists
        -- what matters is that it changed and that INT stayed consistent.
        """
        evc_id = self.create_int_evc(125)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=self.BACKUP)

        self.down_link("s5", "s6", port1=8, port2=8)

        deadline = time.time() + 60
        while time.time() < deadline:
            failover = self.path_links(self.get_evc(evc_id)["failover_path"])
            if failover and failover != self.BACKUP:
                break
            time.sleep(2)
        else:
            raise AssertionError(
                f"failover_path never moved off {self.BACKUP}: "
                f"{self.path_links(self.get_evc(evc_id)['failover_path'])}"
            )

        self.wait_evc_paths(evc_id, current=self.PRIMARY)
        self.assert_int_flows_match_expected(evc_id, self.switches)
        self.assert_int_consistent(evc_id)
        self.assert_telemetry_metadata(evc_id, True, status="UP", status_reason=[])
        self.assert_int_trace_matches_control(
            self.DPID_S1, 1, 125, [self.DPID_S1, self.DPID_S6]
        )

    def test_110_converge_dyn_successive_link_downs(self):
        """Dynamic EVC: three successive link failures, re-checked each time.

        Each failure drives either a failover takeover or a full redeploy, and
        telemetry_int has to keep the INT flows aligned with whatever
        mef_eline settled on. Rather than hardcoding every intermediate path,
        this asserts the invariant that actually matters after each step: the
        installed INT flows equal telemetry_int's own expected_flows, the EVC
        is consistent, and both the control and INT trace reach the far UNI.
        """
        evc_id = self.create_int_evc(130)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=self.BACKUP)

        self.down_link("s1", "s6")
        self.wait_evc_paths(evc_id, current=self.BACKUP)

        for node_a, node_b in (("s1", "s5"), ("s2", "s6")):
            previous = self.path_links(self.get_evc(evc_id)["current_path"])
            self.down_link(node_a, node_b)

            # the EVC may never flip inactive during a takeover, so "active"
            # proves nothing; wait for current_path itself to move off the
            # path that just lost a link
            deadline = time.time() + 60
            while True:
                current = self.path_links(self.get_evc(evc_id)["current_path"])
                if current and current != previous:
                    break
                assert time.time() < deadline, (
                    f"current_path did not move after {node_a}--{node_b} went "
                    f"down: {current}"
                )
                time.sleep(2)
            self.wait_evc_active(evc_id)

            expected_dpids = self.path_dpids(current, self.DPID_S1)
            assert expected_dpids[-1] == self.DPID_S6, expected_dpids
            self.assert_int_flows_match_expected(evc_id, self.switches)
            self.assert_int_consistent(evc_id)
            self.assert_telemetry_metadata(evc_id, True, status="UP", status_reason=[])
            self.assert_int_trace_matches_control(self.DPID_S1, 1, 130, expected_dpids)

    def test_115_converge_dyn_no_path_left(self):
        """Dynamic EVC: every path is gone, so all flows must be withdrawn.

        When mef_eline cannot find any path it emits
        ``error_redeploy_link_down``, and telemetry_int removes the INT flows
        while deliberately leaving ``telemetry.enabled`` true -- INT is still
        requested, it just cannot be delivered.
        """
        evc_id = self.create_int_evc(135)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=self.BACKUP)

        for node_a, node_b in (("s1", "s6"), ("s1", "s5"), ("s1", "s2")):
            self.down_link_and_settle(evc_id, node_a, node_b)

        self.wait_evc_paths(evc_id, current=[], failover=[])
        self.assert_no_evc_flows(self.switches, evc_id)
        self.assert_telemetry_metadata(
            evc_id,
            True,
            status="DOWN",
            status_reason=["redeployed_link_down_no_path"],
        )
        self.assert_no_int_trace(self.DPID_S1, 1, 135, [self.DPID_S1, self.DPID_S6])

    @pytest.mark.xfail(
        reason="kytos-ng/telemetry_int#189: handle_failover_flows "
        "takes the EVC lock separately for its remove and its install, so a "
        "queued remove_int_flows (error_redeploy_link_down) runs in between "
        "and the failover INT install lands after the teardown. EP041 is "
        "expected to fix that part, since handle_partial_flows holds the lock "
        "across both, but INT flow mods are still only queued, so the "
        "teardown can miss an install flow_manager hasn't stored yet. "
        "strict=False because both need the timing to line up",
        strict=False,
    )
    def test_117_converge_dyn_back_to_back_link_downs(self):
        """Dynamic EVC: test_115 without settling between the link downs.

        ``down_link_and_settle`` is what keeps test_115 and test_120 green;
        this is the same walk with only kytos's own link-down wait in between,
        which is what left 4 orphaned hop flows on s5 when the settle wasn't
        there.
        """
        evc_id = self.create_int_evc(137)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=self.BACKUP)

        for node_a, node_b in (("s1", "s6"), ("s1", "s5"), ("s1", "s2")):
            self.down_link(node_a, node_b)

        self.wait_evc_paths(evc_id, current=[], failover=[])
        self.assert_no_evc_flows(self.switches, evc_id)
        self.assert_telemetry_metadata(
            evc_id,
            True,
            status="DOWN",
            status_reason=["redeployed_link_down_no_path"],
        )

    def test_120_converge_dyn_recovery_link_up(self):
        """Dynamic EVC: the EVC recovers once a link comes back up.

        The interesting part is that INT has to be reinstalled by the
        ``redeployed_link_up`` handler, from metadata alone -- the flows were
        all withdrawn while no path existed.
        """
        evc_id = self.create_int_evc(140)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=self.BACKUP)

        for node_a, node_b in (("s1", "s6"), ("s1", "s5"), ("s1", "s2")):
            self.down_link_and_settle(evc_id, node_a, node_b)
        self.wait_evc_paths(evc_id, current=[], failover=[])
        self.assert_no_evc_flows(self.switches, evc_id)

        self.up_link("s1", "s6")
        self.wait_evc_paths(evc_id, current=self.PRIMARY)

        self.assert_telemetry_metadata(evc_id, True, status="UP", status_reason=[])
        self.assert_int_flows_match_expected(evc_id, self.switches)
        self.assert_int_flow_actions(evc_id, [self.DPID_S1, self.DPID_S6])
        self.assert_int_consistent(evc_id)
        self.assert_int_trace_matches_control(
            self.DPID_S1, 1, 140, [self.DPID_S1, self.DPID_S6]
        )

    @pytest.mark.xfail(
        reason="suspected race, not filed yet: a failover_deployed handled "
        "before the enable's metadata write lands looks like it's dropped "
        "(has_int_enabled still false on the payload), leaving the failover "
        "INT flows uninstalled. strict=False because the timing doesn't "
        "always line up",
        strict=False,
    )
    def test_125_converge_dyn_enable_before_failover_provisioned(self):
        """Dynamic EVC: INT enabled while mef_eline is still provisioning.

        Every other test waits for the failover first (``create_int_evc``,
        ``wait_evc_failover_ready``). This one doesn't, which is also what an
        EVC created with ``telemetry_request`` does, since that enables on
        ``mef_eline.deployed``. Whatever the timing, the EVC has to end up
        with the failover INT flows installed.
        """
        evc_id = self.create_evc(145)
        self.wait_evc_active(evc_id)
        response = self.int_enable([evc_id])
        assert response.status_code == 201, response.text

        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=self.BACKUP)
        self.assert_telemetry_metadata(evc_id, True, status="UP", status_reason=[])
        self.validate_switch_flows(
            evc_id,
            {
                "s1": FlowCounts(mef=3, int=9),
                "s2": FlowCounts(mef=0, int=0),
                "s3": FlowCounts(mef=0, int=0),
                "s4": FlowCounts(mef=0, int=0),
                "s5": FlowCounts(mef=2, int=4),
                "s6": FlowCounts(mef=3, int=9),
            },
        )
        self.assert_int_consistent(evc_id)

    def wait_inactive_keeping_path(self, evc_id, timeout=90):
        """Wait until an EVC is inactive, keeps current_path and its flows settle."""
        evc = self.wait_evc_active(evc_id, active=False, timeout=timeout)
        assert evc["enabled"], evc
        assert evc["current_path"], (
            f"EVC {evc_id} lost its current_path on deactivation, EP041 keeps "
            f"it\n{self.dump_evc_state(evc_id)}"
        )
        self.evc_flows_settled(evc_id)
        return evc

    def assert_int_down_no_path(self, evc_id, counts):
        """Assert INT is DOWN with link_down_no_path and only the source was removed."""
        self.validate_switch_flows(evc_id, counts)
        self.assert_no_int_source(evc_id)
        self.assert_int_consistent(evc_id)
        self.assert_telemetry_metadata(
            evc_id, True, status="DOWN", status_reason=["link_down_no_path"]
        )

    def create_static_evc(self, vlan_id, primary, backup=None, dynamic=False, **kw):
        """Create a static EVC, wait for it to be active and return its id."""
        payload = {
            "dynamic_backup_path": dynamic,
            "primary_path": self.path_payload(primary),
        }
        if backup is not None:
            payload["backup_path"] = self.path_payload(backup)
        payload.update(kw)
        evc_id = self.create_evc(vlan_id, **payload)
        self.wait_evc_active(evc_id)
        return evc_id

    def create_static_int_evc(self, vlan_id, primary, backup=None, dynamic=False, **kw):
        """``create_static_evc`` plus INT enabled and UP."""
        evc_id = self.create_static_evc(vlan_id, primary, backup, dynamic, **kw)
        self.wait_evc_paths(evc_id, current=primary)
        self.evc_flows_settled(evc_id)
        self.enable_int_and_wait_up(evc_id)
        return evc_id

    def test_150_converge_static_single_path(self):
        """Single static EVC: link down deactivates it keeping its path, only
        the INT source is removed, then link up brings it back."""
        evc_id = self.create_int_evc(
            150, dynamic_backup_path=False, primary_path=self.path_payload(self.PRIMARY)
        )
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=[])
        self.validate_switch_flows(evc_id, self.STATIC_PRIMARY_FLOWS)

        self.down_link("s1", "s6")
        self.wait_inactive_keeping_path(evc_id)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=[])

        self.assert_int_down_no_path(evc_id, self.STATIC_PRIMARY_INACTIVE_FLOWS)
        self.assert_no_int_trace(self.DPID_S1, 1, 150, [self.DPID_S1, self.DPID_S6])

        self.up_link("s1", "s6")
        self.wait_evc_active(evc_id)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=[])

        self.assert_telemetry_metadata(evc_id, True, status="UP", status_reason=[])
        self.validate_switch_flows(evc_id, self.STATIC_PRIMARY_FLOWS)
        self.assert_int_flow_actions(evc_id, [self.DPID_S1, self.DPID_S6])
        self.assert_int_consistent(evc_id)
        self.assert_int_trace_matches_control(
            self.DPID_S1, 1, 150, [self.DPID_S1, self.DPID_S6]
        )

    def test_155_converge_static_dual_paths(self):
        """Dual static EVC: swap to backup, full failure, backup up, primary up,
        ending with every flow as it was initially."""
        evc_id = self.create_static_int_evc(155, self.PRIMARY, self.BACKUP)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=[])
        self.validate_switch_flows(evc_id, self.STATIC_DUAL_FLOWS)
        self.assert_int_consistent(evc_id)
        self.wait_int_source_out_ports(evc_id, {self.DPID_S1: {7}, self.DPID_S6: {7}})
        mef_before = self.flow_keys(self.mef_cookie_prefix, evc_id)
        int_before = self.flow_keys(self.int_cookie_prefix, evc_id)

        self.down_link("s1", "s6")
        self.wait_evc_paths(evc_id, current=self.BACKUP, failover=[])
        self.wait_int_source_out_ports(evc_id, {self.DPID_S1: {5}, self.DPID_S6: {8}})
        self.evc_flows_settled(evc_id)

        self.validate_switch_flows(evc_id, self.STATIC_DUAL_FLOWS)
        self.assert_only_uni_ingress_moved(
            evc_id, mef_before, self.flow_keys(self.mef_cookie_prefix, evc_id)
        )
        self.assert_only_uni_ingress_moved(
            evc_id, int_before, self.flow_keys(self.int_cookie_prefix, evc_id)
        )
        self.assert_int_flows_match_expected(evc_id, self.switches)
        self.assert_int_flow_actions(
            evc_id, [self.DPID_S1, self.DPID_S6], hop_dpids=[self.DPID_S5]
        )
        self.assert_int_consistent(evc_id)
        self.assert_telemetry_metadata(evc_id, True, status="UP", status_reason=[])
        self.assert_int_trace_matches_control(
            self.DPID_S1, 1, 155, [self.DPID_S1, self.DPID_S5, self.DPID_S6]
        )

        self.down_link("s5", "s6", port1=8, port2=8)
        self.wait_inactive_keeping_path(evc_id)
        self.assert_int_down_no_path(evc_id, self.STATIC_DUAL_INACTIVE_FLOWS)
        self.assert_no_int_trace(
            self.DPID_S1, 1, 155, [self.DPID_S1, self.DPID_S5, self.DPID_S6]
        )

        self.up_link("s5", "s6", port1=8, port2=8)
        self.wait_evc_active(evc_id)
        self.wait_evc_paths(evc_id, current=self.BACKUP, failover=[])
        self.wait_int_source_out_ports(evc_id, {self.DPID_S1: {5}, self.DPID_S6: {8}})
        self.assert_telemetry_metadata(evc_id, True, status="UP", status_reason=[])
        self.validate_switch_flows(evc_id, self.STATIC_DUAL_FLOWS)
        self.assert_int_consistent(evc_id)

        self.up_link("s1", "s6")
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=[])
        self.wait_int_source_out_ports(evc_id, {self.DPID_S1: {7}, self.DPID_S6: {7}})
        self.evc_flows_settled(evc_id)

        self.assert_telemetry_metadata(evc_id, True, status="UP", status_reason=[])
        assert self.flow_keys(self.mef_cookie_prefix, evc_id) == mef_before
        assert self.flow_keys(self.int_cookie_prefix, evc_id) == int_before
        self.validate_switch_flows(evc_id, self.STATIC_DUAL_FLOWS)
        self.assert_int_consistent(evc_id)
        self.assert_int_trace_matches_control(
            self.DPID_S1, 1, 155, [self.DPID_S1, self.DPID_S6]
        )

    def test_160_converge_static_dual_paths_epl(self):
        """Dual static EPL swap: table 3 source survives, s5 hops stay on table 0."""
        evc_id = self.create_evc(
            None,
            uni_a=self.UNI_A2,
            uni_z=self.UNI_Z2,
            dynamic_backup_path=False,
            primary_path=self.path_payload(self.PRIMARY),
            backup_path=self.path_payload(self.BACKUP),
        )
        self.wait_evc_active(evc_id)
        self.enable_int_and_wait_up(evc_id)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=[])
        self.validate_switch_flows(evc_id, self.STATIC_DUAL_FLOWS)
        int_before = self.flow_keys(self.int_cookie_prefix, evc_id)

        self.down_link("s1", "s6")
        self.wait_evc_paths(evc_id, current=self.BACKUP, failover=[])
        self.wait_int_source_out_ports(evc_id, {self.DPID_S1: {5}, self.DPID_S6: {8}})
        self.evc_flows_settled(evc_id)

        self.validate_switch_flows(evc_id, self.STATIC_DUAL_FLOWS)
        self.assert_only_uni_ingress_moved(
            evc_id, int_before, self.flow_keys(self.int_cookie_prefix, evc_id)
        )
        self.assert_int_flows_match_expected(evc_id, self.switches)
        self.assert_int_flow_actions(
            evc_id, [self.DPID_S1, self.DPID_S6], hop_dpids=[self.DPID_S5]
        )
        self.assert_int_consistent(evc_id)

        for switch in (self.switches[0], self.switches[5]):
            by_table = self.count_evc_flows_by_table(switch, evc_id)
            assert by_table == self.EPL_DUAL_STATIC_TABLES, f"{switch.name}: {by_table}"
        assert set(self.count_evc_flows_by_table(self.switches[4], evc_id)) == {
            0
        }, self.count_evc_flows_by_table(self.switches[4], evc_id)

        self.assert_int_trace_matches_control(
            self.DPID_S1, 2, None, [self.DPID_S1, self.DPID_S5, self.DPID_S6]
        )

    def test_165_converge_static_dynamic_failover(self):
        """Single static + dynamic: INT on the pre-installed failover_path while
        on the static primary, an ingress swap onto it, and a revert to primary
        keeping it as the failover_path, ending with every flow as it was."""
        evc_id = self.create_static_evc(165, self.PRIMARY, dynamic=True)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=self.BACKUP)
        self.evc_flows_settled(evc_id)
        self.validate_switch_flows(evc_id, self.mef_only(self.STATIC_DYNAMIC_FLOWS))

        self.enable_int_and_wait_up(evc_id)

        # the failover gets its INT sink and hop flows, the source stays on
        # primary
        self.validate_switch_flows(evc_id, self.STATIC_DYNAMIC_FLOWS)
        self.assert_int_flows_match_expected(evc_id, self.switches)
        self.assert_int_flow_actions(
            evc_id, [self.DPID_S1, self.DPID_S6], hop_dpids=[self.DPID_S5]
        )
        self.assert_int_consistent(evc_id)
        self.wait_int_source_out_ports(evc_id, {self.DPID_S1: {7}, self.DPID_S6: {7}})
        for switch in (self.switches[0], self.switches[5]):
            by_table = self.count_evc_flows_by_table(switch, evc_id)
            assert by_table == self.EVPL_DUAL_STATIC_TABLES, f"{switch.name}: {by_table}"
        self.assert_int_trace_matches_control(
            self.DPID_S1, 1, 165, [self.DPID_S1, self.DPID_S6]
        )
        mef_before = self.flow_keys(self.mef_cookie_prefix, evc_id)
        int_before = self.flow_keys(self.int_cookie_prefix, evc_id)

        # swap onto the failover, primary kept installed, no new failover
        self.down_link("s1", "s6")
        self.wait_evc_paths(evc_id, current=self.BACKUP, failover=[])
        self.wait_int_source_out_ports(evc_id, {self.DPID_S1: {5}, self.DPID_S6: {8}})
        self.evc_flows_settled(evc_id)

        self.validate_switch_flows(evc_id, self.STATIC_DYNAMIC_FLOWS)
        self.assert_only_uni_ingress_moved(
            evc_id, mef_before, self.flow_keys(self.mef_cookie_prefix, evc_id)
        )
        self.assert_only_uni_ingress_moved(
            evc_id, int_before, self.flow_keys(self.int_cookie_prefix, evc_id)
        )
        self.assert_int_flows_match_expected(evc_id, self.switches)
        self.assert_int_flow_actions(
            evc_id, [self.DPID_S1, self.DPID_S6], hop_dpids=[self.DPID_S5]
        )
        self.assert_int_consistent(evc_id)
        self.assert_telemetry_metadata(evc_id, True, status="UP", status_reason=[])
        self.assert_int_trace_matches_control(
            self.DPID_S1, 1, 165, [self.DPID_S1, self.DPID_S5, self.DPID_S6]
        )
        self.assert_int_trace_matches_control(
            self.DPID_S6, 1, 165, [self.DPID_S6, self.DPID_S5, self.DPID_S1]
        )

        # revert to primary, the dynamic is kept as the failover_path
        self.up_link("s1", "s6")
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=self.BACKUP)
        self.wait_int_source_out_ports(evc_id, {self.DPID_S1: {7}, self.DPID_S6: {7}})
        self.evc_flows_settled(evc_id)

        self.assert_telemetry_metadata(evc_id, True, status="UP", status_reason=[])
        assert self.flow_keys(self.mef_cookie_prefix, evc_id) == mef_before
        assert self.flow_keys(self.int_cookie_prefix, evc_id) == int_before
        self.validate_switch_flows(evc_id, self.STATIC_DYNAMIC_FLOWS)
        self.assert_int_consistent(evc_id)
        self.assert_int_trace_matches_control(
            self.DPID_S1, 1, 165, [self.DPID_S1, self.DPID_S6]
        )

    def test_170_converge_static_dual_dynamic_escape(self):
        """Dual static + dynamic: both statics down cold-computes an escape with
        INT on it, the backup recovering keeps it (non-revertive), and primary
        recovering reverts and frees it, ending with every flow as it was.

        s1--s5 is the backup link taken down, rather than s5--s6, so that s1
        only has s1--s2 left and the escape is deterministically ``THIRD``.
        """
        evc_id = self.create_static_int_evc(
            170, self.PRIMARY, self.BACKUP, dynamic=True
        )
        # a dual static + dynamic EVC holds no standing failover_path
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=[])
        self.validate_switch_flows(evc_id, self.STATIC_DUAL_FLOWS)
        self.assert_int_consistent(evc_id)
        self.wait_int_source_out_ports(evc_id, {self.DPID_S1: {7}, self.DPID_S6: {7}})
        mef_before = self.flow_keys(self.mef_cookie_prefix, evc_id)
        int_before = self.flow_keys(self.int_cookie_prefix, evc_id)

        self.down_link("s1", "s6")
        self.wait_evc_paths(evc_id, current=self.BACKUP, failover=[])
        self.wait_int_source_out_ports(evc_id, {self.DPID_S1: {5}, self.DPID_S6: {8}})
        self.evc_flows_settled(evc_id)

        # both statics down: escape onto THIRD, both statics kept installed
        self.down_link("s1", "s5")
        self.wait_evc_active(evc_id)
        self.wait_evc_paths(evc_id, current=self.THIRD, failover=[])
        self.wait_int_source_out_ports(evc_id, {self.DPID_S1: {6}, self.DPID_S6: {5}})
        self.evc_flows_settled(evc_id)

        self.validate_switch_flows(evc_id, self.STATIC_DUAL_ESCAPE_FLOWS)
        evc = self.get_evc(evc_id)
        assert self.path_links(evc["primary_path"]) == self.PRIMARY, evc
        assert self.path_links(evc["backup_path"]) == self.BACKUP, evc
        self.assert_int_flows_match_expected(evc_id, self.switches)
        self.assert_int_flow_actions(
            evc_id,
            [self.DPID_S1, self.DPID_S6],
            hop_dpids=[self.DPID_S2, self.DPID_S5],
        )
        self.assert_int_consistent(evc_id)
        self.assert_telemetry_metadata(evc_id, True, status="UP", status_reason=[])
        self.assert_int_trace_matches_control(
            self.DPID_S1, 1, 170, [self.DPID_S1, self.DPID_S2, self.DPID_S6]
        )
        self.assert_int_trace_matches_control(
            self.DPID_S6, 1, 170, [self.DPID_S6, self.DPID_S2, self.DPID_S1]
        )
        on_escape = (
            self.flow_keys(self.mef_cookie_prefix, evc_id),
            self.flow_keys(self.int_cookie_prefix, evc_id),
        )

        # the backup recovering doesn't move traffic off the escape
        self.up_link("s1", "s5")
        self.evc_flows_settled(evc_id)
        self.wait_evc_paths(evc_id, current=self.THIRD, failover=[])
        self.wait_int_source_out_ports(evc_id, {self.DPID_S1: {6}, self.DPID_S6: {5}})
        assert (
            self.flow_keys(self.mef_cookie_prefix, evc_id),
            self.flow_keys(self.int_cookie_prefix, evc_id),
        ) == on_escape
        self.assert_int_consistent(evc_id)
        self.assert_telemetry_metadata(evc_id, True, status="UP", status_reason=[])

        # primary recovering reverts to it and frees the escape
        self.up_link("s1", "s6")
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=[])
        self.wait_int_source_out_ports(evc_id, {self.DPID_S1: {7}, self.DPID_S6: {7}})
        self.evc_flows_settled(evc_id)

        self.assert_telemetry_metadata(evc_id, True, status="UP", status_reason=[])
        assert self.flow_keys(self.mef_cookie_prefix, evc_id) == mef_before
        assert self.flow_keys(self.int_cookie_prefix, evc_id) == int_before
        self.validate_switch_flows(evc_id, self.STATIC_DUAL_FLOWS)
        self.assert_int_consistent(evc_id)
        self.assert_int_trace_matches_control(
            self.DPID_S1, 1, 170, [self.DPID_S1, self.DPID_S6]
        )

    @staticmethod
    def flow_ports(flow_json):
        """Return the in_port and output ports of a ``flow_keys`` flow."""
        flow = json.loads(flow_json)
        ports = {flow["match"].get("in_port")}
        for instruction in flow.get("instructions") or []:
            for action in instruction.get("actions", []):
                if action.get("action_type") == "output":
                    ports.add(action.get("port"))
        for action in flow.get("actions") or []:
            if action.get("action_type") == "output":
                ports.add(action.get("port"))
        ports.discard(None)
        return ports

    def keys_off(self, keys, ports):
        """Drop the ``flow_keys`` entries on ``{dpid: {ports}}``, or on every
        port of a dpid mapped to ``None``."""
        kept = set()
        for dpid, flow_json in keys:
            if dpid in ports and (
                ports[dpid] is None or self.flow_ports(flow_json) & ports[dpid]
            ):
                continue
            kept.add((dpid, flow_json))
        return kept

    def wait_no_flows_on_ports(self, cookie_prefix, evc_id, ports, timeout=60):
        """Wait until no stored flow of an EVC is on ``{dpid: {ports}}``."""
        deadline = time.time() + timeout
        while True:
            keys = self.flow_keys(cookie_prefix, evc_id)
            left = keys - self.keys_off(keys, ports)
            if not left:
                return
            if time.time() >= deadline:
                raise AssertionError(
                    f"EVC {evc_id} still has {cookie_prefix} flows on {ports}: "
                    f"{sorted(left)}\n{self.dump_evc_state(evc_id)}"
                )
            time.sleep(2)

    def test_175_converge_static_dual_standby_link_down(self):
        """Dual static: the standby's own link going down leaves every flow
        alone, then primary going down can't swap onto it, so the EVC is
        deactivated on primary and reactivated there on link up."""
        evc_id = self.create_static_int_evc(175, self.PRIMARY, self.BACKUP)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=[])
        self.validate_switch_flows(evc_id, self.STATIC_DUAL_FLOWS)
        self.wait_int_source_out_ports(evc_id, {self.DPID_S1: {7}, self.DPID_S6: {7}})
        before = (
            self.flow_keys(self.mef_cookie_prefix, evc_id),
            self.flow_keys(self.int_cookie_prefix, evc_id),
        )

        self.down_link("s5", "s6", port1=8, port2=8)
        self.evc_flows_settled(evc_id)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=[])
        assert self.get_evc(evc_id)["active"]
        assert self.evc_flows_settled(evc_id)[:2] == before
        self.assert_int_consistent(evc_id)
        self.assert_telemetry_metadata(evc_id, True, status="UP", status_reason=[])
        self.assert_int_trace_matches_control(
            self.DPID_S1, 1, 175, [self.DPID_S1, self.DPID_S6]
        )

        self.down_link("s1", "s6")
        self.wait_inactive_keeping_path(evc_id)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=[])
        self.assert_int_down_no_path(evc_id, self.STATIC_DUAL_INACTIVE_FLOWS)
        self.assert_no_int_trace(self.DPID_S1, 1, 175, [self.DPID_S1, self.DPID_S6])

        self.up_link("s1", "s6")
        self.wait_evc_active(evc_id)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=[])
        self.wait_int_source_out_ports(evc_id, {self.DPID_S1: {7}, self.DPID_S6: {7}})
        self.assert_telemetry_metadata(evc_id, True, status="UP", status_reason=[])
        assert self.evc_flows_settled(evc_id)[:2] == before
        self.assert_int_consistent(evc_id)

        # a standby that was never torn down has nothing to reinstall
        self.up_link("s5", "s6", port1=8, port2=8)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=[])
        assert self.evc_flows_settled(evc_id)[:2] == before
        self.assert_int_consistent(evc_id)
        self.assert_int_trace_matches_control(
            self.DPID_S1, 1, 175, [self.DPID_S1, self.DPID_S6]
        )

    def test_180_converge_static_dynamic_failover_link_down(self):
        """Single static + dynamic: the failover_path's own link going down
        clears it and its INT flows, without touching the primary's.

        The failover may be re-armed by the consistency routine onto another
        path, so only that it moved off ``BACKUP`` is asserted, as test_105.
        """
        evc_id = self.create_static_evc(180, self.PRIMARY, dynamic=True)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=self.BACKUP)
        self.evc_flows_settled(evc_id)
        self.enable_int_and_wait_up(evc_id)
        self.validate_switch_flows(evc_id, self.STATIC_DYNAMIC_FLOWS)
        self.wait_int_source_out_ports(evc_id, {self.DPID_S1: {7}, self.DPID_S6: {7}})
        # what belongs to primary: everything but s5 and the failover NNIs
        failover_ports = {
            self.DPID_S1: {5},
            self.DPID_S5: None,
            self.DPID_S6: {8},
        }
        primary_before = (
            self.keys_off(
                self.flow_keys(self.mef_cookie_prefix, evc_id), failover_ports
            ),
            self.keys_off(
                self.flow_keys(self.int_cookie_prefix, evc_id), failover_ports
            ),
        )

        self.down_link("s5", "s6", port1=8, port2=8)
        deadline = time.time() + 60
        while time.time() < deadline:
            failover = self.path_links(self.get_evc(evc_id)["failover_path"])
            if failover != self.BACKUP:
                break
            time.sleep(2)
        else:
            raise AssertionError(
                f"failover_path was never cleared off {self.BACKUP}\n"
                f"{self.dump_evc_state(evc_id)}"
            )

        down_ports = {self.DPID_S5: {8}, self.DPID_S6: {8}}
        self.wait_no_flows_on_ports(self.int_cookie_prefix, evc_id, down_ports)
        self.wait_no_flows_on_ports(self.mef_cookie_prefix, evc_id, down_ports)
        self.evc_flows_settled(evc_id)

        self.wait_evc_paths(evc_id, current=self.PRIMARY)
        assert self.get_evc(evc_id)["active"]
        mef_after = self.flow_keys(self.mef_cookie_prefix, evc_id)
        int_after = self.flow_keys(self.int_cookie_prefix, evc_id)
        assert primary_before[0] <= mef_after, sorted(primary_before[0] - mef_after)
        assert primary_before[1] <= int_after, sorted(primary_before[1] - int_after)
        self.wait_int_source_out_ports(evc_id, {self.DPID_S1: {7}, self.DPID_S6: {7}})
        self.assert_int_flows_match_expected(evc_id, self.switches)
        self.assert_int_flow_actions_on_paths(evc_id)
        self.assert_int_consistent(evc_id)
        self.assert_telemetry_metadata(evc_id, True, status="UP", status_reason=[])
        self.assert_int_trace_matches_control(
            self.DPID_S1, 1, 180, [self.DPID_S1, self.DPID_S6]
        )

    def test_185_converge_static_dynamic_no_escape_then_reactivates(self):
        """Single static + dynamic: on the dynamic with primary down, the
        dynamic failing with s1 isolated leaves no escape, so the EVC is
        deactivated keeping primary and clearing the dynamic's flows, INT
        included, then primary's link up reactivates it there.

        s1--s2 goes down first, which affects neither path, so the only links
        left to s1 are the ones on primary and on the dynamic.
        """
        evc_id = self.create_static_evc(185, self.PRIMARY, dynamic=True)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=self.BACKUP)
        self.evc_flows_settled(evc_id)
        self.enable_int_and_wait_up(evc_id)
        self.validate_switch_flows(evc_id, self.STATIC_DYNAMIC_FLOWS)
        mef_before = self.flow_keys(self.mef_cookie_prefix, evc_id)
        int_before = self.flow_keys(self.int_cookie_prefix, evc_id)

        self.down_link("s1", "s2")
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=self.BACKUP)

        self.down_link("s1", "s6")
        self.wait_evc_paths(evc_id, current=self.BACKUP, failover=[])
        self.wait_int_source_out_ports(evc_id, {self.DPID_S1: {5}, self.DPID_S6: {8}})
        self.evc_flows_settled(evc_id)

        self.down_link("s1", "s5")
        evc = self.wait_evc_active(evc_id, active=False)
        assert evc["enabled"], evc
        self.wait_no_flows_on_ports(
            self.int_cookie_prefix, evc_id, {self.DPID_S5: None}
        )
        self.evc_flows_settled(evc_id)
        evc = self.get_evc(evc_id)
        assert not evc["failover_path"], evc
        assert self.path_links(evc["primary_path"]) == self.PRIMARY, evc
        self.assert_int_down_no_path(evc_id, self.STATIC_PRIMARY_INACTIVE_FLOWS)
        assert self.flow_keys(self.mef_cookie_prefix, evc_id) <= mef_before
        assert self.flow_keys(self.int_cookie_prefix, evc_id) <= int_before

        # s1--s5 and s1--s2 are still down, so there is no failover to arm
        self.up_link("s1", "s6")
        self.wait_evc_active(evc_id)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=[])
        self.wait_int_source_out_ports(evc_id, {self.DPID_S1: {7}, self.DPID_S6: {7}})
        self.evc_flows_settled(evc_id)

        self.assert_telemetry_metadata(evc_id, True, status="UP", status_reason=[])
        self.validate_switch_flows(evc_id, self.STATIC_PRIMARY_FLOWS)
        assert self.flow_keys(self.mef_cookie_prefix, evc_id) <= mef_before
        assert self.flow_keys(self.int_cookie_prefix, evc_id) <= int_before
        self.assert_int_flows_match_expected(evc_id, self.switches)
        self.assert_int_flow_actions(evc_id, [self.DPID_S1, self.DPID_S6])
        self.assert_int_consistent(evc_id)
        self.assert_int_trace_matches_control(
            self.DPID_S1, 1, 185, [self.DPID_S1, self.DPID_S6]
        )

    def test_190_converge_static_dual_dynamic_recovers_onto_escape(self):
        """Dual static + dynamic: both statics down with s1 isolated leaves no
        escape, so the EVC is deactivated keeping both; a link up that only an
        escape can use recovers it onto ``THIRD`` with INT, then primary's
        link up reverts and frees the escape, ending as it started."""
        evc_id = self.create_static_int_evc(
            190, self.PRIMARY, self.BACKUP, dynamic=True
        )
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=[])
        self.validate_switch_flows(evc_id, self.STATIC_DUAL_FLOWS)
        mef_before = self.flow_keys(self.mef_cookie_prefix, evc_id)
        int_before = self.flow_keys(self.int_cookie_prefix, evc_id)

        self.down_link("s1", "s2")
        self.down_link("s1", "s6")
        self.wait_evc_paths(evc_id, current=self.BACKUP, failover=[])
        self.wait_int_source_out_ports(evc_id, {self.DPID_S1: {5}, self.DPID_S6: {8}})
        self.evc_flows_settled(evc_id)

        self.down_link("s1", "s5")
        evc = self.wait_evc_active(evc_id, active=False)
        assert evc["enabled"], evc
        self.evc_flows_settled(evc_id)
        self.assert_int_down_no_path(evc_id, self.STATIC_DUAL_INACTIVE_FLOWS)
        self.assert_no_int_trace(
            self.DPID_S1, 1, 190, [self.DPID_S1, self.DPID_S5, self.DPID_S6]
        )

        # neither static recovers, but s1--s2 makes an escape reachable
        self.up_link("s1", "s2")
        self.wait_evc_active(evc_id)
        self.wait_evc_paths(evc_id, current=self.THIRD, failover=[])
        self.wait_int_source_out_ports(evc_id, {self.DPID_S1: {6}, self.DPID_S6: {5}})
        self.evc_flows_settled(evc_id)

        self.assert_telemetry_metadata(evc_id, True, status="UP", status_reason=[])
        self.validate_switch_flows(evc_id, self.STATIC_DUAL_ESCAPE_FLOWS)
        self.assert_int_flows_match_expected(evc_id, self.switches)
        self.assert_int_flow_actions(
            evc_id,
            [self.DPID_S1, self.DPID_S6],
            hop_dpids=[self.DPID_S2, self.DPID_S5],
        )
        self.assert_int_consistent(evc_id)
        self.assert_int_trace_matches_control(
            self.DPID_S1, 1, 190, [self.DPID_S1, self.DPID_S2, self.DPID_S6]
        )

        self.up_link("s1", "s6")
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=[])
        self.wait_int_source_out_ports(evc_id, {self.DPID_S1: {7}, self.DPID_S6: {7}})
        self.evc_flows_settled(evc_id)

        self.assert_telemetry_metadata(evc_id, True, status="UP", status_reason=[])
        assert self.flow_keys(self.mef_cookie_prefix, evc_id) == mef_before
        assert self.flow_keys(self.int_cookie_prefix, evc_id) == int_before
        self.validate_switch_flows(evc_id, self.STATIC_DUAL_FLOWS)
        self.assert_int_consistent(evc_id)
        self.assert_int_trace_matches_control(
            self.DPID_S1, 1, 190, [self.DPID_S1, self.DPID_S6]
        )

    def test_195_static_dual_backup_path_updated(self):
        """Dual static: repointing ``backup_path`` via mef_eline moves the
        standby's INT sink and hop flows onto the new one, and a swap onto it
        then carries INT there.

        test_e2e_97::test_140 only repoints a single static primary_path.
        """
        evc_id = self.create_static_int_evc(195, self.PRIMARY, self.BACKUP)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=[])
        self.validate_switch_flows(evc_id, self.STATIC_DUAL_FLOWS)
        prior = self.get_evc_telemetry(evc_id)

        response = self.mef_patch_evc(
            evc_id, {"backup_path": self.path_payload(self.THIRD)}
        )
        assert response.status_code == 200, response.text
        deadline = time.time() + 60
        while self.path_links(self.get_evc(evc_id)["backup_path"]) != self.THIRD:
            assert time.time() < deadline, self.dump_evc_state(evc_id)
            time.sleep(2)
        self.wait_evc_active(evc_id)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=[])
        self.assert_telemetry_metadata(
            evc_id, True, status="UP", status_reason=[], prior=prior
        )

        # the old standby on s5 is gone, the new one on s2 has INT
        third_flows = {
            **self.STATIC_DUAL_FLOWS,
            "s2": FlowCounts(mef=2, int=4),
            "s5": FlowCounts(mef=0, int=0),
        }
        self.validate_switch_flows(evc_id, third_flows)
        self.wait_int_source_out_ports(evc_id, {self.DPID_S1: {7}, self.DPID_S6: {7}})
        self.evc_flows_settled(evc_id)
        self.assert_int_flows_match_expected(evc_id, self.switches)
        self.assert_int_flow_actions(
            evc_id, [self.DPID_S1, self.DPID_S6], hop_dpids=[self.DPID_S2]
        )
        self.assert_int_consistent(evc_id)
        self.assert_int_trace_matches_control(
            self.DPID_S1, 1, 195, [self.DPID_S1, self.DPID_S6]
        )
        int_before = self.flow_keys(self.int_cookie_prefix, evc_id)

        self.down_link("s1", "s6")
        self.wait_evc_paths(evc_id, current=self.THIRD, failover=[])
        self.wait_int_source_out_ports(evc_id, {self.DPID_S1: {6}, self.DPID_S6: {5}})
        self.evc_flows_settled(evc_id)

        self.validate_switch_flows(evc_id, third_flows)
        self.assert_only_uni_ingress_moved(
            evc_id, int_before, self.flow_keys(self.int_cookie_prefix, evc_id)
        )
        self.assert_int_flows_match_expected(evc_id, self.switches)
        self.assert_int_consistent(evc_id)
        self.assert_int_trace_matches_control(
            self.DPID_S1, 1, 195, [self.DPID_S1, self.DPID_S2, self.DPID_S6]
        )
        self.xfail_lost_writes()

    def test_200_static_dual_loaded_after_controller_restart(self):
        """Dual static: after a restart keeping the database, both paths and
        their INT flows come back as they were, and a link down is still an
        ingress swap onto the reloaded standby.

        As test_e2e_97::test_145, ``del_flows`` empties the switches, so
        matching flows prove they were reinstalled from stored flows.
        """
        evc_id = self.create_static_int_evc(200, self.PRIMARY, self.BACKUP)
        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=[])
        self.validate_switch_flows(evc_id, self.STATIC_DUAL_FLOWS)
        self.assert_int_consistent(evc_id)
        mef_before = self.flow_keys(self.mef_cookie_prefix, evc_id)
        int_before = self.flow_keys(self.int_cookie_prefix, evc_id)

        self.net.start_controller(enable_all=True, del_flows=True)
        self.net.wait_switches_connect()
        self.wait_nni_links_up(self.net)

        self.wait_evc_paths(evc_id, current=self.PRIMARY, failover=[])
        self.wait_evc_active(evc_id)
        self.assert_telemetry_metadata(evc_id, True, status="UP", status_reason=[])
        assert evc_id in self.int_list_evcs()
        self.assert_evc_flow_counts(
            self.switches, evc_id, self.STATIC_DUAL_FLOWS, timeout=120
        )
        self.evc_flows_settled(evc_id)
        # same s_vlans on both paths, so the same flows
        assert self.flow_keys(self.mef_cookie_prefix, evc_id) == mef_before
        assert self.flow_keys(self.int_cookie_prefix, evc_id) == int_before
        self.assert_int_flows_match_expected(evc_id, self.switches)
        self.assert_int_consistent(evc_id)
        self.assert_int_trace_matches_control(
            self.DPID_S1, 1, 200, [self.DPID_S1, self.DPID_S6]
        )

        self.down_link("s1", "s6")
        self.wait_evc_paths(evc_id, current=self.BACKUP, failover=[])
        self.wait_int_source_out_ports(evc_id, {self.DPID_S1: {5}, self.DPID_S6: {8}})
        self.evc_flows_settled(evc_id)

        self.validate_switch_flows(evc_id, self.STATIC_DUAL_FLOWS)
        self.assert_only_uni_ingress_moved(
            evc_id, mef_before, self.flow_keys(self.mef_cookie_prefix, evc_id)
        )
        self.assert_only_uni_ingress_moved(
            evc_id, int_before, self.flow_keys(self.int_cookie_prefix, evc_id)
        )
        self.assert_int_flows_match_expected(evc_id, self.switches)
        self.assert_int_consistent(evc_id)
        self.assert_telemetry_metadata(evc_id, True, status="UP", status_reason=[])
        self.assert_int_trace_matches_control(
            self.DPID_S1, 1, 200, [self.DPID_S1, self.DPID_S5, self.DPID_S6]
        )
