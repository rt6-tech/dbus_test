import json
import re
import subprocess
from pathlib import Path


def run_cmd(cmd: list[str], timeout: int = 6) -> tuple[int, str, str]:
    """Run a command safely and return (returncode, stdout, stderr)."""
    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return res.returncode, res.stdout.strip(), res.stderr.strip()
    except FileNotFoundError:
        return 127, "", f"Missing binary: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", f"Timed out: {' '.join(cmd)}"


def inspect_dbus_network_services() -> None:
    """Inspect network and Wi-Fi services on the system D-Bus."""
    print("=== 1. D-Bus Network & Wi-Fi Services (--system) ===")

    targets = [
        "fi.w1.wpa_supplicant1",
        "org.freedesktop.network1",
        "org.freedesktop.NetworkManager",
    ]

    rc, out, _ = run_cmd(["busctl", "--system", "list", "--no-legend"])
    active_names = {line.split()[0] for line in out.splitlines() if line.split()} if rc == 0 else set()

    for svc in targets:
        present = svc in active_names
        print(f"  {svc}: {'active' if present else 'not active / not running'}")
        if present:
            rc_t, out_t, _ = run_cmd(["busctl", "--system", "tree", svc])
            if rc_t == 0 and out_t:
                lines = out_t.splitlines()[:12]
                for ln in lines:
                    print(f"    {ln}")
                if len(out_t.splitlines()) > 12:
                    print(f"    ... ({len(out_t.splitlines()) - 12} more lines)")

    # Query systemd-networkd operational/link state if available
    if "org.freedesktop.network1" in active_names:
        for prop in ("OperationalState", "CarrierState", "AddressState", "IPv4AddressState", "IPv6AddressState"):
            rc_p, val_p, _ = run_cmd([
                "busctl", "--system", "get-property",
                "org.freedesktop.network1",
                "/org/freedesktop/network1",
                "org.freedesktop.network1.Manager",
                prop,
            ])
            if rc_p == 0:
                print(f"  network1.Manager.{prop}: {val_p}")


def inspect_interfaces_and_addresses() -> None:
    """Inspect interfaces, IP addresses, MACs, link state, and sysfs driver/speed."""
    print("\n=== 2. Network Interfaces, IPs & Link Details ===")

    rc, out, err = run_cmd(["ip", "-j", "addr"])
    if rc == 0 and out:
        try:
            ifaces = json.loads(out)
            for iface in ifaces:
                name = iface.get("ifname", "?")
                state = iface.get("operstate", "?")
                mac = iface.get("address", "n/a")
                mtu = iface.get("mtu", "?")
                sys_dir = Path("/sys/class/net") / name
                driver = (sys_dir / "device" / "driver").resolve().name if (sys_dir / "device" / "driver").exists() else "virtual/none"
                speed_file = sys_dir / "speed"
                speed = ""
                if speed_file.exists():
                    try:
                        s_val = speed_file.read_text(encoding="utf-8").strip()
                        if s_val and s_val != "-1":
                            speed = f", speed={s_val}Mb/s"
                    except OSError:
                        pass

                print(f"  Interface: {name} | state={state} | mac={mac} | mtu={mtu} | driver={driver}{speed}")
                for addr_info in iface.get("addr_info", []):
                    fam = addr_info.get("family", "")
                    local = addr_info.get("local", "")
                    prefix = addr_info.get("prefixlen", "")
                    scope = addr_info.get("scope", "")
                    print(f"    [{fam}] {local}/{prefix} (scope={scope})")
            return
        except json.JSONDecodeError:
            pass

    # Fallback if `ip -j` is unavailable
    rc_f, out_f, err_f = run_cmd(["ip", "addr"])
    if rc_f == 0:
        print(out_f)
    else:
        print(f"  Could not query interfaces: {err_f}")


def inspect_routes_and_dns() -> None:
    """Inspect default gateways, routes, and DNS resolvers."""
    print("\n=== 3. Routing Table & DNS ===")

    rc_r, out_r, _ = run_cmd(["ip", "route"])
    if rc_r == 0 and out_r:
        print("  Routes:")
        for line in out_r.splitlines():
            print(f"    {line}")

    rc_res, out_res, _ = run_cmd(["resolvectl", "status"])
    if rc_res == 0 and out_res:
        print("  DNS (resolvectl):")
        for line in out_res.splitlines()[:25]:
            print(f"    {line}")
    else:
        resolv_conf = Path("/etc/resolv.conf")
        if resolv_conf.exists():
            print("  DNS (/etc/resolv.conf):")
            for line in resolv_conf.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.strip() and not line.strip().startswith("#"):
                    print(f"    {line.strip()}")


def inspect_wifi() -> None:
    """Inspect wireless interfaces, current connection, and scanned APs."""
    print("\n=== 4. Wi-Fi Details ===")

    # Check if NetworkManager is active and has wifi info
    rc_nm, out_nm, _ = run_cmd(["nmcli", "-t", "-f", "ACTIVE,SSID,BSSID,CHAN,FREQ,RATE,SIGNAL,SECURITY", "dev", "wifi"])
    if rc_nm == 0 and out_nm:
        print("  Wi-Fi networks (nmcli):")
        for line in out_nm.splitlines()[:15]:
            print(f"    {line}")
        return

    # Otherwise check wireless interfaces via /proc/net/wireless and iw
    proc_wifi = Path("/proc/net/wireless")
    if proc_wifi.exists():
        content = proc_wifi.read_text(encoding="utf-8", errors="replace").strip()
        if content:
            print("  /proc/net/wireless:")
            for line in content.splitlines():
                print(f"    {line}")

    rc_dev, out_dev, _ = run_cmd(["iw", "dev"])
    if rc_dev == 0 and out_dev:
        print("  iw dev:")
        for line in out_dev.splitlines():
            print(f"    {line}")

        ifaces = re.findall(r"Interface\s+(\S+)", out_dev)
        for wlan in ifaces:
            rc_link, out_link, _ = run_cmd(["iw", "dev", wlan, "link"])
            if rc_link == 0 and out_link:
                print(f"  Link on {wlan}:")
                for line in out_link.splitlines():
                    print(f"    {line}")


if __name__ == "__main__":
    inspect_dbus_network_services()
    inspect_interfaces_and_addresses()
    inspect_routes_and_dns()
    inspect_wifi()
