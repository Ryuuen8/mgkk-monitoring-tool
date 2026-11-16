"""Admin-only profile file editor with whole-set validation."""

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_session
from app.profiles import ProfileError, load_profiles
from app.profiles.loader import configured_profiles_dir
from app.profiles.management import (
    ProfileFileError,
    delete_profile_file,
    list_profile_files,
    read_profile_file,
    save_profile_file,
)
from app.schemas.profiles import (
    ProfileFileRead,
    ProfileFileSummary,
    ProfileFileUpdate,
)
from app.security import Principal, require_admin
from app.services.audit import record_audit

router = APIRouter(prefix="/api/v1/profiles/files", tags=["profiles"])


def _bad_request(exc: ProfileFileError) -> HTTPException:
    status_code = (
        status.HTTP_404_NOT_FOUND
        if "not found" in str(exc)
        else status.HTTP_400_BAD_REQUEST
    )
    return HTTPException(status_code, str(exc))


def _summary(name: str) -> ProfileFileSummary:
    for entry in list_profile_files():
        if entry["name"] == name:
            return ProfileFileSummary(**entry)
    raise HTTPException(status.HTTP_404_NOT_FOUND, f"{name}: profile file not found")


def _reload_or_restore(name: str, previous: str | None) -> None:
    try:
        load_profiles()
    except ProfileError as exc:
        path = configured_profiles_dir() / name
        if previous is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(previous, encoding="utf-8")
        load_profiles()
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)
        ) from exc


@router.get("", response_model=list[ProfileFileSummary])
async def get_profile_files(
    _: Annotated[Principal, Depends(require_admin)],
) -> list[ProfileFileSummary]:
    try:
        return [ProfileFileSummary(**entry) for entry in list_profile_files()]
    except ProfileFileError as exc:
        raise _bad_request(exc) from exc


@router.get("/{filename}", response_model=ProfileFileRead)
async def get_profile_file(
    filename: str,
    _: Annotated[Principal, Depends(require_admin)],
) -> ProfileFileRead:
    try:
        content = read_profile_file(filename)
        summary = _summary(filename)
    except ProfileFileError as exc:
        raise _bad_request(exc) from exc
    return ProfileFileRead(**summary.model_dump(), content=content)


@router.put("/{filename}", response_model=ProfileFileSummary)
async def put_profile_file(
    filename: str,
    payload: ProfileFileUpdate,
    session: Annotated[AsyncSession, Depends(get_session)],
    principal: Annotated[Principal, Depends(require_admin)],
) -> ProfileFileSummary:
    try:
        previous = read_profile_file(filename)
    except ProfileFileError:
        previous = None
    try:
        save_profile_file(filename, payload.content)
    except ProfileFileError as exc:
        raise _bad_request(exc) from exc
    except ProfileError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)
        ) from exc

    _reload_or_restore(filename, previous)
    action = "profile_file.update" if previous is not None else "profile_file.create"
    record_audit(
        session,
        principal,
        action=action,
        target_type="profile_file",
        target_id=filename,
        summary=f"Saved profile file {filename}",
        details={"size_bytes": len(payload.content.encode("utf-8"))},
    )
    await session.commit()
    return _summary(filename)


@router.delete("/{filename}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_profile_file(
    filename: str,
    session: Annotated[AsyncSession, Depends(get_session)],
    principal: Annotated[Principal, Depends(require_admin)],
) -> None:
    try:
        previous = read_profile_file(filename)
        delete_profile_file(filename)
    except ProfileFileError as exc:
        raise _bad_request(exc) from exc
    except ProfileError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)
        ) from exc

    try:
        load_profiles()
    except ProfileError as exc:
        Path(configured_profiles_dir() / filename).write_text(
            previous, encoding="utf-8"
        )
        load_profiles()
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)
        ) from exc

    record_audit(
        session,
        principal,
        action="profile_file.delete",
        target_type="profile_file",
        target_id=filename,
        summary=f"Deleted profile file {filename}",
        details={"size_bytes": len(previous.encode("utf-8"))},
    )
    await session.commit()
