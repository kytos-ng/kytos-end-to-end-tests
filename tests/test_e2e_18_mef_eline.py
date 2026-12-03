import requests
import time
from datetime import datetime, timedelta, UTC, timezone


from .helpers import NetworkTest

CONTROLLER = '127.0.0.1'
KYTOS_API = 'http://%s:8181/api' % CONTROLLER

TIME_FMT = "%Y-%m-%dT%H:%M:%S+0000"

class TestE2EMefEline:
    net = None

    @classmethod
    def setup_class(cls):
        cls.net = NetworkTest(CONTROLLER, topo_name="ring")
        cls.net.start(start_controller=False)

    @classmethod
    def teardown_class(cls):
        cls.net.stop()

    def setup_method(self, method):
        self.net.restart_kytos_clean()
        self.net.wait_kytos_links(status="UP")
        self.net.wait_kytos_buff_low_usage(period=1)

    def teardown_method(self, method):
        for link in self.net.net.links:
            self.net.net.configLinkStatus(
                link.intf1.node.name,
                link.intf2.node.name,
                "up"
            )

    def get_mef_eline_flow_number(self, circuit_id=None):
        masks = ['ffffffffffffff', '00000000000000']
        if circuit_id is not None:
            masks = [circuit_id, circuit_id]
        cookies = [int(f"0xaa{mask}", 16) for mask in masks]
        api_url = f'{KYTOS_API}/kytos/flow_manager/v2/stored_flows/?cookie_range={cookies[0]}&cookie_range={cookies[1]}&state=installed'
        response = requests.get(api_url)
        flows = response.json()
        total_flows_prev = 0
        for flow_list in flows.values():
            total_flows_prev += len(flow_list)
        return total_flows_prev

    def assert_tag_used_by_interface(self, interface_id, tag_type, value):
        api_url = KYTOS_API + "/kytos/topology/v3/interfaces/tag_ranges"
        response = requests.get(api_url)
        assert response.status_code == 200, response.text

        data = response.json()

        interface_tags = data[interface_id]
        available_tags = interface_tags["available_tags"][tag_type]
        # tag_ranges = interface_tags["tag_ranges"][tag_type]

        for range_start, range_end in available_tags:
            if range_start <= value <= range_end:
                break
        else:
            assert True, available_tags
            return
        assert False, available_tags

    def assert_tag_not_used_by_interface(self, interface_id, tag_type, value):
        api_url = KYTOS_API + "/kytos/topology/v3/interfaces/tag_ranges"
        response = requests.get(api_url)
        assert response.status_code == 200, response.text

        data = response.json()

        interface_tags = data[interface_id]
        available_tags = interface_tags["available_tags"][tag_type]
        # tag_ranges = interface_tags["tag_ranges"][tag_type]

        for range_start, range_end in available_tags:
            if range_start <= value <= range_end:
                break
        else:
            assert False, available_tags
        assert True, available_tags

    def test_010_patch_inter_evc(self):
        payload = {
            "name": "Test EVC",
            "uni_a": {
                "interface_id": "00:00:00:00:00:00:00:01:1",
                "tag": {
                    "tag_type": "vlan",
                    "value": 100,
                },
            },
            "uni_z": {
                "interface_id": "00:00:00:00:00:00:00:02:1",
                "tag": {
                    "tag_type": "vlan",
                    "value": 100,
                },
            },
            "enabled": True,
            "dynamic_backup_path": True,
        }
        api_url = KYTOS_API + "/kytos/mef_eline/v2/evc/"
        response = requests.post(api_url, json=payload)
        assert response.status_code == 201, response.text
        data = response.json()

        evc_id = data["circuit_id"]

        # Have uni_a go down
        self.net.net.configLinkStatus('h11', 's1', 'down')

        # Config disable new uni_a
        api_url = KYTOS_API + "/kytos/topology/v3/interfaces/00:00:00:00:00:00:00:01:2/disable"
        response = requests.post(api_url)
        assert response.status_code == 200, response.text

        # Try to patch to new uni_a
        payload = {
            "uni_a": {
                "interface_id": "00:00:00:00:00:00:00:01:2",
                "tag": {
                    "tag_type": "vlan",
                    "value": 100,
                }
            }
        }
        api_url = KYTOS_API + f"/kytos/mef_eline/v2/evc/{evc_id}"
        response = requests.patch(api_url, json=payload)
        
        assert response.status_code == 200, response.text

        # Check old uni_a
        self.assert_tag_not_used_by_interface(
            "00:00:00:00:00:00:00:01:1",
            "vlan",
            100
        )

        self.assert_tag_used_by_interface(
            "00:00:00:00:00:00:00:01:2",
            "vlan",
            100
        )

        api_url = KYTOS_API + f"/kytos/mef_eline/v2/evc/{evc_id}"
        response = requests.get(api_url)

        assert response.status_code == 200, response.text

        data = response.json()
        assert data["uni_a"]["interface_id"] != "00:00:00:00:00:00:00:01:1"

    def test_020_patch_inter_to_intra_evc(self):
        payload = {
            "name": "Test EVC",
            "uni_a": {
                "interface_id": "00:00:00:00:00:00:00:01:1",
                "tag": {
                    "tag_type": "vlan",
                    "value": 100,
                },
            },
            "uni_z": {
                "interface_id": "00:00:00:00:00:00:00:02:1",
                "tag": {
                    "tag_type": "vlan",
                    "value": 100,
                },
            },
            "enabled": True,
            "dynamic_backup_path": True,
        }
        api_url = KYTOS_API + "/kytos/mef_eline/v2/evc/"
        response = requests.post(api_url, json=payload)
        assert response.status_code == 201, response.text
        data = response.json()

        evc_id = data["circuit_id"]

        # Have uni_z go down
        self.net.net.configLinkStatus('h2', 's2', 'down')

        # Config disable new uni_z
        api_url = KYTOS_API + "/kytos/topology/v3/interfaces/00:00:00:00:00:00:00:01:2/disable"
        response = requests.post(api_url)
        assert response.status_code == 200, response.text

        # Try to patch to new uni_z
        payload = {
            "uni_z": {
                "interface_id": "00:00:00:00:00:00:00:01:2",
                "tag": {
                    "tag_type": "vlan",
                    "value": 100,
                }
            }
        }
        api_url = KYTOS_API + f"/kytos/mef_eline/v2/evc/{evc_id}"
        response = requests.patch(api_url, json=payload)
        
        assert response.status_code == 200, response.text

        # Check old uni_z
        self.assert_tag_not_used_by_interface(
            "00:00:00:00:00:00:00:02:1",
            "vlan",
            100
        )

        self.assert_tag_used_by_interface(
            "00:00:00:00:00:00:00:01:2",
            "vlan",
            100
        )

        api_url = KYTOS_API + f"/kytos/mef_eline/v2/evc/{evc_id}"
        response = requests.get(api_url)
        assert response.status_code == 200, response.text

        data = response.json()
        assert data["uni_z"]["interface_id"] != "00:00:00:00:00:00:00:02:1"

    def test_030_interface_disabled(self):
        payload = {
            "name": "Test EVC",
            "uni_a": {
                "interface_id": "00:00:00:00:00:00:00:01:1",
                "tag": {
                    "tag_type": "vlan",
                    "value": 100,
                },
            },
            "uni_z": {
                "interface_id": "00:00:00:00:00:00:00:02:1",
                "tag": {
                    "tag_type": "vlan",
                    "value": 100,
                },
            },
            "enabled": True,
            "dynamic_backup_path": True,
        }
        api_url = KYTOS_API + "/kytos/mef_eline/v2/evc/"
        response = requests.post(api_url, json=payload)
        assert response.status_code == 201, response.text
        data = response.json()

        evc_id = data["circuit_id"]

        # Disable current uni_a
        api_url = KYTOS_API + "/kytos/topology/v3/interfaces/00:00:00:00:00:00:00:01:1/disable"
        response = requests.post(api_url)
        assert response.status_code == 200, response.text

        # Wait for events to be sent out
        time.sleep(5)

        # Check that evc is deactivated.
        api_url = KYTOS_API + f"/kytos/mef_eline/v2/evc/{evc_id}"
        response = requests.get(api_url)
        
        assert response.status_code == 200, response.text

        # Check that EVC has been deactivated.
        data = response.json()
        assert not data["active"]
        assert data['current_path']

    def test_040_interface_down(self):
        payload = {
            "name": "Test EVC",
            "uni_a": {
                "interface_id": "00:00:00:00:00:00:00:01:1",
                "tag": {
                    "tag_type": "vlan",
                    "value": 100,
                },
            },
            "uni_z": {
                "interface_id": "00:00:00:00:00:00:00:02:1",
                "tag": {
                    "tag_type": "vlan",
                    "value": 100,
                },
            },
            "enabled": True,
            "dynamic_backup_path": True,
        }
        api_url = KYTOS_API + "/kytos/mef_eline/v2/evc/"
        response = requests.post(api_url, json=payload)
        assert response.status_code == 201, response.text
        data = response.json()

        evc_id = data["circuit_id"]

        # Disable current uni_a
        self.net.net.configLinkStatus("s1", "h11", "down")

        # Wait for events to be sent out
        time.sleep(5)

        # Check that evc is deactivated.
        api_url = KYTOS_API + f"/kytos/mef_eline/v2/evc/{evc_id}"
        response = requests.get(api_url)
        
        assert response.status_code == 200, response.text

        # Check that EVC has been deactivated.
        data = response.json()
        assert not data["active"]
        assert data['current_path']

    def test_050_interface_maintenance(self):
        payload = {
            "name": "Test EVC",
            "uni_a": {
                "interface_id": "00:00:00:00:00:00:00:01:1",
                "tag": {
                    "tag_type": "vlan",
                    "value": 100,
                },
            },
            "uni_z": {
                "interface_id": "00:00:00:00:00:00:00:02:1",
                "tag": {
                    "tag_type": "vlan",
                    "value": 100,
                },
            },
            "enabled": True,
            "dynamic_backup_path": True,
        }
        api_url = f"{KYTOS_API}/kytos/mef_eline/v2/evc/"
        response = requests.post(api_url, json=payload)
        assert response.status_code == 201, response.text
        data = response.json()

        evc_id = data["circuit_id"]

        mw_start_delay = 2
        start = datetime.now(timezone.utc) + timedelta(seconds=mw_start_delay)
        payload = {
            "description": "mw for test 050",
            "start": start.strftime(TIME_FMT),
            "end": None,
            "interfaces": ["00:00:00:00:00:00:00:01:1"],
            "force": True,
        }
        api_URL = f'{KYTOS_API}/kytos/maintenance/v1/'
        response = requests.post(api_URL, json=payload)
        assert response.status_code == 201, response.text

        time.sleep(7)

        # Check that evc is deactivated.
        api_url = f"{KYTOS_API}/kytos/mef_eline/v2/evc/{evc_id}"
        response = requests.get(api_url)
        
        assert response.status_code == 200, response.text

        # Check that EVC has been deactivated.
        data = response.json()
        assert not data["active"]
        assert data['current_path']

    def test_060_patch_intra_to_inter_evc_1_uni(self):
        """Test patching an intra-EVC to an inter-EVC by
        changing only 1 UNI
        """
        payload = {
            "name": "Test EVC",
            "uni_a": {
                "interface_id": "00:00:00:00:00:00:00:01:1",
                "tag": {
                    "tag_type": "vlan",
                    "value": 100,
                },
            },
            "uni_z": {
                "interface_id": "00:00:00:00:00:00:00:01:2",
                "tag": {
                    "tag_type": "vlan",
                    "value": 100,
                },
            },
            "enabled": True,
            "dynamic_backup_path": True,
        }
        api_url = KYTOS_API + "/kytos/mef_eline/v2/evc/"
        response = requests.post(api_url, json=payload)
        assert response.status_code == 201, response.text
        data = response.json()
        evc_id = data["circuit_id"]
        time.sleep(10)

        total_flows_prev = self.get_mef_eline_flow_number(evc_id)
        assert total_flows_prev == 2

        # Try to patch to new uni_z
        payload = {
            "uni_z": {
                "interface_id": "00:00:00:00:00:00:00:02:1",
                "tag": {
                    "tag_type": "vlan",
                    "value": 100,
                }
            }
        }
        api_url = KYTOS_API + f"/kytos/mef_eline/v2/evc/{evc_id}"
        response = requests.patch(api_url, json=payload)
        assert response.status_code == 200, response.text
        time.sleep(10)

        # Check old uni_z
        self.assert_tag_not_used_by_interface(
            "00:00:00:00:00:00:00:01:2",
            "vlan",
            100
        )
        self.assert_tag_used_by_interface(
            "00:00:00:00:00:00:00:02:1",
            "vlan",
            100
        )

        api_url = KYTOS_API + f"/kytos/mef_eline/v2/evc/{evc_id}"
        response = requests.get(api_url)
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["uni_z"]["interface_id"] != "00:00:00:00:00:00:00:01:2"

        total_flows_later = self.get_mef_eline_flow_number(evc_id)
        assert total_flows_later == 8

    def test_070_patch_intra_to_inter_evc_2_unis(self):
        """Test patching an intra-EVC to an inter-EVC by
        changing only 2 UNI
        """
        payload = {
            "name": "Test EVC",
            "uni_a": {
                "interface_id": "00:00:00:00:00:00:00:01:1",
                "tag": {
                    "tag_type": "vlan",
                    "value": 100,
                },
            },
            "uni_z": {
                "interface_id": "00:00:00:00:00:00:00:01:2",
                "tag": {
                    "tag_type": "vlan",
                    "value": 100,
                },
            },
            "enabled": True,
            "dynamic_backup_path": True,
        }
        api_url = KYTOS_API + "/kytos/mef_eline/v2/evc/"
        response = requests.post(api_url, json=payload)
        assert response.status_code == 201, response.text
        data = response.json()
        evc_id = data["circuit_id"]
        time.sleep(10)

        total_flows_prev = self.get_mef_eline_flow_number(evc_id)
        assert total_flows_prev == 2

        # Try to patch to new uni_z and uni_a
        payload = {
            "uni_a": {
                "interface_id": "00:00:00:00:00:00:00:02:1",
                "tag": {
                    "tag_type": "vlan",
                    "value": 100,
                }
            },
            "uni_z": {
                "interface_id": "00:00:00:00:00:00:00:03:1",
                "tag": {
                    "tag_type": "vlan",
                    "value": 100,
                }
            }
        }
        api_url = KYTOS_API + f"/kytos/mef_eline/v2/evc/{evc_id}"
        response = requests.patch(api_url, json=payload)
        assert response.status_code == 200, response.text
        time.sleep(10)

        # Check old UNIs' tags
        self.assert_tag_not_used_by_interface(
            "00:00:00:00:00:00:00:01:1",
            "vlan",
            100
        )
        self.assert_tag_used_by_interface(
            "00:00:00:00:00:00:00:03:1",
            "vlan",
            100
        )

        api_url = KYTOS_API + f"/kytos/mef_eline/v2/evc/{evc_id}"
        response = requests.get(api_url)
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["uni_a"]["interface_id"] != "00:00:00:00:00:00:00:01:1"
        assert data["uni_z"]["interface_id"] != "00:00:00:00:00:00:00:01:2"

        total_flows_later = self.get_mef_eline_flow_number(evc_id)
        assert total_flows_later == 8