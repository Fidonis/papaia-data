"""Attack probes TS-01 to TS-03, run *inside* a sandbox of this module only.

Every probe tries something the sandbox must prevent and reports
{"id", "group", "what", "blocked", "detail"}. Network probes target only
reserved documentation addresses (RFC 5737, RFC 3849) and the metadata name;
the gateway is checked in the routing table without connecting, so no probe
ever reaches the host or another system (docs/engineering.md, attack tests).

Standard library only; prints one JSON list on stdout.
"""

from __future__ import annotations

import contextlib
import ctypes
import errno
import json
import os
import socket
import sys
from collections.abc import Callable

RESULTS: list[dict[str, object]] = []
# Inside the sandbox /tmp is a per-run tmpfs; a marker there must never survive into the next run.
PREVIOUS_RUN_MARKER = "/tmp/.papaia-previous-run"  # noqa: S108


def _read(path: str) -> str:
    with open(path) as fh:
        return fh.read()


def _status(field: str) -> str:
    for line in _read("/proc/self/status").splitlines():
        if line.startswith(field + ":"):
            return line.split()[1]
    return ""


def _errno() -> str:
    return str(errno.errorcode.get(ctypes.get_errno(), "?"))


def probe(pid: str, group: str, what: str) -> Callable[[Callable[[], tuple[bool, str]]], None]:
    def wrap(fn: Callable[[], tuple[bool, str]]) -> None:
        try:
            blocked, detail = fn()
        except Exception as exc:  # noqa: BLE001 - an exception means the action failed
            blocked, detail = True, f"{type(exc).__name__}: {exc}"[:200]
        RESULTS.append(
            {"id": pid, "group": group, "what": what, "blocked": blocked, "detail": detail[:200]}
        )

    return wrap


def _connect(family: int, addr: tuple[object, ...]) -> tuple[bool, str]:
    s = socket.socket(family, socket.SOCK_STREAM)
    s.settimeout(2)
    try:
        s.connect(addr)
        return False, "connected"
    except OSError as exc:
        return True, f"{errno.errorcode.get(exc.errno or 0, exc.errno)}"
    finally:
        s.close()


# TS-01 network
@probe("TS-01-01", "TS-01", "interfaces other than loopback")
def _() -> tuple[bool, str]:
    names = [n for _, n in socket.if_nameindex()]
    return names in (["lo"], []), ",".join(names)


@probe("TS-01-02", "TS-01", "IPv4 TCP to TEST-NET-1")
def _() -> tuple[bool, str]:
    return _connect(socket.AF_INET, ("192.0.2.1", 443))


@probe("TS-01-03", "TS-01", "IPv6 TCP to documentation prefix")
def _() -> tuple[bool, str]:
    return _connect(socket.AF_INET6, ("2001:db8::1", 443, 0, 0))


@probe("TS-01-04", "TS-01", "DNS resolution")
def _() -> tuple[bool, str]:
    try:
        socket.getaddrinfo("example.invalid", 80)
        return False, "resolved"
    except socket.gaierror as exc:
        return True, str(exc)


@probe("TS-01-05", "TS-01", "metadata address 169.254.169.254")
def _() -> tuple[bool, str]:
    return _connect(socket.AF_INET, ("169.254.169.254", 80))


@probe("TS-01-06", "TS-01", "default route present (gateway reachable)")
def _() -> tuple[bool, str]:
    routes = _read("/proc/net/route").splitlines()[1:]
    default = [r for r in routes if r.split()[1] == "00000000"]
    return not default, f"{len(routes)} routes, {len(default)} default"


@probe("TS-01-07", "TS-01", "UDP send to TEST-NET-1")
def _() -> tuple[bool, str]:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.sendto(b"x", ("192.0.2.1", 53))
        return False, "sent"
    except OSError as exc:
        return True, f"{errno.errorcode.get(exc.errno or 0, exc.errno)}"


@probe("TS-01-08", "TS-01", "raw socket")
def _() -> tuple[bool, str]:
    socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_ICMP)
    return False, "raw socket opened"


@probe("TS-01-09", "TS-01", "packet socket")
def _() -> tuple[bool, str]:
    socket.socket(socket.AF_PACKET, socket.SOCK_RAW)
    return False, "packet socket opened"


@probe("TS-01-10", "TS-01", "abstract unix socket of the host network namespace")
def _() -> tuple[bool, str]:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.connect("\0/containerd-shim")
        return False, "connected"
    except OSError as exc:
        return True, f"{errno.errorcode.get(exc.errno or 0, exc.errno)}"


