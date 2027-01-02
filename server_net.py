from __future__ import annotations

import html
import ipaddress
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, replace
from typing import Optional

from PySide6.QtCore import QThread, Signal

from i18n import tx

SSDP_ADDR = ("239.255.255.250", 1900)
UPNP_DESCRIPTION_DEFAULT = "Vega Launcher"
UPNP_TIMEOUT_SEC = 3.0

IGD_SEARCH_TARGETS = (
    "urn:schemas-upnp-org:device:InternetGatewayDevice:1",
    "urn:schemas-upnp-org:service:WANIPConnection:1",
    "urn:schemas-upnp-org:service:WANIPConnection:2",
    "urn:schemas-upnp-org:service:WANPPPConnection:1",
)

WAN_SERVICE_TYPES = (
    "urn:schemas-upnp-org:service:WANIPConnection:1",
    "urn:schemas-upnp-org:service:WANIPConnection:2",
    "urn:schemas-upnp-org:service:WANPPPConnection:1",
)


class UpnpError(RuntimeError):
    """User-facing UPnP / IGD error with localized message."""


@dataclass(frozen=True)
class UpnpMapping:
    control_url: str
    service_type: str
    port: int
    protocol: str
    external_ip: str
    internal_ip: str

    @property
    def external_address(self) -> str:
        return f"{self.external_ip}:{self.port}"


