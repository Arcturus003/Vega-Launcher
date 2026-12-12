"""Pure Minecraft version helpers (no Qt, no I/O): version parsing, loader support and the Java policy."""
from __future__ import annotations

import re
from typing import Optional

# Forge's own major version -> Minecraft version, for ids like "forge-47.4.0" that carry no "1.x".
_FORGE_MAJOR_TO_MC = {
    31: "1.15.2", 36: "1.16.5", 40: "1.18.2", 43: "1.19.2", 44: "1.19.3", 45: "1.19.4",
    47: "1.20.1", 48: "1.20.2", 49: "1.20.4", 50: "1.20.6",
    51: "1.21", 52: "1.21.1", 53: "1.21.3", 54: "1.21.4",
}
_MC_RE = r'(?<![\d\.])(1\.(?:[7-9]|\d{2})(?:\.\d+)?)(?![\d\.])'
# Year-based versions Mojang uses since 2026: 26.1, 26.1.2, 26.3-snapshot-1.
# shortcut: years 26-29 only, since Forge's own majors (31-60+) look the same; widen before 2030.
_YEAR = r'2[6-9]'
_YEAR_MC_RE = r'(?<![\d\.])(' + _YEAR + r'\.\d+(?:\.\d+)?)(?![\d\.])'


def extract_base_version(ver_str: Optional[str], default: Optional[str] = "1.20.1") -> Optional[str]:
    """Minecraft version inside a profile/engine id: "fabric-loader-0.16-1.21.1" -> "1.21.1",
    "neoforge-20.4.237" -> "1.20.4", "forge-47.4.0" -> "1.20.1", "neoforge-26.1.2.7" -> "26.1.2"."""
    if not ver_str:
        return default
    s = str(ver_str)
    # NeoForge for year-based versions: <year>.<drop>.<hotfix>.<build>
    neo_year = re.search(r'neoforge[-_\s]*(' + _YEAR + r'\.\d+)\.(\d+)(?:\.\d+)?', s, re.IGNORECASE)
    if neo_year:
        base, hotfix = neo_year.group(1), neo_year.group(2)
        return base if hotfix == "0" else f"{base}.{hotfix}"
    neo_match = re.search(r'neoforge[-_\s]*(?!' + _YEAR + r'\.)(\d{2})\.(\d+)(?:\.\d+)?', s, re.IGNORECASE)
    if neo_match:
        minor, patch = neo_match.group(1), neo_match.group(2)
        return f"1.{minor}" if patch == "0" else f"1.{minor}.{patch}"
    match = re.search(_MC_RE, s) or re.search(_YEAR_MC_RE, s)
    if match:
        return match.group(1)
    forge_match = re.search(r'forge[-_\s]*(\d+)\.\d+\.\d+', s, re.IGNORECASE)
    if forge_match and int(forge_match.group(1)) in _FORGE_MAJOR_TO_MC:
        return _FORGE_MAJOR_TO_MC[int(forge_match.group(1))]
    fallback = re.search(r'(?<![\d\.])(1\.\d+(?:\.\d+)?)(?![\d\.])', s)
    if fallback:
        return fallback.group(1)
    return default


def parse_mc_semver(ver_str: Optional[str]) -> tuple[int, int, int]:
    if not ver_str:
        return (0, 0, 0)
    nums = [int(n) for n in re.findall(r"\d+", str(ver_str))]
    while len(nums) < 3:
        nums.append(0)
    return (nums[0], nums[1], nums[2])


def _at_least(ver: tuple[int, int, int], minor: int, patch: int = 0) -> bool:
    major, mi, pa = ver
    return major > 1 or (major == 1 and (mi, pa) >= (minor, patch))


def is_loader_supported_for_version(loader: str, mc_version: str) -> bool:
    ver = parse_mc_semver(extract_base_version(mc_version) or mc_version)
    norm = (loader or "").lower().strip()
    if norm == "neoforge":
        return _at_least(ver, 20, 2)  # NeoForge branched off at 1.20.2
    if norm in ("fabric", "quilt"):
        return _at_least(ver, 14)
    return True


def get_supported_loaders(mc_version: str) -> list[str]:
    return [name for name in ("Fabric", "Forge", "NeoForge") if is_loader_supported_for_version(name, mc_version)]


def required_java_major(mc_version: Optional[str]) -> int:
    """Java generation the launcher provisions for a version or engine id:
    8 (<=1.16), 17 (1.17-1.20.4), 21 (1.20.5-1.21.x), 25 (26.1+). Unknown ids (old snapshots) get 21."""
    base = extract_base_version(mc_version, default=None)
    if not base:
        return 21
    major, minor, patch = parse_mc_semver(base)
    if major != 1:
        return 25
    if minor <= 16:
        return 8
    if minor <= 19 or (minor == 20 and patch < 5):
        return 17
    return 21


def is_java_major_compatible(major: Optional[int], target_major: int) -> bool:
    """Strict generations: Forge/NeoForge mods crash on a newer Java 8/17, and Java 16 can't run 1.18+."""
    if major is None:
        return False
    if target_major == 8:
        return major == 8
    if target_major == 16:
        return major in (16, 17)  # 1.17 ships Java 16 but runs on 17
    if target_major == 17:
        return major == 17
    return major >= target_major
