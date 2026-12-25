"""Update configuration of Gasmeter Downloader.

The whole update flow lives in the shared ``github_updater`` package
(https://github.com/reserve85/github_updater); this module only tells it which
repository belongs to this application.
"""

from __future__ import annotations

from github_updater import UpdateService as _BaseUpdateService

from app import __version__


class UpdateService(_BaseUpdateService):
    """UpdateService pre-configured for Gasmeter Downloader."""

    def __init__(self, **kwargs):
        super().__init__(
            current_version=kwargs.pop("current_version", __version__),
            owner=kwargs.pop("owner", "reserve85"),
            repo=kwargs.pop("repo", "Gasmeter-Downloader"),
            app_name=kwargs.pop("app_name", "GasmeterDownloader"),
            **kwargs,
        )


__all__ = ["UpdateService"]