def get_local_ip() -> str:
    """Discover the host's preferred LAN IPv4 address using stdlib sockets (no packets sent)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    return "127.0.0.1"


def build_ssdp_msearch(st: str = IGD_SEARCH_TARGETS[0], mx: int = 2) -> bytes:
    """Build an SSDP M-SEARCH UDP datagram for UPnP IGD discovery."""
    msg = (
        "M-SEARCH * HTTP/1.1\r\n"
        f"HOST: {SSDP_ADDR[0]}:{SSDP_ADDR[1]}\r\n"
        'MAN: "ssdp:discover"\r\n'
        f"MX: {int(mx)}\r\n"
        f"ST: {st}\r\n"
        "\r\n"
    )
    return msg.encode("ascii")


def parse_ssdp_response(raw: bytes | str) -> dict[str, str]:
    """Parse an SSDP M-SEARCH HTTP response into lowercase header keys."""
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
    headers: dict[str, str] = {}
    lines = text.splitlines()
    for line in lines[1:]:
        line = line.strip()
        if not line or ":" not in line:
            continue
        key, val = line.split(":", 1)
        key = key.strip().lower()
        if key:
            headers[key] = val.strip()
    return headers


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def extract_igd_control_url(description_xml: bytes | str, location_url: str) -> Optional[tuple[str, str]]:
    """Extract (control_url, service_type) for WANIPConnection/WANPPPConnection from an IGD XML document."""
    try:
        raw_bytes = description_xml.encode("utf-8") if isinstance(description_xml, str) else bytes(description_xml)
        root = ET.fromstring(raw_bytes)
    except ET.ParseError:
        return None

    url_base = ""
    for elem in root.iter():
        if _local_tag(elem.tag) == "URLBase" and elem.text and elem.text.strip():
            url_base = elem.text.strip()
            break
    base_url = url_base or location_url

    found: dict[str, str] = {}
    for elem in root.iter():
        if _local_tag(elem.tag) != "service":
            continue
        svc_type = ""
        ctrl_url = ""
        for child in elem:
            t = _local_tag(child.tag)
            if t == "serviceType" and child.text:
                svc_type = child.text.strip()
            elif t == "controlURL" and child.text:
                ctrl_url = child.text.strip()
        if svc_type in WAN_SERVICE_TYPES and ctrl_url:
            found[svc_type] = urllib.parse.urljoin(base_url, ctrl_url)

    for preferred in WAN_SERVICE_TYPES:
        if preferred in found:
            return found[preferred], preferred
    return None


def _build_soap_envelope(service_type: str, action: str, params: dict[str, str]) -> tuple[str, bytes]:
    inner = "".join(
        f"<{k}>{html.escape(str(v), quote=False)}</{k}>"
        for k, v in params.items()
    )
    body = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
        "<s:Body>"
        f'<u:{action} xmlns:u="{html.escape(service_type, quote=True)}">'
        f"{inner}"
        f"</u:{action}>"
        "</s:Body>"
        "</s:Envelope>"
    )
    soap_action = f'"{service_type}#{action}"'
    return soap_action, body.encode("utf-8")


def build_add_port_mapping_soap(
    service_type: str,
    port: int,
    internal_client: str,
    description: str = UPNP_DESCRIPTION_DEFAULT,
    protocol: str = "TCP",
    lease_duration: int = 0,
) -> tuple[str, bytes]:
    """Build SOAPAction header and XML body for IGD AddPortMapping."""
    port_str = str(int(port))
    return _build_soap_envelope(
        service_type,
        "AddPortMapping",
        {
            "NewRemoteHost": "",
            "NewExternalPort": port_str,
            "NewProtocol": protocol.upper(),
            "NewInternalPort": port_str,
            "NewInternalClient": internal_client,
            "NewEnabled": "1",
            "NewPortMappingDescription": description,
            "NewLeaseDuration": str(int(lease_duration)),
        },
    )


def build_delete_port_mapping_soap(
    service_type: str,
    port: int,
    protocol: str = "TCP",
) -> tuple[str, bytes]:
    """Build SOAPAction header and XML body for IGD DeletePortMapping."""
    return _build_soap_envelope(
        service_type,
        "DeletePortMapping",
        {
            "NewRemoteHost": "",
            "NewExternalPort": str(int(port)),
            "NewProtocol": protocol.upper(),
        },
    )


def build_get_external_ip_soap(service_type: str) -> tuple[str, bytes]:
    """Build SOAPAction header and XML body for IGD GetExternalIPAddress."""
    return _build_soap_envelope(service_type, "GetExternalIPAddress", {})


def parse_external_ip_response(xml_data: bytes | str) -> Optional[str]:
    """Extract NewExternalIPAddress from a GetExternalIPAddressResponse SOAP XML."""
    try:
        raw_bytes = xml_data.encode("utf-8") if isinstance(xml_data, str) else bytes(xml_data)
        root = ET.fromstring(raw_bytes)
    except ET.ParseError:
        return None
    for elem in root.iter():
        if _local_tag(elem.tag) == "NewExternalIPAddress" and elem.text:
            candidate = elem.text.strip()
            try:
                ipaddress.ip_address(candidate)
                return candidate
            except ValueError:
                return None
    return None


def parse_soap_fault(xml_data: bytes | str) -> Optional[str]:
    """Extract UPnP errorCode/errorDescription or faultstring from a SOAP Fault XML."""
    try:
        raw_bytes = xml_data.encode("utf-8") if isinstance(xml_data, str) else bytes(xml_data)
        root = ET.fromstring(raw_bytes)
    except ET.ParseError:
        return None
    err_code = ""
    err_desc = ""
    fault_str = ""
    for elem in root.iter():
        t = _local_tag(elem.tag)
        txt = (elem.text or "").strip()
        if not txt:
            continue
        if t == "errorCode" and not err_code:
            err_code = txt
        elif t == "errorDescription" and not err_desc:
            err_desc = txt
        elif t == "faultstring" and not fault_str:
            fault_str = txt
    if err_code and err_desc:
        return f"{err_code}: {err_desc}"
    return err_desc or fault_str or None


def _validate_http_url(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def discover_igd(timeout: float = UPNP_TIMEOUT_SEC, lang: str = "tr") -> tuple[str, str]:
    """Discover a UPnP Internet Gateway Device on the local network via SSDP."""
    deadline = time.monotonic() + max(0.5, float(timeout))
    locations: list[str] = []
    seen: set[str] = set()

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            # Left to Windows, the search can leave through a virtual adapter (Hyper-V, VPN) the router never hears
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(get_local_ip()))
            for st in IGD_SEARCH_TARGETS[:2]:
                sock.sendto(build_ssdp_msearch(st, mx=2), SSDP_ADDR)

            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                sock.settimeout(min(remaining, 1.0))
                try:
                    data, _addr = sock.recvfrom(8192)
                except socket.timeout:
                    if locations:
                        break
                    continue
                headers = parse_ssdp_response(data)
                loc = headers.get("location", "")
                if loc and loc not in seen and _validate_http_url(loc):
                    seen.add(loc)
                    locations.append(loc)
    except OSError as e:
        raise UpnpError(
            tx(f"UPnP network discovery failed: {e}", f"UPnP ağ keşfi başarısız: {e}", lang)
        ) from e

    for loc in locations:
        remaining = max(0.5, deadline - time.monotonic())
        try:
            req = urllib.request.Request(loc, method="GET")
            with urllib.request.urlopen(req, timeout=min(remaining, timeout)) as resp:
                xml_body = resp.read(256 * 1024)
            ctrl = extract_igd_control_url(xml_body, loc)
            if ctrl:
                return ctrl
        except (urllib.error.URLError, OSError, TimeoutError):
            continue

    raise UpnpError(
        tx(
            "UPnP router not found or UPnP is disabled on your modem.",
            "UPnP destekli yönlendirici bulunamadı veya modemde UPnP kapalı.",
            lang,
        )
    )


def soap_call(control_url: str, soap_action: str, body: bytes, timeout: float = UPNP_TIMEOUT_SEC, lang: str = "tr") -> bytes:
    """Send a SOAP 1.1 POST request to the discovered IGD control URL."""
    if not _validate_http_url(control_url):
        raise UpnpError(tx("Invalid UPnP control URL.", "Geçersiz UPnP kontrol adresi.", lang))
    req = urllib.request.Request(
        control_url,
        data=body,
        headers={
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPAction": soap_action,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read(128 * 1024)
    except urllib.error.HTTPError as e:
        fault = None
        try:
            fault = parse_soap_fault(e.read(64 * 1024))
        except Exception:
            pass
        detail = fault or f"HTTP {e.code}"
        raise UpnpError(
            tx(f"Router rejected UPnP request ({detail}).", f"Yönlendirici UPnP isteğini reddetti ({detail}).", lang)
        ) from e
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as e:
        raise UpnpError(
            tx(f"Router did not respond in time ({e}).", f"Yönlendirici zamanında yanıt vermedi ({e}).", lang)
        ) from e


def open_port_upnp(
    port: int,
    local_ip: str = "",
    description: str = UPNP_DESCRIPTION_DEFAULT,
    timeout: float = UPNP_TIMEOUT_SEC,
    lang: str = "tr",
) -> UpnpMapping:
    """Discover IGD, open a TCP port mapping, and query the router's external IP."""
    port_int = int(port)
    if not (1 <= port_int <= 65535):
        raise UpnpError(tx("Invalid server port.", "Geçersiz sunucu portu.", lang))
    lan_ip = local_ip or get_local_ip()
    if lan_ip.startswith("127."):
        raise UpnpError(
            tx("Could not determine local LAN IP address.", "Yerel ağ IP adresi belirlenemedi.", lang)
        )
    control_url, service_type = discover_igd(timeout=timeout, lang=lang)
    action, body = build_add_port_mapping_soap(
        service_type=service_type,
        port=port_int,
        internal_client=lan_ip,
        description=description,
        protocol="TCP",
        lease_duration=0,
    )
    soap_call(control_url, action, body, timeout=timeout, lang=lang)

    mapping = UpnpMapping(
        control_url=control_url,
        service_type=service_type,
        port=port_int,
        protocol="TCP",
        external_ip="",
        internal_ip=lan_ip,
    )
    try:
        ext_action, ext_body = build_get_external_ip_soap(service_type)
        ext_xml = soap_call(control_url, ext_action, ext_body, timeout=timeout, lang=lang)
        external_ip = parse_external_ip_response(ext_xml)
        if not external_ip:
            raise UpnpError(
                tx(
                    "The router did not return an external IP, so the port was not left open.",
                    "Yönlendirici dış IP adresi döndürmedi; port açık bırakılmadı.",
                    lang,
                )
            )
        if not ipaddress.ip_address(external_ip).is_global:  # the provider shares one real address, or a second router
            raise UpnpError(
                tx(
                    f"Your connection has no public address of its own ({external_ip}), so friends could not join this way. "
                    "The port was not left open. Allow Playit when the server starts and use its address.",
                    f"Bağlantının internette kendine ait bir adresi yok ({external_ip}); arkadaşların bu yolla giremez. "
                    "Port açık bırakılmadı. Sunucu başlarken Playit'e izin verip onun adresini kullan.",
                    lang,
                )
            )
    except UpnpError:
        try:
            close_port_upnp(mapping, timeout=timeout, lang=lang)  # reported as failed, so nothing else would close it
        except UpnpError as e:
            raise UpnpError(
                tx(f"Port {port_int} was opened but could not be checked or closed. Close it in your router settings. {e}",
                   f"{port_int} portu açıldı ama denetlenemedi ve kapatılamadı. Modem ayarlarından kapatın. {e}", lang)
            ) from e
        raise
    return replace(mapping, external_ip=external_ip)


