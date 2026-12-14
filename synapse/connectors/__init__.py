"""Connector definitions and construction factory for Synapse."""

from synapse.connectors.base import BaseConnector
from synapse.connectors.factory import makeconnectors
from synapse.connectors.filesystem import FileSystemConnector, FilesystemConnector
from synapse.connectors.gmail import GmailConnector, GmailConnectors
from synapse.connectors.mcp_wrapper import MCPConnector
from synapse.connectors.notion import (
    NotionConnector,
    NotionConnectors,
    NotionsConnector,
)
from synapse.connectors.photos import (
    GooglePhotosConnector,
    GooglePhotosConnectors,
)
from synapse.connectors.web_fetch import WebFetchConnector

__all__ = [
    "BaseConnector",
    "FileSystemConnector",
    "FilesystemConnector",
    "GmailConnector",
    "GmailConnectors",
    "GooglePhotosConnector",
    "GooglePhotosConnectors",
    "MCPConnector",
    "NotionConnector",
    "NotionConnectors",
    "NotionsConnector",
    "WebFetchConnector",
    "makeconnectors",
]
