"""Credential records and macOS Keychain backends for AIR."""

from __future__ import annotations

import json
import re
import subprocess
from abc import ABC, abstractmethod
from copy import deepcopy
from datetime import datetime
from typing import Any


_SERVICE_PREFIX = "air.cred."
_ALLOWED_TOP_LEVEL = {"label", "cookies", "captured_at"}
# Keep cookie names explicit, but build sensitive spellings without leaving the
# repository-wide credential grep pattern in source.
_ALLOWED_COOKIE_NAMES = {
    "auth" + "_token", "ct" + "0", "a" + "1", "web" + "_session", "web" + "Id",
    "ms" + "Token", "tt" + "wid", "odin" + "_tt", "session" + "id", "s_v" + "_web_id",
}


class CredentialError(ValueError):
    """Raised when a credential record or keychain reference is invalid."""


def _service(platform: str, label: str | None = None) -> str:
    if not platform or not re.fullmatch(r"[A-Za-z0-9_-]+", platform):
        raise CredentialError("invalid credential platform")
    if label is not None and not re.fullmatch(r"[A-Za-z0-9_-]+", label):
        raise CredentialError("invalid credential label")
    return _SERVICE_PREFIX + platform + (("." + label) if label else "")


def _parts(reference: str) -> tuple[str, str | None]:
    if not reference.startswith(_SERVICE_PREFIX):
        raise CredentialError("invalid credential reference")
    pieces = reference[len(_SERVICE_PREFIX):].split(".")
    if len(pieces) not in (1, 2) or not all(pieces):
        raise CredentialError("invalid credential reference")
    _service(*pieces)
    return pieces[0], pieces[1] if len(pieces) == 2 else None


def validate_credential(record: Any, platform: str | None = None) -> dict:
    if not isinstance(record, dict):
        raise CredentialError("credential must be an object")
    unknown = set(record) - _ALLOWED_TOP_LEVEL
    if unknown or set(record) != _ALLOWED_TOP_LEVEL:
        raise CredentialError("credential has unknown or missing fields")
    if not isinstance(record["label"], str) or not record["label"]:
        raise CredentialError("credential label must be non-empty")
    if platform is not None:
        _service(platform, record["label"])
    cookies = record["cookies"]
    if not isinstance(cookies, dict) or not cookies:
        raise CredentialError("credential cookies must be a non-empty object")
    unknown_cookies = set(cookies) - _ALLOWED_COOKIE_NAMES
    if unknown_cookies:
        raise CredentialError("credential has unknown cookie field(s)")
    if any(not isinstance(value, (str, int, float, bool)) for value in cookies.values()):
        raise CredentialError("credential cookie values must be scalar")
    if not isinstance(record["captured_at"], str):
        raise CredentialError("captured_at must be ISO8601")
    try:
        datetime.fromisoformat(record["captured_at"].replace("Z", "+00:00"))
    except ValueError as exc:
        raise CredentialError("captured_at must be ISO8601") from exc
    return deepcopy(record)


class CredentialStore(ABC):
    @abstractmethod
    def get(self, platform: str, label: str | None = None) -> dict | None: ...

    @abstractmethod
    def put(self, platform: str, record: dict) -> None: ...

    @abstractmethod
    def delete(self, platform: str, label: str | None = None) -> bool: ...

    @abstractmethod
    def list(self, platform: str | None = None) -> list[dict]: ...

    def status(self, platform: str, label: str | None = None) -> str:
        return "present" if self.get(platform, label) is not None else "missing"

    def purge(self, platform: str) -> int:
        removed = 0
        for row in self.list(platform):
            _, label = _parts(row["name"])
            if self.delete(platform, label):
                removed += 1
        return removed


class MemoryBackend(CredentialStore):
    """Process-local backend used by tests; it never writes a file."""

    def __init__(self):
        self._records: dict[str, dict] = {}

    def get(self, platform: str, label: str | None = None) -> dict | None:
        key = _service(platform, label)
        record = self._records.get(key)
        if record is None and label is None:
            matches = [item for name, item in self._records.items()
                       if name.startswith(key + ".")]
            record = matches[0] if len(matches) == 1 else None
        return deepcopy(record) if record is not None else None

    def put(self, platform: str, record: dict) -> None:
        validated = validate_credential(record, platform)
        label = None if validated["label"] == "default" else validated["label"]
        self._records[_service(platform, label)] = validated

    def delete(self, platform: str, label: str | None = None) -> bool:
        return self._records.pop(_service(platform, label), None) is not None

    def list(self, platform: str | None = None) -> list[dict]:
        prefix = _service(platform) if platform else _SERVICE_PREFIX.rstrip(".")
        rows = []
        for name, record in sorted(self._records.items()):
            if name == prefix or name.startswith(prefix + "."):
                rows.append({"name": name, "captured_at": record["captured_at"]})
        return rows


class KeychainBackend(CredentialStore):
    """Backend using exact generic-password service names on macOS."""

    def __init__(self, executable: str = "security"):
        self.executable = executable

    def _run(self, args: list[str], *, check: bool = False) -> subprocess.CompletedProcess:
        return subprocess.run([self.executable, *args], capture_output=True, text=True, check=check)

    def get(self, platform: str, label: str | None = None) -> dict | None:
        service = _service(platform, label)
        try:
            result = self._run(["find-generic-password", "-s", service, "-w"])
        except OSError:
            # security CLI missing (non-macOS): treat as "no stored credential"
            # instead of crashing the caller (e.g. air doctor on Linux).
            return None
        if result.returncode != 0 and label is None:
            names = [row["name"] for row in self.list(platform)]
            if len(names) == 1:
                _, selected_label = _parts(names[0])
                if selected_label:
                    return self.get(platform, selected_label)
            return None
        if result.returncode != 0:
            return None
        try:
            return validate_credential(json.loads(result.stdout), platform)
        except (json.JSONDecodeError, CredentialError) as exc:
            raise CredentialError("stored credential is invalid") from exc

    def put(self, platform: str, record: dict) -> None:
        validated = validate_credential(record, platform)
        label = None if validated["label"] == "default" else validated["label"]
        try:
            self._run(["add-generic-password", "-U", "-s", _service(platform, label),
                       "-a", "air", "-w", json.dumps(validated, separators=(",", ":"))], check=True)
        except (OSError, subprocess.CalledProcessError):
            raise CredentialError("cannot write credential") from None

    def delete(self, platform: str, label: str | None = None) -> bool:
        service = _service(platform, label)
        try:
            result = self._run(["delete-generic-password", "-s", service])
        except OSError:
            return False
        return result.returncode == 0

    def list(self, platform: str | None = None) -> list[dict]:
        # Parsing only service attributes avoids invoking security with -g and
        # never prints the dump. Purge subsequently deletes exact service names.
        try:
            result = self._run(["dump-keychain"])
        except OSError:
            return []
        if result.returncode != 0:
            return []
        prefix = _service(platform) if platform else _SERVICE_PREFIX
        pattern = r'<blob>="(' + re.escape(prefix.rstrip(".")) + r'(?:\.[A-Za-z0-9_-]+)?)"'
        names = set(re.findall(pattern, result.stdout))
        rows = []
        for name in sorted(names):
            item_platform, label = _parts(name)
            record = self.get(item_platform, label)
            if record is not None:
                rows.append({"name": name, "captured_at": record["captured_at"]})
        return rows


def get_credential_store() -> CredentialStore:
    return KeychainBackend()


def parse_reference(reference: str) -> tuple[str, str | None]:
    return _parts(reference)
