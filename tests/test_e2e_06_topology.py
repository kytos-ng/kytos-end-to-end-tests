import requests
from tests.helpers import NetworkTest
import time
import json
import os
import pytest

CONTROLLER = '127.0.0.1'
KYTOS_API = 'http://%s:8181/api/kytos' % CONTROLLER

class TestE2ETopology:
    net = None

    def setup_method(self, method):
        """
        It is called at the beginning of every class method execution
        """
        # Start the controller setting an environment in
        # which all elements are enabled in a clean setting
        self.net.config_all_links_up()
        self.net.restart_kytos_clean()
        self.net.wait_kytos_links(status="UP")
        self.net.wait_kytos_buff_low_usage(period=1)

    @classmethod
    def setup_class(cls):
        cls.net = NetworkTest(CONTROLLER, topo_name="multi")
        cls.net.start(start_controller=False)

    @classmethod
    def teardown_class(cls):
        cls.net.stop()

    @pytest.mark.skipif(
        os.environ.get("SWITCH_CLASS") in ("NoviSwitch", "P4OfSwitch"),
        reason="NoviSwitch does not support interface removal",
    )
    def test_010_delete_interface_automatically(self):
        """Test interface removal after logical deletion.
        Deleted:
            - Interface: S1-eth1
        """
        intf_id = "00:00:00:00:00:00:00:01:1"
        api_url = f'{KYTOS_API}/topology/v3/interfaces'
        response = requests.get(api_url)
        assert response.status_code == 200, response.text
        data = response.json()
        assert intf_id in data["interfaces"]
        api_url = f'{KYTOS_API}/topology/v3/interfaces/{intf_id}/disable'
        response = requests.post(api_url)
        assert response.status_code == 200, response.text

        S1 = self.net.net.get('s1')
        S1.detach('s1-eth1')
        time.sleep(5)

        api_url = f'{KYTOS_API}/topology/v3/interfaces'
        response = requests.get(api_url)
        assert response.status_code == 200, response.text
        data = response.json()
        assert not intf_id in data["interfaces"]

    def test_015_delete_link(self):
        """Test api/kytos/topology/v3/links/{link_id} on DELETE.
        Deleted:
            - Link: s1 - s6
        """
        switch_1 = "00:00:00:00:00:00:00:01"
        switch_6 = "00:00:00:00:00:00:00:06"

        # Get the link_id
        api_url = f'{KYTOS_API}/topology/v3/links'
        response = requests.get(api_url)
        assert response.status_code == 200
        data = response.json()
        link_id = None
        for key, value in data['links'].items():
            endpoint_a = value["endpoint_a"]["switch"]
            endpoint_b = value["endpoint_b"]["switch"]
            if ((endpoint_a == switch_1 and endpoint_b == switch_6) or 
                (endpoint_a == switch_6 and endpoint_b == switch_1)):
                link_id = key
                break
        assert link_id

        # Not disabled
        api_url = f'{KYTOS_API}/topology/v3/links/{link_id}'
        response = requests.delete(api_url)
        assert response.status_code == 409, response.text
        
        # Disabling link
        self.net.net.configLinkStatus('s1', 's6', 'down')
        api_url = f'{KYTOS_API}/topology/v3/links/{link_id}/disable'
        response = requests.post(api_url)
        assert response.status_code == 201, response.text
    
        # Deleting link
        api_url = f'{KYTOS_API}/topology/v3/links/{link_id}'
        response = requests.delete(api_url)
        assert response.status_code == 200, response.text

        # Verify absence of link
        api_url = f'{KYTOS_API}/topology/v3/links'
        response = requests.get(api_url)
        assert response.status_code == 200
        data = response.json()
        assert link_id not in data["links"]

    def test_020_delete_switch(self):
        """Test api/kytos/topology/v3/switches/{switch_id} on DELETE
        Deleted:
            - Links: s1 - s2
            - Switch: s1
        """
        # Switch is not disabled, 409
        switch_1 = "00:00:00:00:00:00:00:01"
        api_url = f'{KYTOS_API}/topology/v3/switches/{switch_1}'
        response = requests.delete(api_url)
        assert response.status_code == 409

        # Switch have links, 409
        api_url = f'{KYTOS_API}/topology/v3/switches/{switch_1}/disable'
        response = requests.post(api_url)
        assert response.status_code == 201

        api_url = f'{KYTOS_API}/topology/v3/switches/{switch_1}'
        response = requests.delete(api_url)
        assert response.status_code == 409

        # Get the link_id
        counter_searches = 0
        links_id = list()
        # No longer assert link list, this run could be a retry.
        while not links_id and counter_searches < 5:
            if counter_searches:
                time.sleep(5)
            api_url = f'{KYTOS_API}/topology/v3/links'
            response = requests.get(api_url)
            assert response.status_code == 200, response.text
            data = response.json()
            for key, value in data['links'].items():
                # It only needs 1 link to find
                if (value["endpoint_a"]["switch"] == switch_1 or 
                    value["endpoint_b"]["switch"] == switch_1):
                    links_id.append(key)
            counter_searches += 1

        self.net.net.configLinkStatus('s1', 's2', 'down')
        self.net.net.configLinkStatus('s1', 's6', 'down')
        for link in links_id:
            # Disabling links
            api_url = f'{KYTOS_API}/topology/v3/links/{link}/disable'
            response = requests.post(api_url)
            assert response.status_code == 201, response.text
    
            # Deleting links
            api_url = f'{KYTOS_API}/topology/v3/links/{link}'
            response = requests.delete(api_url)
            assert response.status_code == 200, response.text

        # Delete switch, success
        status_code = 400
        counter_tries = 0
        while status_code != 200 and counter_tries < 5:
            time.sleep(5)
            api_url = f'{KYTOS_API}/topology/v3/switches/{switch_1}'
            response = requests.delete(api_url)
            status_code = response.status_code
            counter_tries += 1
        assert response.status_code == 200, f"{response.text}, tries: {counter_tries}"

    @pytest.mark.skipif(
        os.environ.get("SWITCH_CLASS") in ("NoviSwitch", "P4OfSwitch"),
        reason="NoviSwitch does not support interface removal",
    )
    def test_025_delete_interface(self):
        """Test api/kytos/topology/v3/interfaces/{interface_id} on DELETE
        Deleted:
            - Link: s2 - s6
        """
        switch_2 = "00:00:00:00:00:00:00:02"
        switch_6 = "00:00:00:00:00:00:00:06"
        intf_id = "00:00:00:00:00:00:00:02:4"

        payload = {"flows": [
            {
                "priority": 10,
                "table_id": 1,
                "instructions": [{
                    "instruction_type": "apply_actions",
                    "actions": [{"action_type": "output", "port": 4}]
                }]
            }
        ]}
        api_url = f'{KYTOS_API}/flow_manager/v2/flows/{switch_2}'
        response = requests.post(api_url, data=json.dumps(payload), headers={'Content-type': 'application/json'})
        assert response.status_code == 202, response.text

        # Interface is enabled
        api_url = f'{KYTOS_API}/topology/v3/interfaces/{intf_id}'
        response = requests.delete(api_url)
        assert response.status_code == 409, response.text

        # Interface is active
        api_url = f'{KYTOS_API}/topology/v3/interfaces/{intf_id}/disable/'
        response = requests.post(api_url)
        assert response.status_code == 200, response.text

        api_url = f'{KYTOS_API}/topology/v3/interfaces/{intf_id}'
        response = requests.delete(api_url)
        assert response.status_code == 409, response.text

        # Interface has a link
        S2, S6 = self.net.net.get('s2', 's6')
        S2.detach('s2-eth4')

        api_url = f'{KYTOS_API}/topology/v3/interfaces/{intf_id}'
        response = requests.delete(api_url)
        assert response.status_code == 409, response.text

        # Installed flows related to the interface
        api_url = f'{KYTOS_API}/topology/v3/links'
        response = requests.get(api_url)
        assert response.status_code == 200
        data = response.json()
        link_id = None
        for key, value in data['links'].items():
            endpoint_a = value["endpoint_a"]["switch"]
            endpoint_b = value["endpoint_b"]["switch"]
            if ((endpoint_a == switch_2 and endpoint_b == switch_6) or
                (endpoint_b == switch_2 and endpoint_a == switch_6)):
                link_id = key
                break
        assert link_id
        self.net.net.configLinkStatus('s2', 's6', 'down')
        api_url = f'{KYTOS_API}/topology/v3/links/{link_id}/disable'
        response = requests.post(api_url)
        assert response.status_code == 201, response.text
        api_url = f'{KYTOS_API}/topology/v3/links/{link_id}'
        response = requests.delete(api_url)
        assert response.status_code == 200, response.text

        api_url = f'{KYTOS_API}/topology/v3/interfaces/{intf_id}'
        response = requests.delete(api_url)
        assert response.status_code == 409, response.text

        # Interface succesfully deleted
        payload = {
            "force": True,
            "flows": [{"priority": 10, "table_id": 1}]
        }
        api_url = f'{KYTOS_API}/flow_manager/v2/flows/{switch_2}'
        response = requests.post(api_url, data=json.dumps(payload), headers={'Content-type': 'application/json'})
        assert response.status_code == 202, response.text

        api_url = f'{KYTOS_API}/topology/v3/interfaces/{intf_id}'
        response = requests.delete(api_url)
        assert response.status_code == 200, response.text
        api_url = f'{KYTOS_API}/topology/v3/interfaces'
        response = requests.get(api_url)
        assert response.status_code == 200, response.text
        data = response.json()
        assert not intf_id in data["interfaces"]

        # Delete link from mininet
        n_links_before = len(self.net.net.links)
        topo_links = self.net.net.linksBetween(S2, S6)
        assert len(topo_links) == 1, f"In Multi topo, s2 and s6 only had 1 link now: {topo_links}"
        self.net.net.delLink(topo_links[0])
        assert n_links_before == len(self.net.net.links) + 1, "Link from s2 and s6 was not deleted."

    def test_030_add_interface(self):
        """Test adding an interface while kytos is running
        Added:
            - Link: 01:1 - 03:1
            - Interface: 01:4 ('s1-eth4')
        """
        # Count how many interfaces does Switch 01
        api_url = f'{KYTOS_API}/topology/v3/'
        response = requests.get(api_url)
        data = response.json()
        memo_intfs_before = data["topology"]["switches"]["00:00:00:00:00:00:00:01"]["interfaces"]

        s1_db = self.net.db.switches.find({"id":"00:00:00:00:00:00:00:01"})
        s1_docu = list(s1_db)
        assert len(s1_docu) == 1, "Switch 1 not found"
        db_intfs_before = len(s1_docu[0]["interfaces"])
        assert len(memo_intfs_before) == db_intfs_before

        # Add interface to s1 and s3
        S1, S3 = self.net.net.get('s1', 's3')
        self.net.net.addLink(S1, S3, port1=20, port2=20)
        S1.attach('s1-eth20')
        S3.attach('s3-eth20')
        time.sleep(2)

        # Look for new interface in the database
        s1_db = self.net.db.switches.find({"id":"00:00:00:00:00:00:00:01"})
        s1_docu = list(s1_db)
        assert len(s1_docu) == 1, "Switch 1 not found"
        db_intfs_after = len(s1_docu[0]["interfaces"])

        # Noviflow and P4OfSwitch switches does not actually create a new
        # interface here. They will create a new interface when adding a LAG
        # logical port or creating a breakdown, but we will have another test
        # for that
        if os.environ.get("SWITCH_CLASS") not in ("NoviSwitch", "P4OfSwitch"):
            assert db_intfs_after == db_intfs_before + 1

        # Look for new interface in the memory
        api_url = f'{KYTOS_API}/topology/v3/'
        response = requests.get(api_url)
        data = response.json()
        memo_intfs_after = data["topology"]["switches"]["00:00:00:00:00:00:00:01"]["interfaces"]

        # Noviflow and P4OfSwitch switches does not create a new interface, but
        # port 20 should be active now.
        if os.environ.get("SWITCH_CLASS") in ("NoviSwitch", "P4OfSwitch"):
            for intf_id, intf in memo_intfs_before.items():
                if intf_id == "00:00:00:00:00:00:00:01:20":
                    assert intf["active"] == False, f"should be down: {intf}"
                    break
            else:
                pytest.fail(f"intf not found on sw1 before {memo_intfs_after}")
            for intf_id, intf in memo_intfs_after.items():
                if intf_id == "00:00:00:00:00:00:00:01:20":
                    assert intf["active"] == True, f"should be up: {intf}"
                    break
            else:
                pytest.fail(f"intf not found on sw1 after {memo_intfs_after}")
        else:
            assert len(memo_intfs_after) == len(memo_intfs_before) + 1
        assert db_intfs_after == len(memo_intfs_after)
