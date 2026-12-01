import os
import re
import subprocess
from pathlib import Path


def run_cmd(cmd: list[str], timeout: int = 5) -> tuple[int, str, str]:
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


def read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None


def inspect_dbus_display_context() -> None:
    """Use D-Bus to inspect active login seat/session and kernel info."""
    print("=== 1. D-Bus Context (login1 & hostname1) ===")

    # Check active session type (x11 / wayland / tty) via loginctl / login1
    uid = str(os.getuid())
    rc, out, _ = run_cmd([
        "busctl", "--system", "get-property",
        "org.freedesktop.login1",
        f"/org/freedesktop/login1/user/_1000" if uid == "1000" else f"/org/freedesktop/login1/user/_{uid}",
        "org.freedesktop.login1.User",
        "Display",
    ])
    if rc == 0 and out:
        print(f"  User Display object: {out}")
        # Extract session path like "/org/freedesktop/login1/session/_31"
        m = re.search(r'"(/org/freedesktop/login1/session/[^"]+)"', out)
        if m:
            session_path = m.group(1)
            for prop in ("Type", "Class", "Active", "Remote"):
                rc_p, val_p, _ = run_cmd([
                    "busctl", "--system", "get-property",
                    "org.freedesktop.login1",
                    session_path,
                    "org.freedesktop.login1.Session",
                    prop,
                ])
                if rc_p == 0:
                    print(f"  Session.{prop}: {val_p}")

    # Kernel & OS version from hostname1
    for prop in ("KernelName", "KernelRelease", "OperatingSystemPrettyName"):
        rc_k, val_k, _ = run_cmd([
            "busctl", "--system", "get-property",
            "org.freedesktop.hostname1",
            "/org/freedesktop/hostname1",
            "org.freedesktop.hostname1",
            prop,
        ])
        if rc_k == 0:
            print(f"  hostname1.{prop}: {val_k}")


def inspect_pci_gpus() -> None:
    """List VGA/3D/Display PCI devices via lspci."""
    print("\n=== 2. PCI GPU Devices (lspci) ===")
    rc, out, err = run_cmd(["lspci", "-nnk"])
    if rc != 0:
        print(f"  lspci unavailable: {err}")
        return

    current_block: list[str] = []
    gpu_blocks: list[list[str]] = []
    for line in out.splitlines():
        if not line.startswith("\t") and not line.startswith(" "):
            if current_block and re.search(r"(VGA compatible controller|3D controller|Display controller)", current_block[0]):
                gpu_blocks.append(current_block)
            current_block = [line]
        else:
            current_block.append(line)

    if current_block and re.search(r"(VGA compatible controller|3D controller|Display controller)", current_block[0]):
        gpu_blocks.append(current_block)

    if not gpu_blocks:
        print("  No PCI display/GPU controllers found.")
        return

    for block in gpu_blocks:
        print(f"  {block[0]}")
        for extra in block[1:]:
            print(f"    {extra.strip()}")


def inspect_drm_and_hwmon() -> None:
    """Inspect DRM cards, connectors, drivers, clocks/VRAM (when exposed), and temps."""
    print("\n=== 3. DRM & Sysfs Details (/sys/class/drm) ===")
    drm_root = Path("/sys/class/drm")
    if not drm_root.exists():
        print("  /sys/class/drm not found.")
        return

    cards = sorted(
        p for p in drm_root.iterdir()
        if p.name.startswith("card") and "-" not in p.name
    )
    if not cards:
        print("  No DRM card* nodes found.")
        return

    for card in cards:
        print(f"  Card: {card.name}")
        device_dir = card / "device"

        for attr in ("vendor", "device", "subsystem_vendor", "subsystem_device", "power_state", "current_link_speed", "current_link_width"):
            val = read_text(device_dir / attr)
            if val is not None:
                print(f"    {attr}: {val}")

        driver_link = device_dir / "driver"
        if driver_link.exists():
            print(f"    driver: {driver_link.resolve().name}")

        # AMD / some drivers expose VRAM and busy percent in sysfs
        for amd_attr in ("mem_info_vram_total", "mem_info_vram_used", "gpu_busy_percent"):
            val = read_text(device_dir / amd_attr)
            if val is not None:
                print(f"    {amd_attr}: {val}")

        # Connected display outputs on this DRM card
        connectors = sorted(
            p for p in drm_root.iterdir()
            if p.name.startswith(f"{card.name}-")
        )
        for conn in connectors:
            status = read_text(conn / "status")
            enabled = read_text(conn / "enabled")
            modes = read_text(conn / "modes")
            top_mode = modes.splitlines()[0] if modes else "none"
            print(f"    connector {conn.name}: status={status}, enabled={enabled}, top_mode={top_mode}")

        # Associated hwmon sensors (temperatures, fan/power if exposed)
        hwmon_root = device_dir / "hwmon"
        if hwmon_root.exists():
            for hw in sorted(hwmon_root.iterdir()):
                hw_name = read_text(hw / "name") or hw.name
                for temp_input in sorted(hw.glob("temp*_input")):
                    raw_mc = read_text(temp_input)
                    if raw_mc and raw_mc.isdigit():
                        c_temp = int(raw_mc) / 1000.0
                        label_path = temp_input.with_name(temp_input.name.replace("_input", "_label"))
                        label = read_text(label_path) or temp_input.stem
                        print(f"    hwmon ({hw_name}) {label}: {c_temp:.1f} C")


def inspect_nvidia_and_graphics_apis() -> None:
    """Query nvidia-smi (if present) and OpenGL/Vulkan/VA-API summary."""
    print("\n=== 4. NVIDIA & Graphics API Details ===")

    rc, out, _ = run_cmd([
        "nvidia-smi",
        "--query-gpu=index,name,driver_version,vbios_version,pci.bus_id,temperature.gpu,utilization.gpu,utilization.memory,memory.used,memory.total,power.draw,clocks.gr,clocks.mem",
        "--format=csv,noheader",
    ])
    if rc == 0 and out:
        for row in out.splitlines():
            print(f"  [nvidia-smi] {row}")
    else:
        print("  [nvidia-smi] Not available or no NVIDIA driver active.")

    rc_gl, out_gl, _ = run_cmd(["glxinfo", "-B"])
    if rc_gl == 0 and out_gl:
        for line in out_gl.splitlines():
            if any(k in line for k in ("OpenGL vendor string", "OpenGL renderer string", "OpenGL version string", "Direct rendering")):
                print(f"  [glxinfo] {line.strip()}")

    rc_va, out_va, _ = run_cmd(["vainfo"])
    if rc_va == 0 and out_va:
        for line in out_va.splitlines()[:6]:
            print(f"  [vainfo] {line.strip()}")


if __name__ == "__main__":
    inspect_dbus_display_context()
    inspect_pci_gpus()
    inspect_drm_and_hwmon()
    inspect_nvidia_and_graphics_apis()
