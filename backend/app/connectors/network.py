from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

from app.core.config import settings
from app.core.errors import ConnectorError

IpAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

METADATA = "Connectors cannot reach link-local addresses, which is where cloud instance metadata and its credentials live."
LOOPBACK = "Connectors cannot reach this machine's own loopback address."
PRIVATE = (
    "Connectors cannot reach private addresses in this deployment. "
    "An administrator can approve a specific warehouse host or network in "
    "CONNECTOR_PRIVATE_HOSTS."
)


def _privately_approved(host: str, ip: IpAddress) -> bool:
    if settings.connector_allow_private_hosts:
        return True
    names, networks = settings.connector_private_hosts
    return host.lower().rstrip(".") in names or any(ip in network for network in networks)


def _refusal(host: str, ip: IpAddress) -> str | None:
    if ip.is_link_local:
        return METADATA
    if ip.is_loopback or ip.is_unspecified:
        return LOOPBACK
    if (ip.is_private or ip.is_reserved or ip.is_multicast) and not _privately_approved(host, ip):
        return PRIVATE
    return None


def assert_reachable(host: str) -> str:
    cleaned = (host or "").strip().strip("[]")
    if not cleaned:
        raise ConnectorError("No host is configured for this connector.")

    try:
        resolved = socket.getaddrinfo(cleaned, None, proto=socket.IPPROTO_TCP)
    except OSError as exc:
        raise ConnectorError(f"{cleaned} could not be resolved to an address.") from exc

    vetted: list[str] = []
    for entry in resolved:
        address = str(entry[4][0])
        try:
            parsed = ipaddress.ip_address(address)
        except ValueError:
            continue
        refusal = _refusal(cleaned, parsed)
        if refusal is not None:
            raise ConnectorError(refusal)
        vetted.append(address)

    if not vetted:
        raise ConnectorError(f"{cleaned} did not resolve to a usable address.")
    return vetted[0]


def public_target(url: str) -> tuple[str, str]:
    cleaned = (url or "").strip()
    if not cleaned:
        raise ConnectorError("No endpoint URL is configured.")

    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ConnectorError("The endpoint must be an http:// or https:// URL.")
    if not parsed.hostname:
        raise ConnectorError("The endpoint URL names no host.")
    if parsed.username is not None or parsed.password is not None:
        raise ConnectorError(
            "Put credentials in the token field, not in the endpoint URL, so they are only "
            "sent to the endpoint they belong to."
        )

    return cleaned, assert_reachable(parsed.hostname)


def assert_public_url(url: str) -> str:
    return public_target(url)[0]


def origin_of(url: str) -> tuple[str, str, int | None]:
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    port = parsed.port or {"http": 80, "https": 443}.get(scheme)
    return scheme, (parsed.hostname or "").lower(), port
