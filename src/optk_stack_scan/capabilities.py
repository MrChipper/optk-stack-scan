"""Validated platform/language registry and bounded local project detection."""

from __future__ import annotations

import fnmatch
import json
import os
import re
import shutil
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

class ValidationError(ValueError):
    """Raised when a registry entry is malformed."""

ID_PATTERN = re.compile(r"^[a-z0-9]+(?:[.-][a-z0-9]+)*$")
DEFAULT_MAX_FILES = 50_000
MAX_FILES_LIMIT = 200_000

# Large generated/vendor trees add noise, cost time, and can contain private
# dependency internals. Detection remains deterministic and project-focused.
IGNORED_DIRECTORIES = frozenset(
    {
        ".git",
        ".hg",
        ".idea",
        ".mypy_cache",
        ".next",
        ".pytest_cache",
        ".svn",
        ".tox",
        ".venv",
        ".vscode",
        "__pycache__",
        "bin",
        "bower_components",
        "build",
        "coverage",
        "deps",
        "dist",
        "node_modules",
        "obj",
        "packages",
        "target",
        "vendor",
        "venv",
    }
)

# These are assets or generated artifacts, not useful evidence of an unmapped
# programming ecosystem. Unknown source-like extensions are still surfaced.
IGNORED_UNKNOWN_EXTENSIONS = frozenset(
    {
        ".7z",
        ".a",
        ".avi",
        ".bin",
        ".bmp",
        ".class",
        ".db",
        ".dll",
        ".dylib",
        ".eot",
        ".exe",
        ".flac",
        ".gif",
        ".gz",
        ".ico",
        ".jar",
        ".jpeg",
        ".jpg",
        ".lock",
        ".log",
        ".map",
        ".mkv",
        ".mov",
        ".mp3",
        ".mp4",
        ".o",
        ".otf",
        ".pdf",
        ".png",
        ".pyc",
        ".so",
        ".sqlite",
        ".svg",
        ".tar",
        ".txt",
        ".ttf",
        ".wav",
        ".webm",
        ".webp",
        ".woff",
        ".woff2",
        ".zip",
    }
)


