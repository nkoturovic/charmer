import hashlib
import http.client
import os
import socket
import ssl
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from charmer.util import CharmerError, clean

GITHUB = ("github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com")
BUNDLES = ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt",
           "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem", "/etc/ssl/ca-bundle.pem", "/etc/ssl/cert.pem")


def context():
    file = os.getenv("SSL_CERT_FILE") or None
    directory = os.getenv("SSL_CERT_DIR") or None
    if file or directory:
        file = file if file and os.path.isfile(file) else None
        directory = directory if directory and os.path.isdir(directory) else None
        if not (file or directory):
            return ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    else:
        defaults = ssl.get_default_verify_paths()
        try:
            available = defaults.cafile or (defaults.capath and os.listdir(defaults.capath))
        except OSError:
            available = False
        if not available:
            file = next((p for p in BUNDLES if os.path.isfile(p)), None)
    try:
        return ssl.create_default_context(cafile=file, capath=directory)
    except OSError:
        # An unusable private CA must not silently fall back to public trust.
        return ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


def _error(message, fix, status=None):
    error = CharmerError(message, fix)
    error.status = status
    return error


def _reason(exc):
    if isinstance(exc, urllib.error.URLError):
        exc = exc.reason
    if not isinstance(exc, (OSError, str)):
        # Invalid requests can include a credential header in the exception text.
        return "invalid request or response"
    reason = getattr(exc, "verify_message", None) or getattr(exc, "strerror", None) or exc
    detail = clean(reason).strip().rstrip(".")
    if isinstance(exc, socket.gaierror):
        return f"DNS lookup failed: {detail}"
    if isinstance(exc, ssl.SSLCertVerificationError):
        return f"TLS certificate check failed: {detail}"
    if isinstance(exc, TimeoutError):
        return detail or "connection timed out"
    if isinstance(exc, ConnectionRefusedError):
        return detail or "connection refused"
    return detail or "connection failed"


class Redirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, hosts):
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        dest = urlsplit(newurl)
        if dest.scheme != "https" or dest.netloc not in self.hosts:
            raise _error("the server redirected the request", "check the server address", code)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@contextmanager
def _open(url, timeout, headers, hosts):
    try:
        if urlsplit(url).scheme not in ("http", "https"):
            raise ValueError
        opener = urllib.request.build_opener(Redirects(hosts), urllib.request.HTTPSHandler(context=context()))
        request = urllib.request.Request(url)
        for name, value in (headers or {}).items():
            request.add_unredirected_header(name, value)
        with opener.open(request, timeout=timeout) as response:
            yield response
    except urllib.error.HTTPError as exc:
        exc.close()
        raise _error(f"the server returned HTTP {exc.code}", "check the server address and access", exc.code) from None
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise _error(f"the transfer failed: {_reason(exc)}", "check the connection and try again") from None


def get(url, limit=1 << 20, timeout=20, headers=None, hosts=()):
    with _open(url, timeout, headers, hosts) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise _error("the response is too large", "check the server address")
    return data


def download(url, dest, size, sha256, progress=None):
    if isinstance(url, Path):
        source = url.open("rb")
    else:
        parsed = urlsplit(url)
        if parsed.scheme != "https":
            raise _error("downloads require HTTPS", "check the download address")
        hosts = GITHUB if parsed.hostname == "github.com" else (parsed.netloc,)
        source = _open(url, 60, None, hosts)
    digest = hashlib.sha256()
    received = 0
    with source as stream, dest.open("wb") as out:
        while block := stream.read(min(1 << 20, size + 1 - received)):
            received += len(block)
            if received > size:
                break
            out.write(block)
            digest.update(block)
            if progress:
                progress(received, size)
    if received != size or digest.hexdigest() != sha256:
        raise _error("the file does not match its expected size or checksum", "get a fresh copy and retry")
