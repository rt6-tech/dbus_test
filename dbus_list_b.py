import subprocess


def run_cmd(cmd: list[str]) -> tuple[int, str, str]:
    """Run a command safely and return (returncode, stdout, stderr)."""
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return result.returncode, result.stdout.strip(), result.stderr.strip()
    except FileNotFoundError:
        return 127, "", f"Command not found: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", f"Command timed out: {' '.join(cmd)}"


def list_services(bus_flag: str) -> list[str]:
    """Return well-known (human-readable) D-Bus service names on --user or --system."""
    rc, out, err = run_cmd(["busctl", bus_flag, "list", "--no-legend"])
    if rc == 0 and out:
        names: list[str] = []
        for line in out.splitlines():
            parts = line.split()
            if not parts:
                continue
            # busctl columns: NAME PID PROCESS USER CONNECTION UNIT SESSION DESCRIPTION
            name = parts[0]
            # Skip unique connection IDs like :1.42 unless no well-known name exists
            if not name.startswith(":"):
                names.append(name)
        return sorted(set(names))

    # Fallback to dbus-send if busctl is missing
    scope = "--session" if bus_flag == "--user" else "--system"
    rc, out, _ = run_cmd([
        "dbus-send", scope, "--dest=org.freedesktop.DBus",
        "--type=method_call", "--print-reply",
        "/org/freedesktop/DBus", "org.freedesktop.DBus.ListNames"
    ])
    names = []
    if rc == 0:
        for line in out.splitlines():
            line = line.strip()
            if line.startswith("string \"") and line.endswith("\""):
                val = line[len("string \""):-1]
                if not val.startswith(":"):
                    names.append(val)
    return sorted(set(names))


def inspect_service(bus_flag: str, service: str) -> None:
    """List object paths and introspect interfaces/methods/properties for a service."""
    print(f"\n=== Inspecting {service} ({bus_flag}) ===")

    # 1. Discover object paths using busctl tree
    rc, out, err = run_cmd(["busctl", bus_flag, "tree", service])
    if rc == 0 and out:
        print("Object paths:")
        print(out)
    else:
        print(f"Could not list object tree: {err or 'busctl unavailable'}")
        return

    # Extract object paths from `busctl tree` output
    paths = [
        line.split()[-1]
        for line in out.splitlines()
        if "/" in line and not line.strip().startswith("└─") and not line.strip().startswith("├─")
        or ("/" in line and line.strip().endswith("/"))
    ]
    # Cleanly parse lines containing a path token starting with '/'
    parsed_paths: list[str] = []
    for line in out.splitlines():
        for token in line.replace("└─", " ").replace("├─", " ").replace("│", " ").split():
            if token.startswith("/"):
                parsed_paths.append(token)
                break

    # 2. Introspect up to the first 3 object paths to see callable methods/properties
    for path in parsed_paths[:3]:
        rc_i, out_i, _ = run_cmd(["busctl", bus_flag, "introspect", service, path])
        if rc_i == 0 and out_i:
            print(f"\n--- Interfaces & Members at {path} ---")
            print(out_i)


def show_what_dbus_can_interact_with() -> None:
    print("=== Session Bus Services (--user) ===")
    session_services = list_services("--user")
    for svc in session_services:
        print(f"  {svc}")

    print("\n=== System Bus Services (--system) ===")
    system_services = list_services("--system")
    for svc in system_services:
        print(f"  {svc}")

    # Example interactive inspection if common services exist
    for target in ("org.freedesktop.Notifications", "org.mpris.MediaPlayer2.vlc"):
        if target in session_services:
            inspect_service("--user", target)
            break

    for target in ("org.freedesktop.UPower", "org.freedesktop.NetworkManager"):
        if target in system_services:
            inspect_service("--system", target)
            break


if __name__ == "__main__":
    show_what_dbus_can_interact_with()
