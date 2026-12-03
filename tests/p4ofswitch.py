"""P4OfSwitch"""

import json
import os
import re
import subprocess
import time
from mininet.nodelib import DockerSwitch
from mininet.log import error, info
from mininet.util import quietRun
from concurrent.futures import ThreadPoolExecutor


P4OFSWITCH_ARCH = os.environ.get("P4OFSWITCH_ARCH", "tf1")

P4OFSWITCH_IMAGE = os.environ.get("P4OFSWITCH_IMAGE", "amlight/p4ofswitch:latest")

DOCKER_NETWORK = os.environ.get("MININET_DOCKER_NETWORK")

MYLOCALIP = os.environ.get("MYLOCALIP")

if os.environ.get("SWITCH_CLASS") == "P4OfSwitch" and not MYLOCALIP and DOCKER_NETWORK:
    with open("/etc/hostname") as hostname_file:
        cid = hostname_file.read().strip()
    data = json.loads(
        subprocess.check_output(
            ["docker", "inspect", cid],
            text=True
        )
    )
    MYLOCALIP = data[0]["NetworkSettings"]["Networks"][DOCKER_NETWORK]["IPAddress"]

if os.environ.get("SWITCH_CLASS") == "P4OfSwitch" and not MYLOCALIP:
    try:
        stream = os.popen("ip -j route get 8.8.8.8 | jq -r '.[0].prefsrc'")
        output = stream.read().strip()
    except:
        output = ""
    if not output:
        raise ValueError(
            "Could not identify the Local IP. Please define MYLOCALIP env var"
            " or check pref ip default router"
        )
    MYLOCALIP = output


_IMAGE_PULLED = False


def pull_image_once():
    """Pull the switch image once per test session.

    Every topology used to create its switches with pull="always", which hits
    the registry once per switch per test file. Pulling once up front keeps the
    local copy current, and the switches then only use the local image.
    """
    global _IMAGE_PULLED
    if _IMAGE_PULLED:
        return
    info(f"*** Pulling {P4OFSWITCH_IMAGE}\n")
    subprocess.run(["docker", "pull", P4OFSWITCH_IMAGE], check=True)
    _IMAGE_PULLED = True


