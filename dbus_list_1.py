import re
import subprocess
import xml.etree.ElementTree as ET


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


def introspect_xml(bus_flag: str, service: str, path: str) -> tuple[str | None, list[str]]:
    """Query D-Bus Introspectable.Introspect XML for a path; return (xml_text, child_paths)."""
    scope = "--session" if bus_flag == "--user" else "--system"
    rc, out, _ = run_cmd([
        "dbus-send", scope, f"--dest={service}",
        "--type=method_call", "--print-reply",
        path, "org.freedesktop.DBus.Introspectable.Introspect"
    ])
    if rc != 0 or not out:
        return None, []

    # Extract XML string body from dbus-send reply
    match = re.search(r'string\s+"(.*)"\s*$', out, flags=re.DOTALL)
    if not match:
        return None, []

    raw_xml = match.group(1).encode("utf-8").decode("unicode_escape")
    try:
        root = ET.fromstring(raw_xml)
    except ET.ParseError:
        return None, []

    children: list[str] = []
    base = "" if path == "/" else path.rstrip("/")
    for node in root.findall("node"):
        name = node.attrib.get("name")
        if name:
            child_path = f"{base}/{name}" if not name.startswith("/") else name
            children.append(child_path)

    return raw_xml, children


def parse_members_from_xml(xml_text: str) -> dict[str, list[str]]:
    """Parse methods, properties, and signals from D-Bus introspection XML."""
    root = ET.fromstring(xml_text)
    found = {"methods": [], "properties": [], "signals": []}

    for iface in root.findall("interface"):
        iface_name = iface.attrib.get("name", "")
        if iface_name.startswith("org.freedesktop.DBus."):
            continue

        for method in iface.findall("method"):
            m_name = method.attrib.get("name", "")
            args = [
                f"{a.attrib.get('name', 'arg')}:{a.attrib.get('type', '')}"
                for a in method.findall("arg")
                if a.attrib.get("direction", "in") == "in"
            ]
            found["methods"].append(f"{iface_name}.{m_name}({', '.join(args)})")

        for prop in iface.findall("property"):
            p_name = prop.attrib.get("name", "")
            p_type = prop.attrib.get("type", "")
            p_access = prop.attrib.get("access", "")
            found["properties"].append(f"{iface_name}.{p_name} [{p_type}, {p_access}]")

        for sig in iface.findall("signal"):
            s_name = sig.attrib.get("name", "")
            args = [
                f"{a.attrib.get('name', 'arg')}:{a.attrib.get('type', '')}"
                for a in sig.findall("arg")
            ]
            found["signals"].append(f"{iface_name}.{s_name}({', '.join(args)})")

    return found


def inspect_service_deep(bus_flag: str, service: str, fallback_paths: list[str] | None = None) -> None:
    """Walk object paths and print actionable methods, properties, and signals."""
    print(f"\n=== {service} ({bus_flag}) ===")

    visited: set[str] = set()
    queue: list[str] = ["/"]
    if fallback_paths:
        queue.extend(fallback_paths)

    any_output = False
    while queue and len(visited) < 25:
        path = queue.pop(0)
        if path in visited:
            continue
        visited.add(path)

        xml_text, children = introspect_xml(bus_flag, service, path)
        for child in children:
            if child not in visited:
                queue.append(child)

        if not xml_text:
            continue

        members = parse_members_from_xml(xml_text)
        if members["methods"] or members["properties"] or members["signals"]:
            any_output = True
            print(f"  Path: {path}")
            for m in members["methods"]:
                print(f"    [method]   {m}")
            for p in members["properties"]:
                print(f"    [property] {p}")
            for s in members["signals"]:
                print(f"    [signal]   {s}")

    if not any_output:
        print("  No non-DBus interfaces exposed yet (service may not be running or lacks D-Bus API).")


if __name__ == "__main__":
    inspect_service_deep(
        "--user",
        "org.freedesktop.Notifications",
        fallback_paths=["/org/freedesktop/Notifications"],
    )
    inspect_service_deep(
        "--user",
        "org.freedesktop.ScreenSaver",
        fallback_paths=["/org/freedesktop/ScreenSaver", "/ScreenSaver"],
    )
    inspect_service_deep(
        "--system",
        "org.freedesktop.UPower.PowerProfiles",
        fallback_paths=["/org/freedesktop/UPower/PowerProfiles", "/net/hadess/PowerProfiles"],
    )
    inspect_service_deep(
        "--system",
        "org.freedesktop.hostname1",
        fallback_paths=["/org/freedesktop/hostname1"],
    )
