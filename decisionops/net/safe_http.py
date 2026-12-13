"""Outbound HTTP that cannot be turned against our own network (SSRF guard).

Used for two things only: fetching photos a helpdesk points to, and posting signed webhooks.
Rules, applied to every request and every redirect hop:

* https only, no credentials in the URL, a real hostname (no IP literals, no `localhost`);
* the name is resolved once and every address must be public (not private, loopback,
  link-local, multicast, reserved or unspecified); the connection is then pinned to one of the
  checked addresses, so a second DNS answer cannot redirect it (DNS rebinding);
* a redirect is followed only for photo fetches, at most 3 times, and each hop is checked again;
  a webhook never follows one;
* the response is capped in size and time, and a photo must declare an image content type;
* nothing from us is forwarded: no cookies, no Authorization, no proxy settings from the
  environment.

One narrow, off-by-default exception exists so a demo can show a webhook arriving without a public
server: `COMMERCE_WEBHOOK_LOCAL_RECEIVER=127.0.0.1:<port>` lets webhook deliveries (never photo
fetches) go over plain http to exactly that loopback address and port. Nothing else is opened up.
"""

import ipaddress
import os
import socket
from urllib.parse import urljoin, urlsplit

import httpx

IMAGE_TYPES = ("image/jpeg", "image/png", "image/webp")
MAX_IMAGE_BYTES = 5_000_000
TIMEOUT = 5.0
MAX_REDIRECTS = 3


class UnsafeUrl(ValueError):
    """The URL or its response is not allowed. The message is safe to return to the caller."""


def _resolve(host, port, resolver):
    try:
        found = resolver(host, port, type=socket.SOCK_STREAM)
    except OSError:
        raise UnsafeUrl("The address could not be resolved") from None
    addresses = []
    for family, _, _, _, sockaddr in found:
        if family not in (socket.AF_INET, socket.AF_INET6):
            continue
        address = ipaddress.ip_address(sockaddr[0].split("%")[0])
        # `is_global` is False for private, loopback, link-local, reserved and unspecified space.
        if not address.is_global or address.is_multicast:
            raise UnsafeUrl("The address is not a public one")
        addresses.append(str(address))
    if not addresses:
        raise UnsafeUrl("The address could not be resolved")
    return list(dict.fromkeys(addresses))


def refuse_local_receiver_in_public():
    """The public deployment must not start with the demo-only loopback exception set."""
    if (
        os.environ.get("COMMERCE_PUBLIC_DEMO") == "1"
        and os.environ.get("COMMERCE_WEBHOOK_LOCAL_RECEIVER", "").strip()
    ):
        raise RuntimeError(
            "COMMERCE_WEBHOOK_LOCAL_RECEIVER is for local demos only and must not be set "
            "in the public deployment"
        )


def _local_receiver(parts, webhook):
    """True only for the one demo receiver named in the environment, and only for a webhook."""
    configured = os.environ.get("COMMERCE_WEBHOOK_LOCAL_RECEIVER", "").strip()
    if not webhook or not configured or parts.scheme != "http":
        return False
    host, _, port = configured.partition(":")
    try:
        return (
            host == "127.0.0.1"
            and port.isdigit()
            and parts.hostname == host
            and parts.port == int(port)
            and not parts.username
            and not parts.password
        )
    except ValueError:
        return False


def validate_url(url, *, webhook=False):
    """Everything that can be checked without the network: returns (host, port, path_and_query)."""
    if not isinstance(url, str) or not 8 <= len(url) <= 500 or not url.isascii():
        raise UnsafeUrl("The URL is not valid")
    parts = urlsplit(url)
    if _local_receiver(parts, webhook):
        return (
            parts.hostname,
            parts.port,
            (parts.path or "/") + ("?" + parts.query if parts.query else ""),
        )
    if parts.scheme != "https":
        raise UnsafeUrl("Only https URLs are allowed")
    if parts.username or parts.password or "@" in parts.netloc:
        raise UnsafeUrl("Credentials in a URL are not allowed")
    host = (parts.hostname or "").lower().rstrip(".")
    try:
        port = parts.port or 443
    except ValueError:
        raise UnsafeUrl("The URL is not valid") from None
    if not host or host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise UnsafeUrl("The address is not a public one")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise UnsafeUrl("Use a hostname, not an IP address")
    path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
    return host, port, path


def check(url, resolver=socket.getaddrinfo, *, webhook=False):
    """Validate a URL and return (hostname, port, path_and_query, [public addresses])."""
    host, port, path = validate_url(url, webhook=webhook)
    if _local_receiver(urlsplit(url), webhook):
        return host, port, path, [host]
    return host, port, path, _resolve(host, port, resolver)


def _send(
    method,
    host,
    port,
    path,
    addresses,
    *,
    headers,
    content,
    transport,
    stream_limit,
    scheme="https",
):
    """One request pinned to a checked address. Tries each address until one connects."""
    last = None
    for address in addresses:
        url = httpx.URL(scheme=scheme, host=address, port=port, path=path.split("?")[0])
        if "?" in path:
            url = url.copy_with(query=path.split("?", 1)[1].encode())
        try:
            with httpx.Client(
                transport=transport,
                timeout=TIMEOUT,
                follow_redirects=False,
                trust_env=False,
                cookies=None,
            ) as client:
                with client.stream(
                    method,
                    url,
                    headers={
                        "Host": host
                        if port == (443 if scheme == "https" else 80)
                        else f"{host}:{port}",
                        **headers,
                    },
                    content=content,
                    extensions={"sni_hostname": host} if scheme == "https" else {},
                ) as response:
                    body = bytearray()
                    for chunk in response.iter_bytes():
                        body += chunk
                        if len(body) > stream_limit:
                            raise UnsafeUrl("The response is too large")
                    return response.status_code, dict(response.headers), bytes(body)
        except (httpx.ConnectError, httpx.ConnectTimeout) as problem:
            last = problem
            continue
        except httpx.HTTPError:
            raise UnsafeUrl("The request failed") from None
    raise UnsafeUrl("The server could not be reached") from last


def fetch_image(url, *, resolver=socket.getaddrinfo, transport=None, max_bytes=MAX_IMAGE_BYTES):
    """GET a photo. Returns the bytes; the caller still sanitises them like any upload."""
    for _ in range(MAX_REDIRECTS + 1):
        host, port, path, addresses = check(url, resolver)
        status, headers, body = _send(
            "GET",
            host,
            port,
            path,
            addresses,
            headers={
                "Accept": "image/jpeg,image/png,image/webp",
                "User-Agent": "DecisionOps-fetch",
            },
            content=None,
            transport=transport,
            stream_limit=max_bytes,
        )
        if status in (301, 302, 303, 307, 308) and headers.get("location"):
            url = urljoin(url, headers["location"])
            continue
        if status != 200:
            raise UnsafeUrl("The photo could not be fetched")
        declared = headers.get("content-type", "").split(";")[0].strip().lower()
        if declared not in IMAGE_TYPES:
            raise UnsafeUrl("The URL did not return a JPEG, PNG or WebP image")
        return body
    raise UnsafeUrl("Too many redirects")


def post_json(url, body, headers, *, resolver=socket.getaddrinfo, transport=None):
    """POST a webhook. Returns the status code; a redirect is a failure, never followed."""
    host, port, path, addresses = check(url, resolver, webhook=True)
    status, _, _ = _send(
        "POST",
        host,
        port,
        path,
        addresses,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "DecisionOps-webhook",
            **headers,
        },
        content=body,
        transport=transport,
        stream_limit=65_536,
        scheme="http" if url.startswith("http://") else "https",
    )
    return status
