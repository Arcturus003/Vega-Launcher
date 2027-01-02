import socket
import unittest
from unittest import mock
import xml.etree.ElementTree as ET

import server_net


SAMPLE_SSDP_RESPONSE = (
    b"HTTP/1.1 200 OK\r\n"
    b"CACHE-CONTROL: max-age=1800\r\n"
    b"LOCATION: http://192.168.1.1:5000/rootDesc.xml\r\n"
    b"SERVER: Linux/3.10 UPnP/1.1 MiniUPnPd/2.1\r\n"
    b"ST: urn:schemas-upnp-org:device:InternetGatewayDevice:1\r\n"
    b"USN: uuid:1234-5678::urn:schemas-upnp-org:device:InternetGatewayDevice:1\r\n"
    b"\r\n"
)

SAMPLE_IGD_XML = b"""<?xml version="1.0"?>
<root xmlns="urn:schemas-upnp-org:device-1-0">
  <specVersion><major>1</major><minor>0</minor></specVersion>
  <device>
    <deviceType>urn:schemas-upnp-org:device:InternetGatewayDevice:1</deviceType>
    <deviceList>
      <device>
        <deviceType>urn:schemas-upnp-org:device:WANDevice:1</deviceType>
        <deviceList>
          <device>
            <deviceType>urn:schemas-upnp-org:device:WANConnectionDevice:1</deviceType>
            <serviceList>
              <service>
                <serviceType>urn:schemas-upnp-org:service:WANPPPConnection:1</serviceType>
                <controlURL>/ctl/PPP</controlURL>
              </service>
              <service>
                <serviceType>urn:schemas-upnp-org:service:WANIPConnection:1</serviceType>
                <controlURL>/ctl/IPConn</controlURL>
              </service>
            </serviceList>
          </device>
        </deviceList>
      </device>
    </deviceList>
  </device>
</root>
"""


