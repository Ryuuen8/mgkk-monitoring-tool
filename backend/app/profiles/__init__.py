"""Device profile loading and the process-wide registry."""

from pathlib import Path

from app.profiles.loader import (
    DEFAULT_PROFILES_DIR,
    ProfileError,
    configured_profiles_dir,
    load_profile_files,
)
from app.profiles.registry import ProfileRegistry
from app.profiles.schema import (
    BASELINE_PROFILE,
    DEFAULT_THRESHOLDS,
    DeviceProfile,
    ProfileMatch,
    ProfileMetric,
    ProfileSSH,
    ProfileThresholds,
    ResolvedProfile,
)

_registry: ProfileRegistry | None = None


def load_profiles(directory: Path | None = None) -> ProfileRegistry:
    global _registry
    _registry = load_profile_files(directory)
    return _registry


def get_registry() -> ProfileRegistry:
    if _registry is None:
        return load_profiles()
    return _registry


def reset_profile_registry() -> None:
    global _registry
    _registry = None


def profile_signature(
    directory: Path | None = None,
) -> tuple[tuple[str, int, int], ...]:
    """Cheap change detector so long-running workers can reload files."""
    root = directory if directory is not None else configured_profiles_dir()
    try:
        return tuple(
            sorted(
                (path.name, path.stat().st_mtime_ns, path.stat().st_size)
                for path in root.iterdir()
                if path.is_file() and path.suffix.lower() in {".yaml", ".yml", ".json"}
            )
        )
    except OSError:
        return ()


__all__ = [
    "BASELINE_PROFILE",
    "DEFAULT_PROFILES_DIR",
    "DEFAULT_THRESHOLDS",
    "DeviceProfile",
    "ProfileError",
    "ProfileMatch",
    "ProfileMetric",
    "ProfileRegistry",
    "ProfileSSH",
    "ProfileThresholds",
    "ResolvedProfile",
    "configured_profiles_dir",
    "get_registry",
    "load_profile_files",
    "load_profiles",
    "profile_signature",
    "reset_profile_registry",
]
