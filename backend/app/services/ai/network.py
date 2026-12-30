"""Address rules for the model server configured by the user.

The server fetches a URL typed in the interface, which is SSRF by design: Ollama lives
on the local network, so private addresses must stay allowed. What limits the risk:
http(s) only, no redirect, link-local addresses (cloud metadata) refused, the connection
made to the very address that was checked, and remote bodies never shown to the user.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from dataclasses import dataclass
from typing import Literal

import httpx

from .errors import AiError

Provider = Literal["ollama", "openai"]
Locality = Literal["machine", "network", "external", "unknown"]

RESOLVE_TIMEOUT_SECONDS = 5.0
# Shared address space: used by Tailscale and similar private networks.
_CGNAT = ipaddress.ip_network("100.64.0.0/10")
_AWS_METADATA_V6 = ipaddress.ip_address("fd00:ec2::254")


def normalise_base_url(raw: str, provider: Provider) -> str:
    """Validated base URL without trailing slash; raises a user-facing error."""
    text = raw.strip()
    try:
        url = httpx.URL(text)
        port = url.port
    except (httpx.InvalidURL, ValueError, TypeError):
        raise _invalid("Cette adresse n'est pas valide.") from None
    if url.scheme not in {"http", "https"} or not url.host:
        raise _invalid("L'adresse doit commencer par http:// ou https://.")
    if url.userinfo:
        raise _invalid("N'indiquez pas d'identifiants dans l'adresse : utilisez le champ clé API.")
    if url.query or url.fragment:
        raise _invalid("L'adresse ne doit contenir ni « ? » ni « # ».")
    if port is not None and not 0 < port < 65536:
        raise _invalid("Le port de cette adresse n'est pas valide.")

    path = url.path.rstrip("/")
    if provider == "ollama":
        for suffix in ("/v1", "/api"):
            path = path.removesuffix(suffix)
    else:
        path = path.removesuffix("/chat/completions") or "/v1"
    return f"{origin_of(text)}{path}"


def _invalid(message: str) -> AiError:
    return AiError(message, code="ai_invalid_url", status_code=422)


def origin_of(url: str) -> str:
    """scheme://host:port, the scope to which a saved key belongs."""
    parsed = httpx.URL(url)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    host = f"[{parsed.host}]" if ":" in parsed.host else parsed.host.lower()
    return f"{parsed.scheme}://{host}:{port}"


def host_of(url: str) -> str:
    return httpx.URL(url).host


def classify(address: str) -> Locality | Literal["forbidden"]:
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if ip.is_loopback:
        return "machine"
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip == _AWS_METADATA_V6:
        return "forbidden"
    if ip.is_private or (ip.version == 4 and ip in _CGNAT):
        return "network"
    return "external"


@dataclass(frozen=True)
class Target:
    addresses: tuple[str, ...]
    locality: Locality


async def resolve(base_url: str) -> Target:
    """Usable addresses of the host. One public address makes it external."""
    url = httpx.URL(base_url)
    port = url.port or (443 if url.scheme == "https" else 80)
    loop = asyncio.get_running_loop()
    try:
        async with asyncio.timeout(RESOLVE_TIMEOUT_SECONDS):
            infos = await loop.getaddrinfo(url.host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError, TimeoutError):
        raise AiError(
            f"Le nom « {url.host} » est introuvable sur le réseau. Vérifiez l'adresse.",
            code="ai_host_not_found",
            retryable=True,
        ) from None
    found = {str(info[4][0]): classify(str(info[4][0])) for info in infos}
    allowed = {address: kind for address, kind in found.items() if kind != "forbidden"}
    if not allowed:
        raise AiError(
            "Cette adresse est réservée au système et ne peut pas être utilisée.",
            code="ai_forbidden_address",
            status_code=422,
        )
    for locality in ("external", "network", "machine"):
        if locality in allowed.values():
            break
    return Target(addresses=tuple(allowed), locality=locality)  # type: ignore[arg-type]
