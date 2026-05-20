"""Slingshot: self-driving CI optimization agent."""
from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("slingshot")
except PackageNotFoundError:
    __version__ = "0.0.0+local"
