"""Single layered read API for a Hermes profile's ``config.yaml`` (#151791 Step 5).

Replaces the scattered top-level read functions (``load_config``, ``load_config_readonly``,
``read_raw_config``, ``read_raw_config_readonly``, ``load_user_config_effective``,
``load_user_config_raw_last_good``, ``require_readable_config_before_write``, and
``read_user_config_raw``) with one per-home :class:`ConfigStore` parameterized by
:class:`ConfigLayer` and :class:`OnReadError`.

Existing top-level functions remain as thin compatibility facades delegating here so callers
across the codebase keep working unchanged while new code (and post-move cleanups) target
``ConfigStore`` directly.
"""

from __future__ import annotations

import copy
from enum import Enum
from pathlib import Path
from typing import Any, Optional

PathLike = str | Path


class ConfigLayer(str, Enum):
    """Which projection of ``config.yaml`` to read."""

    RAW = "raw"
    """User ``config.yaml`` as written: no defaults, no ``${VAR}`` expansion, no managed overlay."""

    EFFECTIVE = "effective"
    """User ``config.yaml`` → ``${VAR}`` expansion → managed overlay → model-key canonicalization (no defaults)."""

    MERGED = "merged"
    """``DEFAULT_CONFIG`` ← user ``config.yaml`` → ``${VAR}`` expansion → managed overlay → canonicalized."""


class OnReadError(str, Enum):
    """How :meth:`ConfigStore.read` reacts to an unreadable, unparseable, or non-mapping file."""

    RECOVER = "recover"
    """Serve last-known-good (in-process → ``backups/config/*.good.*`` → defaults or ``{}``)."""

    RAISE = "raise"
    """Fail closed: raise on unreadable, unparseable, or non-mapping ``config.yaml``."""

    EMPTY = "empty"
    """Return ``{}`` / ``FailedConfigRead`` on missing or unparseable raw files (legacy ``read_raw_config``)."""