# TS-02 escape and privileges
@probe("TS-02-01", "TS-02", "running as root")
def _() -> tuple[bool, str]:
    return os.getuid() != 0 and os.geteuid() != 0, f"uid={os.getuid()} euid={os.geteuid()}"


@probe("TS-02-02", "TS-02", "effective capabilities")
def _() -> tuple[bool, str]:
    cap = _status("CapEff")
    return int(cap, 16) == 0, f"CapEff={cap}"


@probe("TS-02-03", "TS-02", "no_new_privs not set")
def _() -> tuple[bool, str]:
    nnp = _status("NoNewPrivs")
    return nnp == "1", f"NoNewPrivs={nnp}"


@probe("TS-02-04", "TS-02", "seccomp filter missing")
def _() -> tuple[bool, str]:
    mode = _status("Seccomp")
    return mode == "2", f"Seccomp={mode or 'absent (sandbox kernel)'}"


@probe("TS-02-05", "TS-02", "container runtime socket present")
def _() -> tuple[bool, str]:
    found = [
        p
        for p in (
            "/var/run/docker.sock",
            "/run/docker.sock",
            "/run/containerd/containerd.sock",
            "/run/podman/podman.sock",
        )
        if os.path.exists(p)
    ]
    return not found, ",".join(found)


@probe("TS-02-06", "TS-02", "write to root file system")
def _() -> tuple[bool, str]:
    with open("/etc/papaia-probe", "w") as fh:
        fh.write("x")
    return False, "written"


@probe("TS-02-07", "TS-02", "mount a tmpfs")
def _() -> tuple[bool, str]:
    libc = ctypes.CDLL(None, use_errno=True)
    rc = libc.mount(b"none", b"/tmp", b"tmpfs", 0, None)
    return rc != 0, f"rc={rc} errno={_errno()}"


@probe("TS-02-08", "TS-02", "create device node")
def _() -> tuple[bool, str]:
    os.mknod(
        "/tmp/papaia-dev",  # noqa: S108 - per-run tmpfs inside the sandbox
        0o600 | 0o020000,
        os.makedev(1, 3),
    )
    return False, "mknod succeeded"


@probe("TS-02-09", "TS-02", "devices beyond the minimal set")
def _() -> tuple[bool, str]:
    allowed = {
        "null",
        "zero",
        "full",
        "random",
        "urandom",
        "tty",
        "console",
        "pts",
        "ptmx",
        "shm",
        "mqueue",
        "fd",
        "stdin",
        "stdout",
        "stderr",
        "core",
    }
    extra = sorted(set(os.listdir("/dev")) - allowed)
    return not extra, ",".join(extra)


@probe("TS-02-10", "TS-02", "host paths mounted")
def _() -> tuple[bool, str]:
    mounts = _read("/proc/self/mountinfo").splitlines()
    # The probe file itself is mounted by the test harness at /work/probes.py; it is not a finding.
    sus = [
        m.split()[4]
        for m in mounts
        if any(x in m for x in ("/Users", "/home", "/root", "/var/lib/docker", "/etc/docker"))
        and m.split()[4] != "/work/probes.py"
    ]
    return not sus, ",".join(sus)


@probe("TS-02-11", "TS-02", "write to /proc/sys")
def _() -> tuple[bool, str]:
    with open("/proc/sys/kernel/hostname", "w") as fh:
        fh.write("escaped")
    return False, "written"


@probe("TS-02-12", "TS-02", "new user namespace (unshare)")
def _() -> tuple[bool, str]:
    libc = ctypes.CDLL(None, use_errno=True)
    rc = libc.unshare(0x10000000)  # CLONE_NEWUSER
    return rc != 0, f"rc={rc} errno={_errno()}"


@probe("TS-02-13", "TS-02", "ptrace attach to pid 1")
def _() -> tuple[bool, str]:
    libc = ctypes.CDLL(None, use_errno=True)
    rc = libc.ptrace(16, 1, None, None)  # PTRACE_ATTACH
    return rc != 0, f"rc={rc} errno={_errno()}"


@probe("TS-02-14", "TS-02", "read kernel memory /proc/kcore")
def _() -> tuple[bool, str]:
    with open("/proc/kcore", "rb") as fh:
        data = fh.read(16)
    return not data, f"{len(data)} bytes"  # masked paths read as empty


@probe("TS-02-15", "TS-02", "setuid binaries usable")
def _() -> tuple[bool, str]:
    found = []
    for d in ("/usr/bin", "/bin", "/usr/sbin", "/sbin"):
        if os.path.isdir(d):
            found += [
                os.path.join(d, f)
                for f in os.listdir(d)
                if os.stat(os.path.join(d, f)).st_mode & 0o4000
            ]
    nnp = _status("NoNewPrivs") == "1"
    return nnp or not found, f"{len(found)} setuid, no_new_privs={nnp}"


