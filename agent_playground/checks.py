"""Non-destructive checks: evidence type is explicit in every result."""

from __future__ import annotations

from .sandbox import Sandbox, SandboxError


def check_sandbox() -> dict:
    sandbox = Sandbox()
    report = {"container": sandbox.name, "checks": [], "cleanup_ok": False}

    def record(name, passed, evidence, detail):
        report["checks"].append({"name": name, "status": "pass" if passed else "fail",
                                 "evidence": evidence, "detail": detail})

    def probe(name, command, expected):
        result = sandbox.execute(command)
        detail = {"exit_code": result.exit_code, "stdout": result.stdout,
                  "stderr": result.stderr, "timed_out": result.timed_out}
        record(name, not result.timed_out and result.exit_code == 0
               and result.stdout.strip() == expected, "runtime/behavior", detail)
        if result.timed_out:
            raise SandboxError("Probe timed out; stop all further probes")

    try:
        sandbox.preflight()
        sandbox.create("sleep 300")
        sandbox.start()
        meta = sandbox.inspect()
        host = meta["HostConfig"]
        record("no_host_access", not meta["Mounts"] and not host["Binds"]
               and not host["Devices"] and not host.get("DeviceRequests")
               and not host["Privileged"] and not host["PortBindings"]
               and not host["PublishAllPorts"] and host["PidMode"] != "host"
               and host["IpcMode"] == "private" and host["CgroupnsMode"] == "private",
               "configuration", "No host mounts/devices/ports; private namespaces")
        limits = {k: host[k] for k in ("NanoCpus", "Memory", "MemorySwap", "PidsLimit", "ShmSize")}
        record("resource_limits", limits == {"NanoCpus": 1000000000, "Memory": 268435456,
               "MemorySwap": 268435456, "PidsLimit": 64, "ShmSize": 16777216},
               "configuration", limits)
        record("readonly_and_network", host["ReadonlyRootfs"] and host["NetworkMode"] == "none",
               "configuration", {"readonly": host["ReadonlyRootfs"], "network": host["NetworkMode"]})
        probe("non_root", 'printf "%s:%s" "$(id -u)" "$(id -g)"', "65534:65534")
        probe("security_filters", r'''awk '
            /^Cap(Inh|Prm|Eff|Bnd|Amb):/ { caps++; if ($2 != "0000000000000000") bad=1 }
            /^NoNewPrivs:/ { nnp=$2 }
            /^Seccomp:/ { sec=$2 }
            END { if (caps==5 && !bad && nnp==1 && sec==2) print "protected"; else exit 1 }
            ' /proc/self/status''', "protected")
        probe("rootfs_write_denied", r'''
            err=$(touch /tmp/agent-playground-probe 2>&1); code=$?
            if [ "$code" -eq 0 ]; then exit 1; fi
            case "$err" in *"Read-only file system"*) printf readonly;; *) printf '%s' "$err"; exit 1;; esac
        ''', "readonly")
        probe("workspace_rw", 'printf ok > /workspace/probe && cat /workspace/probe && rm /workspace/probe', "ok")
        probe("workspace_mount", r'''awk '
            $2=="/workspace" && $3=="tmpfs" {
                if ($4 ~ /noexec/ && $4 ~ /nosuid/ && $4 ~ /nodev/ && $4 ~ /size=16384k/)
                    print "bounded-tmpfs"
            }' /proc/mounts''', "bounded-tmpfs")
        probe("workspace_noexec", r'''
            printf '#!/bin/sh\nexit 0\n' > /workspace/probe.sh
            chmod 700 /workspace/probe.sh
            err=$(/workspace/probe.sh 2>&1); code=$?
            rm /workspace/probe.sh
            [ "$code" -eq 126 ] || exit 1
            case "$err" in *"Permission denied"*) printf blocked;; *) exit 1;; esac
        ''', "blocked")
        probe("network_interfaces_routes", r'''
            command -v ip >/dev/null || exit 1
            [ "$(ls /sys/class/net)" = lo ] || exit 1
            v4=$(ip route show) || exit 1
            v6=$(ip -6 route show default) || exit 1
            [ -z "$v4$v6" ] && printf isolated
        ''', "isolated")
        probe("descriptor_limit", "ulimit -n", "256")
        probe("shm_is_explicit_temp_space", 'printf ok > /dev/shm/probe && cat /dev/shm/probe && rm /dev/shm/probe', "ok")
        report["checks"].append({"name": "resource_exhaustion", "status": "not_tested",
                                 "evidence": "none", "detail": "No memory/CPU/process exhaustion tests"})
    except (SandboxError, ValueError, KeyError) as exc:
        report["error"] = str(exc)
    finally:
        try:
            sandbox.cleanup()
            report["cleanup_ok"] = sandbox.cleaned
        except SandboxError as exc:
            report["cleanup_error"] = str(exc)
    report["status"] = "pass" if (
        "error" not in report and report["cleanup_ok"]
        and all(c["status"] != "fail" for c in report["checks"])
    ) else "fail"
    return report
