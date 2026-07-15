#!/usr/bin/env python3
"""Check runtime and font requirements without changing the system."""

import argparse
import importlib
import json
import os
import re
import sys
from pathlib import Path


MINIMUM_PYTHON = (3, 9)
MINIMUM_PILLOW = (11, 0)
MINIMUM_NUMPY = (1, 24)


def parse_args():
    parser = argparse.ArgumentParser(
        description="Check Python, Pillow, NumPy, and Song-style font availability."
    )
    parser.add_argument(
        "--font",
        type=Path,
        help="Explicit licensed font path. This path is authoritative when supplied.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit a machine-readable JSON report.",
    )
    return parser.parse_args()


def unique_paths(paths):
    seen = set()
    result = []
    for path in paths:
        normalized = str(Path(path).expanduser())
        if normalized not in seen:
            seen.add(normalized)
            result.append(Path(normalized))
    return result


def simsun_candidates():
    home = Path.home()
    windir = Path(os.environ.get("WINDIR", "C:/Windows"))
    return unique_paths(
        [
            home / "Library/Fonts/SIMSUN.TTC",
            Path("/Library/Fonts/SIMSUN.TTC"),
            windir / "Fonts" / "simsun.ttc",
            home / ".local/share/fonts/SIMSUN.TTC",
            home / ".fonts/SIMSUN.TTC",
        ]
    )


def fallback_candidates():
    home = Path.home()
    windir = Path(os.environ.get("WINDIR", "C:/Windows"))
    return unique_paths(
        [
            Path("/System/Library/Fonts/Supplemental/Songti.ttc"),
            Path("/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc"),
            Path("/usr/share/fonts/opentype/noto/NotoSerifCJKsc-Regular.otf"),
            windir / "Fonts" / "simsunb.ttf",
            home / ".local/share/fonts/NotoSerifCJK-Regular.ttc",
        ]
    )


def load_pillow():
    try:
        pillow = importlib.import_module("PIL")
        image_font = importlib.import_module("PIL.ImageFont")
    except (ImportError, ModuleNotFoundError):
        return None, None
    return pillow, image_font


def load_numpy():
    try:
        return importlib.import_module("numpy")
    except (ImportError, ModuleNotFoundError):
        return None


def version_tuple(value):
    numbers = [int(part) for part in re.findall(r"\d+", value or "")[:3]]
    return tuple(numbers + [0] * (3 - len(numbers)))


def validate_font(path, image_font):
    if not path.is_file():
        return None, f"Font path does not exist: {path}"
    try:
        font = image_font.truetype(str(path), 24)
    except (OSError, ValueError) as error:
        return None, f"Font cannot be loaded by Pillow: {path} ({error})"
    family, style = font.getname()
    label = family if not style else f"{family} {style}"
    return label, None


