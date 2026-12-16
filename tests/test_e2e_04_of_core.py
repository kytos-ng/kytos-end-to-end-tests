import os
import socket
import struct
import time

import pytest
import requests

from tests.helpers import NetworkTest

CONTROLLER = '127.0.0.1'
KYTOS_API = f'http://{CONTROLLER}:8181/api/kytos'


class TestE2EOfCoreMalformed:
    """Abuse-case coverage for malformed OpenFlow 1.3 messages (OF-02..05).

    A fake switch opens a plain-TCP connection to the controller's OpenFlow
    port, completes the HELLO, and sends a crafted FlowMod. A malformed
    message must not destabilise the controller and must be handled
    gracefully (rejected/logged, connection dropped), not surface as an
    unhandled exception escaping the message parser.
    """

    net = None

    OF_PORT = 6653
    LOG_FILE = '/var/log/syslog'

    # A valid OF1.3 HELLO (version 0x04, type 0, length 8, xid 1).
    OF_HELLO = bytes.fromhex("0400000800000001")

    # Marker left in the controller log when an exception escapes a message
    # handler (an unhandled exception), unlike a cleanly-rejected message.
    TRACEBACK_MARKER = "Traceback (most recent call last)"

    XFAIL_REASON = (
        "A FlowMod whose instruction type is OFPIT_EXPERIMENTER (0xFFFF) "
        "makes python-openflow raise an unhandled TypeError on unpack "
        "(kytos-ng/python-openflow#114, fix in python-openflow#115). of_core "
        "only catches UnpackException and AttributeError, so the TypeError "
        "escapes unpack and the message surfaces as an unhandled-exception "
        "traceback instead of being handled cleanly."
    )

    # Wire markers used to locate the bytes to mutate in a packed FlowMod.
    _INSTR_APPLY_ACTIONS = bytes([0x00, 0x04, 0x00, 0x18])   # type=4 len=24
    _ACTION_OUTPUT = bytes([0x00, 0x00, 0x00, 0x10,          # type=0 len=16
                            0x00, 0x00, 0x00, 0x01])         # port=1
    _OXM_IN_PORT = bytes([0x80, 0x00, 0x00, 0x04,            # class/field/len
                          0x00, 0x00, 0x00, 0x01])           # value=1

    def setup_method(self, method):
        """Start the controller clean before each test."""
        self.net.start_controller(clean_config=True, enable_all=True)
        self.net.wait_switches_connect()
        time.sleep(10)

    @classmethod
    def setup_class(cls):
        cls.net = NetworkTest(CONTROLLER)
        cls.net.start(start_controller=False)

    @classmethod
    def teardown_class(cls):
        cls.net.stop()

    # -- crafted-packet builders ------------------------------------------

    @staticmethod
    def _flow_mod():
        """Return a valid OF1.3 FlowMod (in_port match, one output action)."""
        from pyof.v0x04.controller2switch.flow_mod import (FlowMod,
                                                           FlowModCommand)
        from pyof.v0x04.common.flow_instructions import InstructionApplyAction
        from pyof.v0x04.common.action import ActionOutput, ListOfActions
        from pyof.v0x04.common.flow_match import (Match, OxmTLV,
                                                  OxmOfbMatchField)
        match = Match()
        match.oxm_match_fields.append(OxmTLV(
            oxm_field=OxmOfbMatchField.OFPXMT_OFB_IN_PORT,
            oxm_value=bytes([0, 0, 0, 1])))
        flow_mod = FlowMod(
            xid=1, command=FlowModCommand.OFPFC_ADD, match=match,
            instructions=[InstructionApplyAction(
                actions=ListOfActions([ActionOutput(port=1)]))])
        return bytearray(flow_mod.pack())

    @staticmethod
    def _locate(raw, pattern):
        """Return the unique offset of ``pattern`` in ``raw``."""
        index = raw.find(pattern)
        assert index != -1, f"pattern {pattern.hex()} not found"
        assert raw.find(pattern, index + 1) == -1, \
            f"pattern {pattern.hex()} is not unique"
        return index

    @staticmethod
    def _finalize(raw):
        """Fix the version and length header fields and return bytes."""
        raw[0] = 0x04
        struct.pack_into(">H", raw, 2, len(raw))
        return bytes(raw)

    @classmethod
    def flow_mod_experimenter_instruction(cls):
        """FlowMod whose instruction type is OFPIT_EXPERIMENTER (0xFFFF)."""
        raw = cls._flow_mod()
        struct.pack_into(">H", raw, cls._locate(raw, cls._INSTR_APPLY_ACTIONS),
                         0xFFFF)
        return cls._finalize(raw)

    @classmethod
    def flow_mod_unknown_action(cls):
        """FlowMod with an unknown (invalid) action type."""
        raw = cls._flow_mod()
        struct.pack_into(">H", raw, cls._locate(raw, cls._ACTION_OUTPUT),
                         0x0ABC)
        return cls._finalize(raw)

    @classmethod
    def flow_mod_oversized_oxm(cls):
        """FlowMod whose OXM match field declares a length beyond the buffer.
        """
        raw = cls._flow_mod()
        raw[cls._locate(raw, cls._OXM_IN_PORT) + 3] = 0x7F
        return cls._finalize(raw)

    @classmethod
    def flow_mod_oversized_instruction(cls):
        """FlowMod whose instruction declares a length beyond the buffer."""
        raw = cls._flow_mod()
        struct.pack_into(">H", raw,
                         cls._locate(raw, cls._INSTR_APPLY_ACTIONS) + 2,
                         0x0FFF)
        return cls._finalize(raw)

    # -- helpers ----------------------------------------------------------

    def core_status(self):
        """Return the controller status payload."""
        response = requests.get(f'{KYTOS_API}/core/status/', timeout=10)
        assert response.status_code == 200, response.text
        return response.json()

    @classmethod
    def require_log_offset(cls):
        """Return the current log size, or skip if the log is unreadable.

        The log is how we observe whether the parser handled the message
        cleanly, so a missing/unreadable log must skip rather than let the
        checks pass vacuously.
        """
        try:
            with open(cls.LOG_FILE):
                return os.path.getsize(cls.LOG_FILE)
        except OSError:
            pytest.skip(f"controller log {cls.LOG_FILE} is not available")

    @classmethod
    def log_since(cls, offset):
        """Return log content written after ``offset``."""
        with open(cls.LOG_FILE, errors='replace') as log:
            log.seek(offset)
            return log.read()

    def exchange(self, payload):
        """Act as a fake switch: HELLO, send ``payload``, and report whether
        the controller closed the connection (observed EOF or RST)."""
        sock = socket.create_connection((CONTROLLER, self.OF_PORT), timeout=10)
        try:
            sock.sendall(self.OF_HELLO)
            time.sleep(1)                 # let the controller process HELLO
            try:
                sock.sendall(payload)
            except (ConnectionResetError, BrokenPipeError):
                return True               # already closed/reset by controller
            sock.settimeout(5)
            deadline = time.time() + 6
            try:
                while time.time() < deadline:
                    if sock.recv(4096) == b'':
                        return True        # controller closed the connection
            except (ConnectionResetError, BrokenPipeError):
                return True                # controller reset the connection
            except OSError:
                return False
            return False
        finally:
            sock.close()

    def assert_tolerated(self, payload):
        """Send ``payload`` and assert the controller stays healthy with no
        unhandled exception escaping the parser."""
        assert self.core_status()['response'] == 'running'
        offset = self.require_log_offset()

        self.exchange(payload)
        time.sleep(2)

        new_logs = self.log_since(offset)
        assert self.core_status()['response'] == 'running'
        assert self.TRACEBACK_MARKER not in new_logs, new_logs[-2000:]

    # -- tests ------------------------------------------------------------

    @pytest.mark.xfail(reason=XFAIL_REASON, strict=False)
    def test_010_malformed_experimenter_instruction_is_handled(self):
        """A crafted FlowMod with an OFPIT_EXPERIMENTER instruction must be
        handled gracefully: the controller stays running and the parser does
        not leak an unhandled exception for the message."""
        assert self.core_status()['response'] == 'running'
        offset = self.require_log_offset()

        self.exchange(self.flow_mod_experimenter_instruction())
        time.sleep(2)

        new_logs = self.log_since(offset)
        assert self.core_status()['response'] == 'running'
        assert self.TRACEBACK_MARKER not in new_logs, new_logs[-2000:]

    def test_020_unknown_action_type_is_rejected(self):
        """An unknown action type must be rejected cleanly: the controller
        closes the connection and leaks no unhandled exception."""
        assert self.core_status()['response'] == 'running'
        offset = self.require_log_offset()

        closed = self.exchange(self.flow_mod_unknown_action())
        time.sleep(2)

        new_logs = self.log_since(offset)
        assert closed, "controller did not close the connection on bad input"
        assert self.core_status()['response'] == 'running'
        assert self.TRACEBACK_MARKER not in new_logs, new_logs[-2000:]

    def test_030_oversized_oxm_length_is_handled(self):
        """An OXM field declaring more bytes than present must not make the
        parser over-read or crash the controller."""
        self.assert_tolerated(self.flow_mod_oversized_oxm())

    def test_040_oversized_instruction_length_is_handled(self):
        """An instruction declaring more bytes than present must not make the
        parser over-read or crash the controller."""
        self.assert_tolerated(self.flow_mod_oversized_instruction())
