from collections.abc import Iterable, Mapping

from app.profiles.schema import (
    BASELINE_PROFILE,
    ResolvedProfile,
)


class ProfileRegistry:
    """Immutable lookup of the profiles loaded for this process."""

    def __init__(self, profiles: Iterable[ResolvedProfile]) -> None:
        self._profiles: dict[str, ResolvedProfile] = {
            profile.name: profile for profile in profiles
        }
        if BASELINE_PROFILE not in self._profiles:
            raise ValueError(f"missing baseline profile: {BASELINE_PROFILE}")

    @property
    def profiles(self) -> Mapping[str, ResolvedProfile]:
        return self._profiles

    @property
    def baseline(self) -> ResolvedProfile:
        return self._profiles[BASELINE_PROFILE]

    def get(self, name: str) -> ResolvedProfile | None:
        return self._profiles.get(name)

    def candidates(self) -> tuple[ResolvedProfile, ...]:
        """Profiles that can win detection; the baseline is the fallback."""
        return tuple(
            profile
            for profile in self._profiles.values()
            if not profile.is_baseline
        )