class ServerNetTests(unittest.TestCase):
    """Pure unit tests for SSDP parsing and UPnP IGD SOAP builders (zero network I/O)."""

    def test_build_ssdp_msearch(self):
        payload = server_net.build_ssdp_msearch("urn:schemas-upnp-org:device:InternetGatewayDevice:1", mx=2)
        text = payload.decode("ascii")
        self.assertTrue(text.startswith("M-SEARCH * HTTP/1.1\r\n"))
        self.assertIn("HOST: 239.255.255.250:1900\r\n", text)
        self.assertIn('MAN: "ssdp:discover"\r\n', text)
        self.assertIn("MX: 2\r\n", text)
        self.assertIn("ST: urn:schemas-upnp-org:device:InternetGatewayDevice:1\r\n", text)
        self.assertTrue(text.endswith("\r\n\r\n"))

    def test_parse_ssdp_response(self):
        headers = server_net.parse_ssdp_response(SAMPLE_SSDP_RESPONSE)
        self.assertEqual(headers["location"], "http://192.168.1.1:5000/rootDesc.xml")
        self.assertEqual(headers["st"], "urn:schemas-upnp-org:device:InternetGatewayDevice:1")
        self.assertIn("MiniUPnPd", headers["server"])

    def test_extract_igd_control_url_prefers_wan_ip_connection(self):
        res = server_net.extract_igd_control_url(SAMPLE_IGD_XML, "http://192.168.1.1:5000/rootDesc.xml")
        self.assertEqual(
            res,
            ("http://192.168.1.1:5000/ctl/IPConn", "urn:schemas-upnp-org:service:WANIPConnection:1"),
        )

    def test_extract_igd_control_url_handles_url_base_and_invalid_xml(self):
        xml_with_base = b"""<root>
            <URLBase>http://10.0.0.1:49152</URLBase>
            <service>
                <serviceType>urn:schemas-upnp-org:service:WANPPPConnection:1</serviceType>
                <controlURL>upnp/control/WANPPPConn1</controlURL>
            </service>
        </root>"""
        res = server_net.extract_igd_control_url(xml_with_base, "http://10.0.0.1:1900/desc.xml")
        self.assertEqual(
            res,
            ("http://10.0.0.1:49152/upnp/control/WANPPPConn1", "urn:schemas-upnp-org:service:WANPPPConnection:1"),
        )
        self.assertIsNone(server_net.extract_igd_control_url(b"<not-valid-xml", "http://10.0.0.1/x"))

    def test_build_add_port_mapping_soap(self):
        svc = "urn:schemas-upnp-org:service:WANIPConnection:1"
        action, body = server_net.build_add_port_mapping_soap(
            svc, port=25565, internal_client="192.168.1.24", description="Vega Launcher", protocol="TCP"
        )
        self.assertEqual(action, f'"{svc}#AddPortMapping"')
        root = ET.fromstring(body)
        values = {elem.tag.rsplit("}", 1)[-1]: (elem.text or "") for elem in root.iter()}
        self.assertEqual(values["NewExternalPort"], "25565")
        self.assertEqual(values["NewInternalPort"], "25565")
        self.assertEqual(values["NewProtocol"], "TCP")
        self.assertEqual(values["NewInternalClient"], "192.168.1.24")
        self.assertEqual(values["NewEnabled"], "1")
        self.assertEqual(values["NewPortMappingDescription"], "Vega Launcher")
        self.assertEqual(values["NewLeaseDuration"], "0")

    def test_build_delete_port_mapping_soap(self):
        svc = "urn:schemas-upnp-org:service:WANIPConnection:1"
        action, body = server_net.build_delete_port_mapping_soap(svc, port=25565, protocol="TCP")
        self.assertEqual(action, f'"{svc}#DeletePortMapping"')
        root = ET.fromstring(body)
        values = {elem.tag.rsplit("}", 1)[-1]: (elem.text or "") for elem in root.iter()}
        self.assertEqual(values["NewExternalPort"], "25565")
        self.assertEqual(values["NewProtocol"], "TCP")

    def test_external_ip_soap_and_response_parsing(self):
        svc = "urn:schemas-upnp-org:service:WANIPConnection:1"
        action, body = server_net.build_get_external_ip_soap(svc)
        self.assertEqual(action, f'"{svc}#GetExternalIPAddress"')
        self.assertIn(b"GetExternalIPAddress", body)

        resp_xml = (
            b'<?xml version="1.0"?>'
            b'<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">'
            b"<s:Body>"
            b'<u:GetExternalIPAddressResponse xmlns:u="urn:schemas-upnp-org:service:WANIPConnection:1">'
            b"<NewExternalIPAddress>203.0.113.42</NewExternalIPAddress>"
            b"</u:GetExternalIPAddressResponse>"
            b"</s:Body></s:Envelope>"
        )
        self.assertEqual(server_net.parse_external_ip_response(resp_xml), "203.0.113.42")
        self.assertIsNone(server_net.parse_external_ip_response(b"<NewExternalIPAddress>not-an-ip</NewExternalIPAddress>"))

    def test_router_is_searched_on_the_adapter_that_has_the_internet(self):
        sock = mock.MagicMock()
        sock.__enter__.return_value = sock
        sock.recvfrom.side_effect = OSError("stop here")
        with mock.patch.object(server_net, "get_local_ip", return_value="192.168.1.5"), \
                mock.patch.object(server_net.socket, "socket", return_value=sock), \
                self.assertRaises(server_net.UpnpError):
            server_net.discover_igd()
        names = [c[0] for c in sock.method_calls]
        chosen = mock.call.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton("192.168.1.5"))
        self.assertLess(sock.method_calls.index(chosen), names.index("sendto"))

    def test_failed_open_leaves_no_port_behind(self):
        calls = []

        def soap(_url, action, _body, **_kw):
            calls.append(action.strip('"').split("#")[1])
            return b"<a/>"
        with mock.patch.object(server_net, "discover_igd", return_value=("http://r/", server_net.WAN_SERVICE_TYPES[0])), \
                mock.patch.object(server_net, "soap_call", soap):
            with self.assertRaises(server_net.UpnpError):
                server_net.open_port_upnp(25565, "192.168.1.5")
        self.assertEqual(calls, ["AddPortMapping", "GetExternalIPAddress", "DeletePortMapping"])

    def test_address_nobody_can_reach_is_refused_and_the_port_closed(self):
        calls, address = [], ""

        def soap(_url, action, _body, **_kw):
            calls.append(action.strip('"').split("#")[1])
            return f"<a><NewExternalIPAddress>{address}</NewExternalIPAddress></a>".encode()
        with mock.patch.object(server_net, "discover_igd", return_value=("http://r/", server_net.WAN_SERVICE_TYPES[0])), \
                mock.patch.object(server_net, "soap_call", soap):
            for address in ("100.72.3.4", "10.20.1.5", "192.168.0.10", "0.0.0.0"):
                calls.clear()
                with self.assertRaisesRegex(server_net.UpnpError, "Playit"):
                    server_net.open_port_upnp(25565, "192.168.1.5")
                self.assertEqual(calls[-1], "DeletePortMapping", address)
            calls.clear()
            address = "85.105.1.2"
            self.assertEqual(server_net.open_port_upnp(25565, "192.168.1.5").external_address, "85.105.1.2:25565")
            self.assertNotIn("DeletePortMapping", calls)

    def test_closing_a_port_the_router_forgot_counts_as_closed(self):
        mapping = server_net.UpnpMapping("http://r/", server_net.WAN_SERVICE_TYPES[0], 25565, "TCP", "1.2.3.4", "192.168.1.5")
        with mock.patch.object(server_net, "soap_call", side_effect=server_net.UpnpError("rejected (714: NoSuchEntryInArray).")):
            server_net.close_port_upnp(mapping)
        with mock.patch.object(server_net, "soap_call", side_effect=server_net.UpnpError("rejected (501: ActionFailed).")), \
                self.assertRaises(server_net.UpnpError):
            server_net.close_port_upnp(mapping)

    def test_parse_soap_fault(self):
        fault_xml = b"""<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
            <s:Body><s:Fault><faultstring>UPnPError</faultstring><detail>
            <UPnPError xmlns="urn:schemas-upnp-org:control-1-0">
                <errorCode>718</errorCode>
                <errorDescription>ConflictInMappingEntry</errorDescription>
            </UPnPError></detail></s:Fault></s:Body></s:Envelope>"""
        self.assertEqual(server_net.parse_soap_fault(fault_xml), "718: ConflictInMappingEntry")


if __name__ == "__main__":
    unittest.main()