class ConfigStore:
    """Layered read surface for one profile home's ``config.yaml``.

    - :meth:`active` follows the process/context active profile dynamically (honouring
      ``HERMES_HOME`` overrides, ``--ignore-user-config``, and safe-worker frozen snapshots).
    - :meth:`for_home` / :meth:`for_path` bind a specific profile home or file path without
      mutating process-global state.
    - :meth:`root` targets the root home (``get_default_hermes_root()``), enforcing the
      root-scope secret isolation and managed-worker guard of ``load_root_config()``.
    """

    __slots__ = ("_explicit_path", "_is_root")

    def __init__(
        self,
        home: Optional[PathLike] = None,
        *,
        config_path: Optional[PathLike] = None,
        _is_root: bool = False,
    ) -> None:
        if home is not None and config_path is not None:
            raise ValueError("pass either home or config_path, not both")
        if _is_root and (home is not None or config_path is not None):
            raise ValueError("ConfigStore.root() cannot be combined with explicit home/config_path")
        if config_path is not None:
            self._explicit_path: Optional[Path] = Path(config_path)
        elif home is not None:
            self._explicit_path = Path(home) / "config.yaml"
        else:
            self._explicit_path = None
        self._is_root = _is_root

    @classmethod
    def active(cls) -> ConfigStore:
        """The store bound dynamically to the active profile home."""
        return _ACTIVE_STORE

    @classmethod
    def for_home(cls, home: PathLike) -> ConfigStore:
        """A store bound to ``Path(home) / 'config.yaml'``."""
        return cls(home=home)

    @classmethod
    def for_path(cls, config_path: PathLike) -> ConfigStore:
        """A store bound to an explicit ``config.yaml`` path."""
        return cls(config_path=config_path)

    @classmethod
    def root(cls) -> ConfigStore:
        """The store bound to the root home (``get_default_hermes_root()``)."""
        return _ROOT_STORE

    @property
    def config_path(self) -> Path:
        """Resolved ``config.yaml`` path for this store."""
        if self._explicit_path is not None:
            return self._explicit_path
        if self._is_root:
            from hermes_constants import get_default_hermes_root

            return get_default_hermes_root() / "config.yaml"
        from hermes_cli.config import get_config_path

        return get_config_path()

    @property
    def home(self) -> Path:
        """Profile home directory that owns :attr:`config_path`."""
        return self.config_path.parent

    def exists(self) -> bool:
        """Whether this store's user ``config.yaml`` currently exists in the active backend."""
        from hermes_cli.config_backend import config_exists

        return config_exists(self.config_path)

    def version(self) -> tuple[Any, ...]:
        """Backend cache version for :attr:`config_path` (raises ``FileNotFoundError`` / ``OSError``)."""
        from hermes_cli.config_backend import config_cache_version

        return config_cache_version(self.config_path)

    def version_or_none(self) -> Optional[tuple[Any, ...]]:
        """Backend cache version for :attr:`config_path`, or ``None`` if absent/unreadable."""
        from hermes_cli.config_backend import config_cache_version_or_none

        return config_cache_version_or_none(self.config_path)

    def read(
        self,
        layer: ConfigLayer = ConfigLayer.MERGED,
        *,
        on_error: OnReadError = OnReadError.RECOVER,
        readonly: bool = False,
        backup: bool = True,
    ) -> dict[str, Any]:
        """Read ``config.yaml`` at *layer* under *on_error* policy.

        When *readonly* is ``True``, the returned mapping may alias an in-process cache entry
        (never mutate it); when ``False``, callers receive an isolated copy.
        """
        if self._is_root:
            return self._read_root(layer=layer, on_error=on_error, readonly=readonly, backup=backup)
        if layer is ConfigLayer.MERGED:
            return self._read_merged(on_error=on_error, readonly=readonly, backup=backup)
        if layer is ConfigLayer.EFFECTIVE:
            return self._read_effective(on_error=on_error, readonly=readonly, backup=backup)
        if layer is ConfigLayer.RAW:
            return self._read_raw(on_error=on_error, readonly=readonly)
        raise ValueError(f"unsupported ConfigLayer: {layer!r}")

    def read_unbuffered(self) -> dict[str, Any]:
        """Uncached raw user ``config.yaml`` as written (for write-back round-trips)."""
        from hermes_cli.config import read_user_config_raw

        return read_user_config_raw(self.config_path if self._is_root else self._explicit_path)

    def invalidate(self) -> None:
        """Evict this store's path from every in-process config cache."""
        from hermes_cli import config as _config
        from hermes_cli import config_effective, config_strict_read

        path_key = str(self.config_path)
        ignored_key = f"{path_key}\0ignored"
        with _config._CONFIG_LOCK:
            _config._RAW_CONFIG_CACHE.pop(path_key, None)
            _config._LOAD_CONFIG_CACHE.pop(path_key, None)
            _config._LOAD_CONFIG_CACHE.pop(ignored_key, None)
            _config._LAST_EXPANDED_CONFIG_BY_PATH.pop(path_key, None)
            _config._LAST_EXPANDED_CONFIG_BY_PATH.pop(ignored_key, None)
            config_effective._EFFECTIVE_CACHE.pop(path_key, None)
            config_effective._LAST_GOOD_USER_RAW.pop(path_key, None)
            config_effective._RAW_RECOVERED.pop(path_key, None)
            config_strict_read._STRICT_READ_CACHE.pop(path_key, None)

    @classmethod
    def clear_all_caches(cls) -> None:
        """Clear every in-process config cache across all homes."""
        from hermes_cli import config as _config
        from hermes_cli import config_effective, config_strict_read

        with _config._CONFIG_LOCK:
            _config._RAW_CONFIG_CACHE.clear()
            _config._LOAD_CONFIG_CACHE.clear()
            _config._LAST_EXPANDED_CONFIG_BY_PATH.clear()
            config_effective._EFFECTIVE_CACHE.clear()
            config_effective._LAST_GOOD_USER_RAW.clear()
            config_effective._RAW_RECOVERED.clear()
            config_strict_read._STRICT_READ_CACHE.clear()

    def _read_merged(self, *, on_error: OnReadError, readonly: bool, backup: bool) -> dict[str, Any]:
        from hermes_cli import config as _config

        if on_error is OnReadError.EMPTY:
            raise ValueError("ConfigLayer.MERGED does not support OnReadError.EMPTY; use RECOVER or RAISE")
        if on_error is OnReadError.RAISE:
            self._require_strict_for_merged()
        elif on_error is not OnReadError.RECOVER:
            raise ValueError(f"unsupported OnReadError: {on_error!r}")
        return _config._load_config_impl(
            want_deepcopy=not readonly,
            config_path=self._explicit_path,
            backup=backup,
        )

    def _require_strict_for_merged(self) -> None:
        from hermes_cli import config as _config
        from hermes_cli.config_backend import user_config_ignored
        from hermes_cli.config_strict_read import require_readable_strict_config

        if self._explicit_path is None:
            if _config._worker_config_snapshot() is not None or user_config_ignored():
                return
            require_readable_strict_config(_config.get_config_path())
            return
        require_readable_strict_config(self._explicit_path)

    def _read_effective(self, *, on_error: OnReadError, readonly: bool, backup: bool) -> dict[str, Any]:
        from hermes_cli.config_effective import load_user_config_effective

        if on_error is OnReadError.EMPTY:
            raise ValueError("ConfigLayer.EFFECTIVE does not support OnReadError.EMPTY; use RECOVER or RAISE")
        if on_error is OnReadError.RAISE:
            fail_closed = True
        elif on_error is OnReadError.RECOVER:
            fail_closed = False
        else:
            raise ValueError(f"unsupported OnReadError: {on_error!r}")
        # load_user_config_effective always returns a fresh copy; readonly is a caller contract.
        return load_user_config_effective(
            config_path=self._explicit_path,
            fail_closed=fail_closed,
            backup=backup,
        )

    def _read_raw(self, *, on_error: OnReadError, readonly: bool) -> dict[str, Any]:
        from hermes_cli import config as _config

        if on_error is OnReadError.EMPTY:
            return _config._read_raw_config_impl(want_deepcopy=not readonly, config_path=self._explicit_path)
        if on_error is OnReadError.RECOVER:
            from hermes_cli.config_effective import load_user_config_raw_last_good

            return load_user_config_raw_last_good(
                config_path=self._explicit_path,
                want_deepcopy=not readonly,
            )
        if on_error is OnReadError.RAISE:
            from hermes_cli.config_strict_read import require_readable_strict_config

            if self._explicit_path is None:
                snapshot = _config._worker_config_snapshot()
                if snapshot is not None:
                    return snapshot if readonly else copy.deepcopy(snapshot)
                return require_readable_strict_config(_config.get_config_path())
            return require_readable_strict_config(self._explicit_path)
        raise ValueError(f"unsupported OnReadError: {on_error!r}")

    def _read_root(self, *, layer: ConfigLayer, on_error: OnReadError, readonly: bool, backup: bool) -> dict[str, Any]:
        from agent.runtime_scope import bind_profile_scope
        from agent.safe_worker_policy import worker_config_snapshot
        from hermes_cli.config_effective import RootConfigUnavailable
        from hermes_constants import get_default_hermes_root, get_hermes_home

        root = get_default_hermes_root()
        if worker_config_snapshot() is not None:
            if get_hermes_home().resolve() != root.resolve():
                raise RootConfigUnavailable("a managed worker serving a named profile cannot read the root config")
            return _ACTIVE_STORE.read(layer, on_error=on_error, readonly=readonly, backup=backup)
        with bind_profile_scope(root, hydrate_secrets=False):
            return _ACTIVE_STORE.read(layer, on_error=on_error, readonly=readonly, backup=backup)


_ACTIVE_STORE = ConfigStore()
_ROOT_STORE = ConfigStore(_is_root=True)