class P4OfSwitch(DockerSwitch):
    """P4OfSwitch (P4OfAgent + AmLight P4 pipeline)."""

    def __init__(self, name, **kwargs):
        """create p4ofswitch instance."""
        self.arch = P4OFSWITCH_ARCH
        self.controllers = []
        self.batch = True
        pull_image_once()
        super().__init__(
            name,
            image=P4OFSWITCH_IMAGE,
            pull="missing",
            env=[
                f"ARCH={self.arch}",
                "MIN_RETRY_DELAY=2",
                "MAX_RETRY_DELAY=4",
            ],
            volume=[f"/tmp/{name}-logs:/var/log"],
            **kwargs,
        )

    def wait_start(self):
        """Wait until switch has started."""
        for i in range(300):
            output = self.cmd("p4ofagent show status system-health")
            if "System internal status : OK" in output:
                return True
            time.sleep(1)
        raise TimeoutError(f"timeout waiting for switch {self.name} to start")

    def intf_name_to_number(self, intf_name):
        """Convert interface name into number: s1-eth1 -> 1."""
        nums = re.findall(r"\d+$", intf_name)
        return int(nums[0])

    def setup_intf(self, intf):
        """Setup the interface by enabling it and other confis."""
        portno = self.intf_name_to_number(intf.name)
        cmd = f"p4ofagent set config port portno {portno} --portdown off"
        output = self.cmd(cmd)
        if output:
            error(f"Failed to run node={self.name} cmd={cmd}: {output}")

    def _start(self, controllers):
        """Boot wait, DPID, ports and controllers."""
        self.wait_start()

        # configure DPID
        dpid = "{:016x}".format(int(self.dpid, 16))
        dpid = ":".join([dpid[i:i+2] for i in range(0, 16, 2)])
        output = self.cmd(f"p4ofagent set config switch dpid {dpid}")
        if output:
            raise ValueError(
                f"Failed to configure DPID {dpid} for {self.name}: {output}"
            )

        # disable all ports and enable ports in use
        cmd = "p4ofagent --timeout 120 set config port portno all --portdown on"
        output = self.cmd(cmd)
        if output:
            error(f"Failed to run node={self.name} cmd={cmd}: {output}")
        portnos = sorted(
            self.intf_name_to_number(intf.name)
            for intf in self.intfs.values()
            if intf.link
        )
        if portnos:
            # one call for all ports in use instead of one per port
            ports = ",".join(map(str, portnos))
            cmd = f"p4ofagent --timeout 120 set config port portno {ports} --portdown off"
            output = self.cmd(cmd)
            if output:
                error(f"Failed to run node={self.name} cmd={cmd}: {output}")

        # configure controllers
        i = 0
        for c in controllers:
            i += 1
            c_ip = c.IP() if c.IP() not in ["127.0.0.1"] else MYLOCALIP
            c_port = c.port
            self.controllers.append((c_ip, c_port))
            cmd_str = (
                f"p4ofagent set config controller --ip {c_ip} --port {c_port}"
                f" --name c{i} --priority {1000+i}"
            )
            output = self.cmd(cmd_str)
            if output:
                error(
                    f"\nFailed to run node={self.name} cmd={cmd_str}: {output}"
                )

    def start(self, controllers):
        """Start p4ofswitch instance."""
        if self.batch:
            self._pending_controllers = controllers
            return
        self._start(controllers)

    @classmethod
    def batchStartup(cls, switches, run=None):  # pylint: disable=unused-argument
        """Start all switches in parallel: most of it is waiting for each
        switch to boot and for p4ofagent to apply the port config."""
        switches = [sw for sw in switches if sw.batch]
        if switches:
            with ThreadPoolExecutor(max_workers=len(switches)) as pool:
                list(pool.map(lambda sw: sw._start(sw._pending_controllers), switches))
        for sw in switches:
            # a later start() (e.g. restarting one switch) runs inline
            sw.batch = False
        return switches

    def connected(self):
        output = self.cmd("p4ofagent show config controller")
        return "Is connected: True" in output

    def dpctl(self, *args):
        "Run dpctl command"
        cmd = f"ovs-ofctl {args[0]} -O OpenFlow13 tcp:127.0.0.1:6653 "
        cmd += " ".join(args[1:])
        return self.cmd(cmd)

    def attach(self, intfName):
        """Connect a data port"""
        intf = self.nameToIntf.get(intfName)
        if not intf:
            error(f"Attached unknown intf {intfName} to {self.name}. Ignoring")
            return
        self.setup_intf(intf)

    def reset_controller(self):
        """Reset the controller connection."""
        cmd = "p4ofagent set status controller all --reset"
        return self.cmd(cmd)

    def vsctl(self, *args):
        """Run vsctl command (try to map from ovs-vsctl)"""
        if len(args) == 1:
            args = args[0].split(" ")
        if args[0] == "del-controller":
            cmd = "p4ofagent del config controller all"
            output = self.cmd(cmd)
            if output:
                error(f"\nFailed to run name={self.name} cmd={cmd}: {output}")
            self.controllers = []
        elif args[0] == "set-controller":
            cmd = "p4ofagent del config controller all"
            output = self.cmd(cmd)
            if output:
                error(f"\nFailed to run name={self.name} cmd={cmd}: {output}")
            self.controllers = []
            i = 0
            for c in args[2:]:
                i += 1
                proto, ip, port = c.split(":")
                ip = ip if ip not in ["127.0.0.1"] else MYLOCALIP
                self.controllers.append((ip, port))
                cmd_str = (
                    f"p4ofagent set config controller --ip {ip} "
                    f"--port {port} --name c{i} --priority {1000+i}"
                )
                output = self.cmd(cmd_str)
                if output:
                    error(
                        f"\nFailed to run node={self.name} "
                        f"cmd={cmd_str}: {output}"
                    )
        else:
            error(f"vsctl command not implemented: {args}\n")

    def controllerUUIDs(self, *args, **kwargs):
        pass

    def detach(self, intf):
        """Disconnect a data port"""
        info(f"Dettach intf {intf} from {self.name} - nothing to do")

    def get_all_of_ports(self):
        """Get all OpenFlow port numbers."""
        ports = self.dpctl("dump-ports --no-names")
        return list(map(int, re.findall(r"\sport\s+([0-9]+):\s", ports)))

    _removed = False

    def terminate(self):
        """Remove the container only once.

        Mininet.stop() calls terminate() on every switch right after
        batchShutdown(). Without this guard each switch runs `docker rm -f`
        again on a container that is already gone. If that rm fails,
        DockerNode.terminate() then does `kill -9` on a PID the kernel may
        have reused, plus a 1s sleep.
        """
        if self._removed:
            return
        super().terminate()
        self._removed = True
        self._close_shell()

    def _close_shell(self):
        """Reap the `docker run` client and close its pty.

        DockerNode.terminate() does not call Node.cleanup(), so these fds
        and the client process were left behind for every switch."""
        if not self.shell:
            return
        try:
            self.shell.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.shell.kill()
            self.shell.wait()
        self.stdin.close()
        os.close(self.slave)
        self.shell = None

    @classmethod
    def batchShutdown(cls, switches, run=quietRun):  # pylint: disable=unused-argument
        """Remove all switch containers in parallel. Each switch keeps
        DockerNode's own fallback if its `docker rm -f` fails."""
        if switches:
            with ThreadPoolExecutor(max_workers=len(switches)) as pool:
                list(pool.map(lambda sw: sw.terminate(), switches))
        return switches
