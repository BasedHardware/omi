"""Checkout shim; the image copies ``backend/utils/websocket_write_lock.py`` over this module.

NeMo owns the top-level utils package in that image.
"""

from utils.websocket_write_lock import serialize_websocket_drains

__all__ = ['serialize_websocket_drains']