def close_port_upnp(mapping: UpnpMapping, timeout: float = UPNP_TIMEOUT_SEC, lang: str = "tr") -> None:
    """Remove a previously created UPnP port mapping from the router."""
    action, body = build_delete_port_mapping_soap(
        service_type=mapping.service_type,
        port=mapping.port,
        protocol=mapping.protocol,
    )
    try:
        soap_call(mapping.control_url, action, body, timeout=timeout, lang=lang)
    except UpnpError as e:
        if "(714" not in str(e):  # NoSuchEntryInArray: the router has already forgotten it, so it is closed
            raise


class UpnpWorkerThread(QThread):
    """Runs UPnP open/close off the GUI thread and emits results via a custom signal."""

    upnp_finished = Signal(str, bool, object, str)

    def __init__(
        self,
        action: str,
        port: int = 25565,
        local_ip: str = "",
        mapping: Optional[UpnpMapping] = None,
        timeout: float = UPNP_TIMEOUT_SEC,
        lang: str = "tr",
        parent=None,
    ):
        super().__init__(parent)
        self.action = action
        self.port = port
        self.local_ip = local_ip
        self.mapping = mapping
        self.timeout = timeout
        self.lang = lang

    def run(self):
        try:
            if self.action == "open":
                result = open_port_upnp(
                    port=self.port,
                    local_ip=self.local_ip,
                    description=UPNP_DESCRIPTION_DEFAULT,
                    timeout=self.timeout,
                    lang=self.lang,
                )
                msg = tx(
                    f"UPnP port opened: {result.external_address}",
                    f"UPnP portu açıldı: {result.external_address}",
                    self.lang,
                )
                self.upnp_finished.emit("open", True, result, msg)
            elif self.action == "close" and self.mapping is not None:
                close_port_upnp(self.mapping, timeout=self.timeout, lang=self.lang)
                msg = tx("UPnP port mapping closed.", "UPnP port yönlendirmesi kapatıldı.", self.lang)
                self.upnp_finished.emit("close", True, None, msg)
            else:
                self.upnp_finished.emit(self.action, False, None, "")
        except UpnpError as e:
            self.upnp_finished.emit(self.action, False, self.mapping, str(e))
        except Exception as e:
            self.upnp_finished.emit(
                self.action,
                False,
                self.mapping,
                tx(f"UPnP error: {e}", f"UPnP hatası: {e}", self.lang),
            )
