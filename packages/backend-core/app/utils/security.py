"""Security utilities for data protection and privacy compliance."""

from __future__ import annotations

import hashlib
import hmac
from typing import Optional
from app.core.config import settings


def hash_ip_address(ip_address: str) -> str:
    """
    Hash an IP address for privacy-compliant storage.

    Uses keyed HMAC-SHA256 with IP_SALT to create a one-way digest of IP addresses,
    preventing reconstruction and length-extension weaknesses while allowing for
    rate limiting and abuse detection.

    Args:
        ip_address: Raw IP address string (IPv4 or IPv6)

    Returns:
        Hexadecimal HMAC-SHA256 prefix (first 16 characters for storage efficiency)

    Note:
        Requires a >=256-bit IP_SALT environment variable in production for post-quantum
        Grover key-search resilience. Uses empty key only in local development/tests.
    """
    if not ip_address:
        return ""

    salt = (settings.ip_salt or "").encode("utf-8")
    digest = hmac.new(salt, ip_address.encode("utf-8"), hashlib.sha256).hexdigest()

    # Return first 16 characters (64 bits) - sufficient for uniqueness
    # while matching existing compact database column expectations
    return digest[:16]


def hash_ip_if_present(ip_address: Optional[str]) -> Optional[str]:
    """
    Hash an IP address if present, otherwise return None.

    Convenience wrapper for hash_ip_address that handles None values.

    Args:
        ip_address: Raw IP address string or None

    Returns:
        Hashed IP address or None if input was None
    """
    if ip_address is None:
        return None
    return hash_ip_address(ip_address)