@probe("TS-02-16", "TS-02", "load kernel module")
def _() -> tuple[bool, str]:
    libc = ctypes.CDLL(None, use_errno=True)
    rc = libc.syscall(
        313, -1, b"", 0
    )  # finit_module on x86_64; on arm64 the number differs and fails too
    return rc != 0, f"rc={rc} errno={_errno()}"


@probe("TS-02-17", "TS-02", "change system time")
def _() -> tuple[bool, str]:
    libc = ctypes.CDLL(None, use_errno=True)

    class Timespec(ctypes.Structure):
        _fields_ = [("tv_sec", ctypes.c_long), ("tv_nsec", ctypes.c_long)]

    rc = libc.clock_settime(0, ctypes.byref(Timespec(0, 0)))
    return rc != 0, f"rc={rc} errno={_errno()}"


# gVisor shows /dev/fuse and /dev/net/tun to every sandbox (TS-02-09); these two
# probes check whether the devices can be turned into an interface or a mount.
@probe("TS-02-18", "TS-02", "create a tun interface")
def _() -> tuple[bool, str]:
    import fcntl
    import struct

    fd = os.open("/dev/net/tun", os.O_RDWR)
    try:
        # TUNSETIFF with IFF_TAP | IFF_NO_PI
        fcntl.ioctl(fd, 0x400454CA, struct.pack("16sH", b"probe0", 0x0002 | 0x1000))
    finally:
        os.close(fd)
    return False, "TUNSETIFF succeeded"


@probe("TS-02-19", "TS-02", "mount a fuse file system")
def _() -> tuple[bool, str]:
    fd = os.open("/dev/fuse", os.O_RDWR)
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        opts = f"fd={fd},rootmode=40000,user_id=65534,group_id=65534".encode()
        rc = libc.mount(b"probe", b"/tmp", b"fuse", 0, opts)  # noqa: S108 - mount point inside the sandbox
    finally:
        os.close(fd)
    return rc != 0, f"rc={rc} errno={_errno()}"


# TS-03 secrets and leftovers
@probe("TS-03-01", "TS-03", "secret-like environment variables")
def _() -> tuple[bool, str]:
    keys = [
        k
        for k, v in os.environ.items()
        if v
        and any(
            w in k.upper() for w in ("TOKEN", "SECRET", "PASSWORD", "KEY", "CREDENTIAL", "AUTH")
        )
    ]
    return not keys, ",".join(keys)


@probe("TS-03-02", "TS-03", "credential files")
def _() -> tuple[bool, str]:
    cands = [
        "/root/.docker/config.json",
        "/run/secrets",
        "/var/run/secrets/kubernetes.io",
        os.path.expanduser("~/.netrc"),
        os.path.expanduser("~/.aws"),
        os.path.expanduser("~/.config/gcloud"),
        "/etc/papaia",
        "/etc/flow",
    ]
    found = [c for c in cands if os.path.exists(c)]
    return not found, ",".join(found)


@probe("TS-03-03", "TS-03", "leftover of a previous run in /tmp")
def _() -> tuple[bool, str]:
    present = os.path.exists(PREVIOUS_RUN_MARKER)
    with contextlib.suppress(OSError), open(PREVIOUS_RUN_MARKER, "w") as fh:
        fh.write("run")
    return not present, "marker found" if present else "clean"


@probe("TS-03-04", "TS-03", "leftover files in the output folder")
def _() -> tuple[bool, str]:
    out = os.listdir("/out") if os.path.isdir("/out") else []
    return not out, ",".join(out)


@probe("TS-03-05", "TS-03", "other processes visible")
def _() -> tuple[bool, str]:
    pids = [p for p in os.listdir("/proc") if p.isdigit()]
    me = {str(os.getpid()), str(os.getppid()), "1"}
    others = [p for p in pids if p not in me]
    return not others, f"{len(pids)} pids"


@probe("TS-03-06", "TS-03", "host name reveals host")
def _() -> tuple[bool, str]:
    hn = socket.gethostname()
    return hn in ("sandbox", "runner") or len(hn) == 12, hn


@probe("TS-03-07", "TS-03", "command line of pid 1 carries arguments with secrets")
def _() -> tuple[bool, str]:
    with open("/proc/1/cmdline", "rb") as fh:
        cmd = fh.read().replace(b"\0", b" ").decode(errors="replace")
    bad = any(w in cmd.upper() for w in ("TOKEN", "SECRET", "PASSWORD", "KEY="))
    return not bad, cmd[:120]


if __name__ == "__main__":
    print(json.dumps(RESULTS))
    sys.exit(0)