def build_report(explicit_font=None):
    python_version = ".".join(str(value) for value in sys.version_info[:3])
    python_ok = sys.version_info >= MINIMUM_PYTHON
    messages = []
    if not python_ok:
        messages.append("Python 3.9 or newer is required; install or select a newer Python.")

    pillow, image_font = load_pillow()
    pillow_installed = pillow is not None
    pillow_version = (
        getattr(pillow, "__version__", None) if pillow_installed else None
    )
    pillow_ok = pillow_installed and version_tuple(pillow_version) >= MINIMUM_PILLOW
    if not pillow_installed:
        messages.append(
            "Pillow is missing. Ask for approval before running: "
            "python3 -m pip install -r requirements.txt"
        )
    elif not pillow_ok:
        messages.append(
            f"Pillow 11.0 or newer is required; found {pillow_version}. "
            "Ask for approval before upgrading with requirements.txt."
        )

    numpy = load_numpy()
    numpy_installed = numpy is not None
    numpy_version = getattr(numpy, "__version__", None) if numpy_installed else None
    numpy_ok = numpy_installed and version_tuple(numpy_version) >= MINIMUM_NUMPY
    if not numpy_installed:
        messages.append(
            "NumPy is missing. Ask for approval before running: "
            "python3 -m pip install -r requirements.txt"
        )
    elif not numpy_ok:
        messages.append(
            f"NumPy 1.24 or newer is required; found {numpy_version}. "
            "Ask for approval before upgrading with requirements.txt."
        )

    font_path = None
    font_family = None
    font_source = None
    requested = explicit_font
    if requested is None and os.environ.get("TABLE_IMAGE_FONT"):
        requested = Path(os.environ["TABLE_IMAGE_FONT"])
        font_source = "environment"
    elif requested is not None:
        requested = Path(requested)
        font_source = "explicit"

    existing_simsun = [path for path in simsun_candidates() if path.is_file()]
    if requested is not None:
        requested = requested.expanduser()
        if not requested.is_file():
            messages.append(f"Font path does not exist: {requested}")
            font_source = None
        elif image_font is None:
            messages.append(
                f"Font exists but cannot be validated until Pillow is available: {requested}"
            )
            font_source = None
        else:
            family, error = validate_font(requested, image_font)
            if error:
                messages.append(error)
                font_source = None
            else:
                font_path = str(requested.resolve())
                font_family = family
    elif image_font is None and existing_simsun:
        messages.append(
            "A SimSun candidate exists but cannot be validated until Pillow is "
            f"available: {existing_simsun[0]}"
        )
    elif image_font is not None:
        for candidate in existing_simsun:
            family, error = validate_font(candidate, image_font)
            if error is None:
                font_path = str(candidate.resolve())
                font_family = family
                font_source = "discovered"
                break

    available_fallbacks = [
        str(path.resolve()) for path in fallback_candidates() if path.is_file()
    ]
    if font_path is None and requested is None and not existing_simsun:
        messages.append(
            "SimSun was not found. Ask the user for a legally obtained font path; "
            "do not download or redistribute SIMSUN.TTC."
        )
        if available_fallbacks:
            messages.append(
                "Song-style fallback fonts are available but require user confirmation "
                "because their metrics can differ from SimSun."
            )

    font_ok = font_path is not None
    report = {
        "ready": python_ok and pillow_ok and numpy_ok and font_ok,
        "python": {
            "ok": python_ok,
            "version": python_version,
            "minimum": "3.9",
        },
        "pillow": {
            "ok": pillow_ok,
            "version": pillow_version,
            "minimum": "11.0",
            "install_command": "python3 -m pip install -r requirements.txt",
        },
        "numpy": {
            "ok": numpy_ok,
            "version": numpy_version,
            "minimum": "1.24",
            "install_command": "python3 -m pip install -r requirements.txt",
        },
        "font": {
            "ok": font_ok,
            "path": font_path,
            "family": font_family,
            "source": font_source,
            "fallbacks": available_fallbacks,
        },
        "messages": messages,
    }
    return report


def print_human(report):
    state = "READY" if report["ready"] else "NOT READY"
    print(f"Environment: {state}")
    print(
        f"Python: {report['python']['version']} "
        f"({'ok' if report['python']['ok'] else 'unsupported'})"
    )
    pillow = report["pillow"]
    if pillow["ok"]:
        pillow_status = pillow["version"]
    elif pillow["version"]:
        pillow_status = f"{pillow['version']} (unsupported)"
    else:
        pillow_status = "missing"
    print(f"Pillow: {pillow_status}")
    numpy = report["numpy"]
    if numpy["ok"]:
        numpy_status = numpy["version"]
    elif numpy["version"]:
        numpy_status = f"{numpy['version']} (unsupported)"
    else:
        numpy_status = "missing"
    print(f"NumPy: {numpy_status}")
    font = report["font"]
    print(f"Font: {font['path'] if font['ok'] else 'missing'}")
    for message in report["messages"]:
        print(f"- {message}")


def main():
    args = parse_args()
    report = build_report(args.font)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print_human(report)
    return 0 if report["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
