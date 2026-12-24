"""Contract tests for the custom OV9281 high-speed driver patch."""

import hashlib
import subprocess
from pathlib import Path

import pytest


def test_320x200_vertical_offset_preserves_native_sensor_window():
    patch = (Path(__file__).parents[1] / "drivers/ov9281/ov9282-high-speed.patch").read_text()

    assert "mode->width == 320 && mode->height == 200" in patch
    assert "y_start = 150 + 2 * offset" in patch
    assert "y_end = 665 + 2 * offset" in patch
    assert "return clamp(strip_y_offset, -75, 75)" in patch


def test_320x200_native_readout_matches_full_frame_optical_center():
    patch = (Path(__file__).parents[1] / "drivers/ov9281/ov9282-high-speed.patch").read_text()
    mode = patch.split("static const struct ov9282_reg mode_320x200_regs[] = {", 1)[1]
    mode = mode.split("};", 1)[0]

    # A stationary target at 53.1% in the 640x400 mode appeared at 68.8% in
    # the nominally centered fast mode. Hardware comparison showed two native
    # columns per output pixel, requiring a 96-column rightward correction.
    assert "{0x3800, 0x01}" in mode
    assert "{0x3801, 0x50}" in mode
    assert "{0x3804, 0x04}" in mode
    assert "{0x3805, 0x7f}" in mode


def test_vertical_offset_uses_kernel_safe_group_writable_permissions():
    patch = (Path(__file__).parents[1] / "drivers/ov9281/ov9282-high-speed.patch").read_text()

    assert "module_param(strip_y_offset, int, 0664)" in patch
    assert "module_param(strip_y_offset, int, 0666)" not in patch


def test_installer_uses_running_kernel_headers_without_full_kernel_build():
    installer = (
        Path(__file__).parents[1] / "scripts/setup/install_ov9281_high_speed_driver.sh"
    ).read_text()

    assert 'KERNEL_BUILD="/lib/modules/$KERNEL_RELEASE/build"' in installer
    assert 'git apply --recount "$PATCH_FILE"' in installer
    assert 'make -C "$SOURCE_DIR" -j"$JOBS"' not in installer


INSTALLER = Path(__file__).parents[1] / "scripts/setup/install_ov9281_high_speed_driver.sh"


def _prepare_source(tmp_path, *, kernel="6.18.50", served=b"", pinned=None, given=""):
    """Run the installer's own source step with apt and the network faked."""
    text = INSTALLER.read_text()
    functions = text[
        text.index("pinned_driver_source() {") : text.index("\nprepare_driver_source\n")
    ]
    served_file = tmp_path / "served.c"
    served_file.write_bytes(served)
    pin = f"pinned_driver_source() {{ echo 'abc {pinned}'; }}" if pinned else ""
    script = f"""set -euo pipefail
{functions}
{pin}
apt-cache() {{ echo 'linux-source-6.18 | 1:6.18.65-1+rpt1 | http://example trixie/main'; }}
apt-get() {{ echo 'apt-get must not run' >&2; exit 9; }}
curl() {{ while [[ "$1" != -o ]]; do shift; done; cp '{served_file}' "$2"; echo "$3" >&2; }}
KERNEL_VERSION={kernel}; SOURCE_PACKAGE=linux-source-6.18; KERNEL_SOURCE='{given}'
DRIVER_FILE=drivers/media/i2c/ov9282.c; WORK_ROOT='{tmp_path}/work'
MODULE_ROOT="$WORK_ROOT/module-root"; MODULE_DIR="$MODULE_ROOT/drivers/media/i2c"
prepare_driver_source
"""
    done = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=False)
    return done, tmp_path / "work/module-root/drivers/media/i2c/ov9282.c"


def test_installer_uses_the_pinned_file_when_apt_only_lists_a_newer_kernel(tmp_path):
    served = b"stock driver\n"
    done, driver = _prepare_source(
        tmp_path, served=served, pinned=hashlib.sha256(served).hexdigest()
    )
    assert done.returncode == 0, done.stderr
    assert "https://raw.githubusercontent.com/raspberrypi/linux/abc/" in done.stderr
    assert driver.read_bytes() == served
    assert driver.with_name("Makefile").read_text() == "obj-m += ov9282.o\n"


def test_installer_refuses_a_download_that_is_not_the_pinned_file(tmp_path):
    done, driver = _prepare_source(tmp_path, served=b"something else\n")
    assert done.returncode != 0
    assert "not the expected file" in done.stderr
    assert not driver.exists()


def test_installer_stops_for_a_kernel_with_no_package_and_no_pin(tmp_path):
    done, driver = _prepare_source(tmp_path, kernel="6.18.51")
    assert done.returncode == 1
    assert "OPENFLIGHT_KERNEL_SOURCE" in done.stderr
    assert not driver.exists()


@pytest.mark.parametrize("as_tree", [False, True])
def test_installer_uses_the_source_it_is_given(tmp_path, as_tree):
    given = tmp_path / "tree/drivers/media/i2c/ov9282.c"
    given.parent.mkdir(parents=True)
    given.write_text("mine\n")
    done, driver = _prepare_source(tmp_path, given=tmp_path / "tree" if as_tree else given)
    assert done.returncode == 0, done.stderr
    assert driver.read_text() == "mine\n"


def test_installer_stops_when_the_given_source_is_missing(tmp_path):
    done, _driver = _prepare_source(tmp_path, given=tmp_path / "nowhere")
    assert done.returncode == 1
    assert "has no ov9282.c" in done.stderr
