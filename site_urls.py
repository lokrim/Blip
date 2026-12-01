import re
from ipaddress import IPv4Address, IPv6Address, ip_address
from socket import SOCK_STREAM, getaddrinfo
from urllib.parse import quote, urlsplit, urlunsplit

import idna

MAX_URL_LENGTH = 2048
URL_ERROR = "Enter a valid HTTP or HTTPS URL."
PUBLIC_HOST_ERROR = "Use a public host. Local and private addresses are blocked."


class InvalidSiteURL(ValueError):
    pass


def require_public_address(address: IPv4Address | IPv6Address) -> None:
    if isinstance(address, IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    if (
        not address.is_global
        or address.is_multicast
        or address.is_reserved
        or (isinstance(address, IPv6Address) and address.is_site_local)
    ):
        raise InvalidSiteURL(PUBLIC_HOST_ERROR)


def normalize_public_host(host: str) -> str:
    try:
        address = ip_address(host)
    except ValueError:
        address = None
    if address is not None:
        require_public_address(address)
        return f"[{address}]" if isinstance(address, IPv6Address) else str(address)

    try:
        hostname = (
            idna.encode(host, uts46=True, std3_rules=True)
            .decode()
            .lower()
            .removesuffix(".")
        )
    except idna.IDNAError as error:
        raise InvalidSiteURL(URL_ERROR) from error
    if "." not in hostname or hostname.endswith((".localhost", ".local", ".home.arpa")):
        raise InvalidSiteURL(PUBLIC_HOST_ERROR)
    if hostname.rsplit(".", 1)[1].isdigit():
        raise InvalidSiteURL(URL_ERROR)
    return hostname


def verify_public_dns(hostname: str) -> None:
    resolution_error = "The host could not be resolved. Check the URL and try again."
    try:
        # Resolve the fully qualified name without applying local DNS search suffixes.
        records = getaddrinfo(f"{hostname}.", None, type=SOCK_STREAM)
    except OSError as error:
        raise InvalidSiteURL(resolution_error) from error
    if not records:
        raise InvalidSiteURL(resolution_error)
    for record in records:
        require_public_address(ip_address(record[4][0]))


def normalize_site_url(value: str) -> str:
    value = value.strip(" ")
    if (
        not value
        or len(value) > MAX_URL_LENGTH
        or any(char.isspace() or ord(char) < 32 or char in "\\\x7f" for char in value)
    ):
        raise InvalidSiteURL(URL_ERROR)
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError as error:
        raise InvalidSiteURL(URL_ERROR) from error
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise InvalidSiteURL(URL_ERROR)
    if "@" in parts.netloc:
        raise InvalidSiteURL("Remove the username and password from the URL.")
    if parts.netloc.startswith("[") and not re.fullmatch(
        r"\[[0-9A-Fa-f:.]+\](?::[0-9]+)?", parts.netloc
    ):
        raise InvalidSiteURL(URL_ERROR)
    if (
        parts.netloc.endswith(":")
        or port == 0
        or re.search(r"%(?![0-9A-Fa-f]{2})", value)
    ):
        raise InvalidSiteURL(URL_ERROR)

    host = normalize_public_host(parts.hostname)
    default_port = 80 if parts.scheme == "http" else 443
    authority = f"{host}:{port}" if port is not None and port != default_port else host
    path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=")
    query = quote(parts.query, safe="/?%:@!$&'()*+,;=[]")
    url = urlunsplit((parts.scheme, authority, path, query, ""))
    if len(url) > MAX_URL_LENGTH:
        raise InvalidSiteURL(URL_ERROR)
    return url


def public_site_url(value: str) -> str:
    url = normalize_site_url(value)
    hostname = urlsplit(url).hostname
    try:
        ip_address(hostname)
    except ValueError:
        verify_public_dns(hostname)
    return url
