import os
import time
import json
import asyncio

import pytest
import requests
from aiokafka import AIOKafkaConsumer
from aiokafka.admin import AIOKafkaAdminClient, NewTopic

from tests.helpers import NetworkTest

CONTROLLER = '127.0.0.1'
KYTOS_API = 'http://%s:8181/api/kytos' % CONTROLLER
KAFKA_TOPIC = "event_logs"
TIMEOUT = 1000
KAFKA_ADDRESSES = os.environ.get("KAFKA_HOST_ADDR").split(',')

class TestE2EKafkaEvents:
    net = None
    admin = None

    def setup_method(self, method):
        """
        It is called at the beginning of every class method execution
        """
        # Start the controller setting an environment in
        # which all elements are disabled in a clean setting
        self.net.config_all_links_up()
        self.net.start_controller(clean_config=True, enable_all=False)
        self.net.wait_switches_connect()
        time.sleep(5)

    @classmethod
    def setup_class(cls):
        cls.net = NetworkTest(CONTROLLER)
        cls.net.start(start_controller=False)

    @classmethod
    def teardown_class(cls):
        cls.net.stop()

    async def check_for_assignments(self, consumer, max_tries=4, sleep_interval=0.5):
        """Check the consumer for assignments."""
        tries = 1
        while not consumer.assignment():
            await asyncio.sleep(sleep_interval)
            if tries > max_tries:
                assert False, "Consumer does not get assignments."
            tries += 1

    async def test_01_napp_sends_data_correctly(self):
        """
        Test that kafka_events correctly runs the 'setup' method. This would require
        that the AIOKafkaProducer has been properly initialized
        """
        # Create a consumer before the message is propagated to reduce the amount of messages

        consumer = AIOKafkaConsumer(
            (KAFKA_TOPIC),
            bootstrap_servers=KAFKA_ADDRESSES,
        )

        await consumer.start()

        # Make sure consumer has assignments and waits for them
        await self.check_for_assignments(consumer)
        await consumer.seek_to_end()

        # Create an EVC-creation event to send to Kafka

        evc_name = "Vlan_%s" % 902

        payload = {
            "name": evc_name,
            "enabled": True,
            "dynamic_backup_path": True,
            "uni_a": {
                "interface_id": "00:00:00:00:00:00:00:01:1",
                "tag": {"tag_type": "vlan", "value": 902}
            },
            "uni_z": {
                "interface_id": "00:00:00:00:00:00:00:03:1",
                "tag": {"tag_type": "vlan", "value": 902}
            }
        }
        api_url = KYTOS_API + '/mef_eline/v2/evc/'
        response = requests.post(
            api_url,
            data=json.dumps(payload),
            headers={'Content-type': 'application/json'}
        )

        assert response.status_code == 201, response.text

        # Wait for the message to propagate

        await asyncio.sleep(4)

        # Try pulling from Kafka multiple times

        found = False

        for _ in range(5):

            if found:
                break

            try:
                # Wait up to 2 seconds for messages
                results = await consumer.getmany(timeout_ms=2000)

                # Ensure values exist
                assert results.values()

                for messages in results.values():
                    for msg in messages:
                        event = json.loads(msg.value.decode())
                        if event["event"] == 'kytos/mef_eline.created':
                            found = True
                            break

            except Exception as exc:
                print(f"An exception occurred: {exc}")

        assert found

        await consumer.stop()
    def test_02_napp_get_topics(self):
        """
        Test that the napp returns the correct topics and patterns
        """
        api_url = KYTOS_API + '/kafka_events/v1/topics'

        response = requests.get(
            api_url,
            headers={'Content-type': 'application/json'},
        )
        
        data = response.json()
        assert response.status_code == 200, response.text
        assert "allowed" in data
        assert "blocked" in data

 

    
    
   
    def test_04_napp_delete_topic_pattern(self):
        """
        Tests that a pattern can be deleted. 
        Recommend using get_topics to see if a topic was there or wasn't. 
        """
        TOPICS_ENDPOINT = KYTOS_API + '/kafka_events/v1/topics'
        HEADERS = {'Content-type', 'application/json'}

        #pattern to delete, must be changed.
        pattern = 2

        #1. Remove the pattern (kafka_events is a pattern created)
        response = requests.delete(TOPICS_ENDPOINT, json={"pattern": pattern, })

        assert response.status_code == 200, response.text


    def test_03_napp_add_topic_pattern(self):
        """Test that a topic pattern can be created through the topics endpoint."""
        TOPICS_ENDPOINT = KYTOS_API + '/kafka_events/v1/topics'
        HEADERS = {'Content-type': 'application/json'}

        

        response = requests.post(
        TOPICS_ENDPOINT,
        json={"e2e_testing_topic": ["kytos/of_core.v0x04.messages.in.ofpt_multipart_reply"]},
        headers=HEADERS,
        timeout=10,
        )
        assert response.status_code == 201, response.text

    def test_05_napp_patch_topic_pattern(self): 
        """Test that a topic pattern can be appened by creating a topic, then adding to it."""
        TOPICS_ENDPOINT = KYTOS_API + '/kafka_events/v1/topics'
        HEADERS = {'Content-type': 'application/json'}
        
        response = requests.post(
        TOPICS_ENDPOINT,
        json={"e2e_testing_topic": ["Pattern 1", "Pattern 2"]},
        headers=HEADERS,
        timeout=10,
        )
        assert response.status_code == 201, response.text

        response = requests.get(
            TOPICS_ENDPOINT,
            headers={'Content-type': 'application/json'},
        )
        assert response.status_code == 200, response.text

        response = requests.patch(
        TOPICS_ENDPOINT + '/e2e_testing_topic',
        json=["Pattern 1", "Pattern 2", "Pattern 3"],
        headers=HEADERS,
        timeout=10,
        )
        assert response.status_code == 200, response.text

        response = requests.get(
            TOPICS_ENDPOINT,
            headers={'Content-type': 'application/json'},
        )
        assert response.status_code == 200, response.text




    def test_06_napp_put_topic_pattern(self):
        """Test that a topic pattern can be overwritten after creation."""
        TOPICS_ENDPOINT = KYTOS_API + '/kafka_events/v1/topics'
        HEADERS = {'Content-type': 'application/json'}
        
        response = requests.post(
        TOPICS_ENDPOINT,
        json={"e2e_testing_topic": ["Pattern 1", "Pattern 2"]},
        headers=HEADERS,
        timeout=10,
        )
        assert response.status_code == 201, response.text

        response = requests.get(
            TOPICS_ENDPOINT,
            headers={'Content-type': 'application/json'},
        )
        assert response.status_code == 200, response.text
        
        response = requests.put(
        TOPICS_ENDPOINT + '/e2e_testing_topic',
        json=["Test is over and passed"],
        headers=HEADERS,
        timeout=10,
        )
        assert response.status_code == 200, response.text

        response = requests.get(
            TOPICS_ENDPOINT,
            headers={'Content-type': 'application/json'},
        )
        assert response.status_code == 200, response.text



    def test_105_topic_already_added(self):
        """
        Test POST /v1/topics 400 with an existent topic.
        """
        api_url = KYTOS_API + '/kafka_events/v1/topics'
        payload = {"mock_filter": ["kytos.mef_eline", "kytos.of_lldp"]}
        response = requests.post(
            api_url,
            data=json.dumps(payload),
            headers={'Content-type': 'application/json'},
            timeout=5
        )
        assert response.status_code == 201, response.text

        # Try to add the same topic again
        response = requests.post(
            api_url,
            data=json.dumps(payload),
            headers={'Content-type': 'application/json'},
            timeout=5
        )
        data = response.json()
        assert response.status_code == 400, response.text
        assert "is already added" in data["description"]

    def test_110_adding_invalid_pattern(self):
        """
        Test POST /v1/topics 400 with invalid pattern
        """
        api_url = KYTOS_API + '/kafka_events/v1/topics'
        payload = {"mock_filter": ["["]}
        response = requests.post(
            api_url,
            data=json.dumps(payload),
            headers={'Content-type': 'application/json'},
            timeout=5
        )
        data = response.json()
        assert response.status_code == 400, response.text
        assert "Invalid regex pattern" in data["description"]

    def test_115_remove_topic_not_found(self):
        """
        Test DELETE /v1/topics 404 with a non-existent topic.
        """
        api_url = KYTOS_API + '/kafka_events/v1/topics'
        response = requests.delete(
            api_url + '/non_existent_topic',
            headers={'Content-type': 'application/json'},
            timeout=5
        )
        assert response.status_code == 404, response.text

    def test_120_replace_topic_not_found(self):
        """
        Test PUT /v1/topics 404 with a non-existent topic.
        """
        api_url = KYTOS_API + '/kafka_events/v1/topics'
        payload = ["kytos.of_lldp"]
        response = requests.put(
            api_url + '/non_existent_topic',
            data=json.dumps(payload),
            headers={'Content-type': 'application/json'},
            timeout=5
        )
        assert response.status_code == 404, response.text

    def test_125_patch_topic_not_found(self):
        """
        Test PATCH /v1/topics 404 with a non-existent topic.
        """
        api_url = KYTOS_API + '/kafka_events/v1/topics'
        payload = ["kytos.of_lldp"]
        response = requests.patch(
            api_url + '/non_existent_topic',
            data=json.dumps(payload),
            headers={'Content-type': 'application/json'},
            timeout=5
        )
        assert response.status_code == 404, response.text
