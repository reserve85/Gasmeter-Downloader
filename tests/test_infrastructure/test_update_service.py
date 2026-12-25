"""The updater must look at this app's own repository."""

from __future__ import annotations

from app import __version__
from app.infrastructure.updating.update_service import UpdateService


def test_preconfigured_for_this_app():
    service = UpdateService()
    assert (service.owner, service.repo) == ("reserve85", "Gasmeter-Downloader")
    assert service.current_version == __version__
