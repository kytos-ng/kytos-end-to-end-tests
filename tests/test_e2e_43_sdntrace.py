import time

import requests

from tests.helpers import NetworkTest


class TestE2ESDNTraceCustomDpid:
    """SDNTrace (data plane) on switches whose DPIDs have non-zero middle
    bytes, so their colors don't start with 'ee:ee:ee:ee:ee:'.

    Covers kytos-ng/sdntrace#125: the trace used to stop early because probes
    whose source MAC didn't have the 'ee:ee:ee:ee:ee:' prefix were ignored.
    """

    controller = '127.0.0.1'
    kytos_api = f'http://{controller}:8181/api'
    net = None
    circuit = None
    vlan_id = 198
    s1 = "00:00:00:00:00:00:00:01"  # color ee:ee:ee:ee:ee:01
    s2 = "00:00:00:00:00:16:00:02"  # color ee:ee:ee:16:ee:02
    s3 = "00:00:00:00:00:40:00:03"  # color ee:ee:ee:40:ee:03

    @classmethod
    def setup_class(cls):
        cls.net = NetworkTest(cls.controller, topo_name='linear_custom_dpid')
        cls.net.start(start_controller=False)

    @classmethod
    def teardown_class(cls):
        cls.net.stop()

    def setup_method(self, method):
        """
        It is called at the beginning of each method execution
        """
        self.net.restart_kytos_clean()
        time.sleep(10)
        circuit_id = self.create_evc(self.vlan_id, f"{self.s1}:1", f"{self.s3}:1")
        time.sleep(10)
        self.circuit = self.wait_until_evc_is_active(circuit_id)

    @classmethod
    def create_evc(cls, vlan_id, interface_a, interface_z):
        payload = {
            "name": "Vlan_%s" % vlan_id,
            "enabled": True,
            "dynamic_backup_path": True,
            "uni_a": {
                "interface_id": interface_a,
                "tag": {"tag_type": "vlan", "value": vlan_id}
            },
            "uni_z": {
                "interface_id": interface_z,
                "tag": {"tag_type": "vlan", "value": vlan_id}
            }
        }
        api_url = cls.kytos_api + '/kytos/mef_eline/v2/evc/'
        response = requests.post(api_url, json=payload)
        assert response.status_code == 201, response.text
        return response.json()['circuit_id']

    @classmethod
    def get_evc(cls, circuit_id):
        api_url = cls.kytos_api + '/kytos/mef_eline/v2/evc/'
        response = requests.get(api_url + circuit_id)
        assert response.status_code == 200, response.text
        return response.json()

    @classmethod
    def wait_until_evc_is_active(
        cls, evc_id: str, wait_secs=6, i=0, max_i=20
    ) -> dict:
        """Wait until evc is active."""
        evc = cls.get_evc(evc_id)
        if evc["active"]:
            return evc
        time.sleep(wait_secs)
        if i < max_i:
            return cls.wait_until_evc_is_active(evc_id, wait_secs, i + 1, max_i)
        raise ValueError(f"TimeoutError: {evc_id} didn't get active. {evc}")

    @classmethod
    def wait_sdntrace_result(cls, trace_id, timeout=30):
        """Wait until sdntrace finishes."""
        api_url = cls.kytos_api + '/amlight/sdntrace/v1/trace'
        data = {}
        for _ in range(timeout):
            try:
                response = requests.get(f"{api_url}/{trace_id}")
                data = response.json()
                if data["result"][-1]["reason"] == "done":
                    return data["result"]
            except (KeyError, IndexError, ValueError):
                pass
            time.sleep(1)
        raise Exception(f"Timeout while waiting for sdntrace result: {data}")

    def run_sdntrace(self, dpid, in_port):
        """Request a data plane trace and return its result."""
        payload = {
            "trace": {
                "switch": {"dpid": dpid, "in_port": in_port},
                "eth": {"dl_vlan": self.vlan_id, "dl_type": 2048},
                "ip": {"nw_proto": 7},
            }
        }
        api_url = self.kytos_api + '/amlight/sdntrace/v1/trace'
        response = requests.put(api_url, json=payload)
        assert response.status_code == 200, response.text
        data = response.json()
        assert "trace_id" in data.get("result", {}), data
        return self.wait_sdntrace_result(data["result"]["trace_id"])

    def test_010_run_sdntrace_custom_dpids(self):
        """Run SDNTrace on both directions of an EVC crossing switches whose
        colors don't have the 'ee:ee:ee:ee:ee:' prefix, the trace must
        reach every hop instead of stopping early."""
        evc_path = [
            (link["endpoint_a"]["switch"], link["endpoint_b"]["switch"])
            for link in self.circuit["current_path"]
        ]
        assert evc_path == [(self.s1, self.s2), (self.s2, self.s3)], self.circuit["current_path"]

        # Trace from UNI_A
        result = self.run_sdntrace(self.s1, 1)
        assert result[0]["type"] == "starting", result
        assert (result[0]["dpid"], result[0]["port"]) == (self.s1, 1), result
        actual = [(step["dpid"], step["port"]) for step in result[1:-1]]
        expected = [(self.s2, 2), (self.s3, 2)]
        assert actual == expected, f"Expected {expected}. Actual: {result}"
        assert all(step["type"] == "trace" for step in result[1:-1]), result
        assert result[-1]["type"] == "last", result
        assert result[-1]["reason"] == "done", result

        # Trace from UNI_Z
        result = self.run_sdntrace(self.s3, 1)
        assert result[0]["type"] == "starting", result
        assert (result[0]["dpid"], result[0]["port"]) == (self.s3, 1), result
        actual = [(step["dpid"], step["port"]) for step in result[1:-1]]
        expected = [(self.s2, 3), (self.s1, 2)]
        assert actual == expected, f"Expected {expected}. Actual: {result}"
        assert all(step["type"] == "trace" for step in result[1:-1]), result
        assert result[-1]["type"] == "last", result
        assert result[-1]["reason"] == "done", result