def _text(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{field_name} must be a non-empty string")
    return value.strip()


def _id(value: Any, field_name: str) -> str:
    result = _text(value, field_name).lower()
    if not ID_PATTERN.fullmatch(result):
        raise ValidationError(f"{field_name} must be a lowercase dotted or dashed identifier")
    return result


def _strings(value: Any, field_name: str, *, allow_empty: bool = True) -> tuple[str, ...]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise ValidationError(f"{field_name} must be a list of strings")
    result = tuple(_text(item, field_name) for item in value)
    if not result and not allow_empty:
        raise ValidationError(f"{field_name} cannot be empty")
    if len(result) != len(set(result)):
        raise ValidationError(f"{field_name} cannot contain duplicates")
    return result


def _profile_key(value: str) -> str:
    normalized = value.strip().lower()
    normalized = normalized.replace("c++", "cpp").replace("c#", "csharp").replace("f#", "fsharp")
    normalized = normalized.replace(".net", "-dotnet")
    return re.sub(r"[^a-z0-9]+", "-", normalized).strip("-")


@dataclass(frozen=True)
class PlatformProfile:
    id: str
    name: str
    category: str
    summary: str
    aliases: tuple[str, ...]
    tools: tuple[str, ...]
    credential_env: tuple[str, ...]
    markers: tuple[str, ...]

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "PlatformProfile":
        if not isinstance(raw, Mapping):
            raise ValidationError("platform profile must be an object")
        credential_env = _strings(raw.get("credential_env", []), "platform.credential_env")
        for name in credential_env:
            if not re.fullmatch(r"[A-Z][A-Z0-9_]{1,127}", name):
                raise ValidationError(f"invalid credential environment-variable name: {name}")
        return cls(
            id=_id(raw.get("id"), "platform.id"),
            name=_text(raw.get("name"), "platform.name"),
            category=_id(raw.get("category"), "platform.category"),
            summary=_text(raw.get("summary"), "platform.summary"),
            aliases=_strings(raw.get("aliases", []), "platform.aliases"),
            tools=_strings(raw.get("tools", []), "platform.tools"),
            credential_env=credential_env,
            markers=_strings(raw.get("markers", []), "platform.markers"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "summary": self.summary,
            "aliases": list(self.aliases),
            "tools": list(self.tools),
            "credential_env": list(self.credential_env),
            "markers": list(self.markers),
        }


@dataclass(frozen=True)
class LanguageProfile:
    id: str
    name: str
    family: str
    aliases: tuple[str, ...]
    extensions: tuple[str, ...]
    filenames: tuple[str, ...]
    manifests: tuple[str, ...]
    tools: tuple[str, ...]
    package_managers: tuple[str, ...]

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "LanguageProfile":
        if not isinstance(raw, Mapping):
            raise ValidationError("language profile must be an object")
        extensions = tuple(item.lower() for item in _strings(raw.get("extensions", []), "language.extensions"))
        if any(not item.startswith(".") or "/" in item or "\\" in item for item in extensions):
            raise ValidationError("language extensions must start with a dot and contain no path separator")
        return cls(
            id=_id(raw.get("id"), "language.id"),
            name=_text(raw.get("name"), "language.name"),
            family=_id(raw.get("family"), "language.family"),
            aliases=_strings(raw.get("aliases", []), "language.aliases"),
            extensions=extensions,
            filenames=_strings(raw.get("filenames", []), "language.filenames"),
            manifests=_strings(raw.get("manifests", []), "language.manifests"),
            tools=_strings(raw.get("tools", []), "language.tools"),
            package_managers=_strings(raw.get("package_managers", []), "language.package_managers"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "family": self.family,
            "aliases": list(self.aliases),
            "extensions": list(self.extensions),
            "filenames": list(self.filenames),
            "manifests": list(self.manifests),
            "tools": list(self.tools),
            "package_managers": list(self.package_managers),
        }


class CapabilityRegistry:
    """Immutable validated registry for platform and language capabilities."""

    def __init__(self, platforms: Iterable[PlatformProfile], languages: Iterable[LanguageProfile]) -> None:
        self.platforms = tuple(platforms)
        self.languages = tuple(languages)
        self._platforms = self._unique(self.platforms, "platform")
        self._languages = self._unique(self.languages, "language")
        self._platform_aliases = self._aliases(self.platforms, "platform")
        self._language_aliases = self._aliases(self.languages, "language")

    @staticmethod
    def _unique(items: Iterable[Any], kind: str) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for item in items:
            if item.id in result:
                raise ValidationError(f"duplicate {kind} id: {item.id}")
            result[item.id] = item
        if not result:
            raise ValidationError(f"{kind} registry cannot be empty")
        return result

    @staticmethod
    def _aliases(items: Iterable[Any], kind: str) -> dict[str, str]:
        result: dict[str, str] = {}
        for item in items:
            candidates = (item.id, item.name, *item.aliases)
            for candidate in candidates:
                key = _profile_key(candidate)
                previous = result.get(key)
                if previous and previous != item.id:
                    raise ValidationError(f"duplicate {kind} alias {candidate!r}: {previous}, {item.id}")
                result[key] = item.id
        return result

    @classmethod
    def load(cls) -> "CapabilityRegistry":
        data_root = resources.files("optk_stack_scan").joinpath("data")
        platform_raw = json.loads(data_root.joinpath("platforms.json").read_text(encoding="utf-8"))
        language_raw = json.loads(data_root.joinpath("languages.json").read_text(encoding="utf-8"))
        if not isinstance(platform_raw, dict) or platform_raw.get("schema") != 1:
            raise ValidationError("platform registry schema must be 1")
        if not isinstance(language_raw, dict) or language_raw.get("schema") != 1:
            raise ValidationError("language registry schema must be 1")
        if not isinstance(platform_raw.get("platforms"), list):
            raise ValidationError("platform registry must contain a platforms list")
        if not isinstance(language_raw.get("languages"), list):
            raise ValidationError("language registry must contain a languages list")
        return cls(
            (PlatformProfile.from_dict(item) for item in platform_raw["platforms"]),
            (LanguageProfile.from_dict(item) for item in language_raw["languages"]),
        )

    def normalize_platform(self, value: str) -> str:
        key = _profile_key(value)
        return self._platform_aliases.get(key, key)

    def get_platform(self, value: str) -> PlatformProfile:
        normalized = self.normalize_platform(value)
        try:
            return self._platforms[normalized]
        except KeyError as exc:
            valid = ", ".join(sorted(self._platforms))
            raise ValueError(f"unknown platform {value!r}; choose from: all, {valid}") from exc

    def get_language(self, value: str) -> LanguageProfile:
        key = _profile_key(value)
        language_id = self._language_aliases.get(key, key)
        try:
            return self._languages[language_id]
        except KeyError as exc:
            raise ValueError(f"unknown language {value!r}") from exc

    def validate(self) -> dict[str, Any]:
        return {
            "ok": bool(self.platforms and self.languages),
            "platforms": len(self.platforms),
            "platform_categories": sorted({item.category for item in self.platforms}),
            "languages": len(self.languages),
            "language_families": sorted({item.family for item in self.languages}),
        }


@lru_cache(maxsize=1)
def load_registry() -> CapabilityRegistry:
    return CapabilityRegistry.load()


def normalize_platform(value: str) -> str:
    if _profile_key(value) == "all":
        return "all"
    return load_registry().normalize_platform(value)


def _matches_marker(relative_path: str, name: str, marker: str) -> bool:
    normalized_marker = marker.replace("\\", "/")
    target = relative_path if "/" in normalized_marker else name
    return fnmatch.fnmatchcase(target.lower(), normalized_marker.lower())


def _tool_status(tools: Iterable[str]) -> list[dict[str, Any]]:
    return [{"name": tool, "available": shutil.which(tool) is not None} for tool in tools]


def scan_project(
    root: Path,
    *,
    registry: CapabilityRegistry | None = None,
    max_files: int = DEFAULT_MAX_FILES,
) -> dict[str, Any]:
    """Detect project ecosystems from names only; file contents are never read."""

    registry = registry or load_registry()
    root = root.expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"scan root is not a directory: {root}")
    if not isinstance(max_files, int) or not 1 <= max_files <= MAX_FILES_LIMIT:
        raise ValueError(f"max_files must be between 1 and {MAX_FILES_LIMIT}")

    language_file_hits: Counter[str] = Counter()
    language_ambiguous_hits: Counter[str] = Counter()
    language_manifest_hits: dict[str, set[str]] = {item.id: set() for item in registry.languages}
    platform_hits: dict[str, set[str]] = {item.id: set() for item in registry.platforms}
    unknown_extensions: Counter[str] = Counter()
    ambiguous_extension_hits: Counter[str] = Counter()
    scanned_files = 0
    skipped_directories = 0
    skipped_symlinks = 0
    scan_errors: list[dict[str, str]] = []
    truncated = False

    extensions: list[tuple[str, str]] = []
    filenames: dict[str, set[str]] = {}
    manifests: dict[str, set[str]] = {}
    extension_languages: dict[str, set[str]] = {}
    known_extensions: set[str] = set()
    for language in registry.languages:
        for extension in language.extensions:
            extensions.append((extension, language.id))
            known_extensions.add(extension)
            extension_languages.setdefault(extension, set()).add(language.id)
        for filename in language.filenames:
            filenames.setdefault(filename.lower(), set()).add(language.id)
        for manifest in language.manifests:
            manifests.setdefault(manifest.lower(), set()).add(language.id)
    extensions.sort(key=lambda item: (-len(item[0]), item[0], item[1]))

    def on_walk_error(error: OSError) -> None:
        if len(scan_errors) < 25:
            scan_errors.append({"error": type(error).__name__})

    stop = False
    for current, directory_names, file_names in os.walk(
        root,
        followlinks=False,
        onerror=on_walk_error,
    ):
        kept: list[str] = []
        for directory_name in sorted(directory_names):
            candidate = Path(current) / directory_name
            if candidate.is_symlink():
                skipped_symlinks += 1
            elif directory_name.lower() in IGNORED_DIRECTORIES:
                skipped_directories += 1
            else:
                kept.append(directory_name)
                relative = candidate.relative_to(root).as_posix()
                for platform_profile in registry.platforms:
                    for marker in platform_profile.markers:
                        if _matches_marker(relative, directory_name, marker):
                            platform_hits[platform_profile.id].add(marker)
        directory_names[:] = kept

        for filename in sorted(file_names):
            if scanned_files >= max_files:
                truncated = True
                stop = True
                break
            path = Path(current) / filename
            if path.is_symlink():
                skipped_symlinks += 1
                continue
            scanned_files += 1
            relative = path.relative_to(root).as_posix()
            lowered = filename.lower()
            matched_languages: set[str] = set()
            matched_extensions: set[str] = set()

            for language_id in filenames.get(lowered, set()):
                matched_languages.add(language_id)
            for language_id in manifests.get(lowered, set()):
                matched_languages.add(language_id)
                language_manifest_hits[language_id].add(filename)
            for extension, language_id in extensions:
                if lowered.endswith(extension):
                    matched_languages.add(language_id)
                    matched_extensions.add(extension)

            for extension in matched_extensions:
                candidates = extension_languages[extension]
                if len(candidates) > 1:
                    ambiguous_extension_hits[extension] += 1
                    for language_id in candidates:
                        language_ambiguous_hits[language_id] += 1

            for language_id in matched_languages:
                language_file_hits[language_id] += 1

            if not matched_languages:
                suffix = path.suffix.lower()
                if suffix and suffix not in IGNORED_UNKNOWN_EXTENSIONS and suffix not in known_extensions:
                    unknown_extensions[suffix] += 1

            for platform_profile in registry.platforms:
                for marker in platform_profile.markers:
                    if _matches_marker(relative, filename, marker):
                        platform_hits[platform_profile.id].add(marker)
        if stop:
            break

    language_results = []
    for language in registry.languages:
        count = language_file_hits[language.id]
        if not count:
            continue
        language_results.append(
            {
                "id": language.id,
                "name": language.name,
                "family": language.family,
                "files": count,
                "confidence": (
                    "high"
                    if language_manifest_hits[language.id]
                    else "low"
                    if count == 1 and language_ambiguous_hits[language.id]
                    else "medium"
                ),
                "ambiguous_files": language_ambiguous_hits[language.id],
                "manifests": sorted(language_manifest_hits[language.id]),
                "package_managers": list(language.package_managers),
                "tools": _tool_status(language.tools),
            }
        )
    language_results.sort(key=lambda item: (-item["files"], item["id"]))

    platform_results = []
    for platform_profile in registry.platforms:
        markers = platform_hits[platform_profile.id]
        if markers:
            platform_results.append(
                {
                    "id": platform_profile.id,
                    "name": platform_profile.name,
                    "category": platform_profile.category,
                    "evidence": sorted(markers),
                    "tools": _tool_status(platform_profile.tools),
                }
            )
    platform_results.sort(key=lambda item: (item["category"], item["id"]))

    return {
        "schema": 1,
        "method": "names-only; file contents not read",
        "scanned_files": scanned_files,
        "max_files": max_files,
        "truncated": truncated,
        "skipped_directories": skipped_directories,
        "skipped_symlinks": skipped_symlinks,
        "scan_errors": scan_errors,
        "platforms": platform_results,
        "languages": language_results,
        "ambiguous_extensions": [
            {
                "extension": extension,
                "files": count,
                "candidates": sorted(extension_languages[extension]),
            }
            for extension, count in sorted(
                ambiguous_extension_hits.items(), key=lambda item: (-item[1], item[0])
            )[:25]
        ],
        "unmapped_extensions": [
            {"extension": extension, "files": count}
            for extension, count in sorted(unknown_extensions.items(), key=lambda item: (-item[1], item[0]))[:25]
        ],
    }

