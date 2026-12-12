import usocket as socket
import time
import ure as re
import gc
import ssl


def _ticks_ms():
    if hasattr(time, "ticks_ms"):
        return time.ticks_ms()
    return int(time.monotonic() * 1000)


def _ticks_add(ticks, delta):
    if hasattr(time, "ticks_add"):
        return time.ticks_add(ticks, delta)
    return ticks + delta


def _ticks_diff(a, b):
    if hasattr(time, "ticks_diff"):
        return time.ticks_diff(a, b)
    return a - b


def _url_unquote(s):
    if "%" not in s:
        return s
    out = bytearray()
    i = 0
    n = len(s)
    while i < n:
        if s[i] == "%" and i + 2 < n:
            try:
                out.append(int(s[i + 1 : i + 3], 16))
                i += 3
                continue
            except ValueError:
                pass
        out.append(ord(s[i]))
        i += 1
    try:
        return out.decode("utf-8")
    except Exception:
        return s


def normalize_art_uri(uri, allow_png=False):
    """
    Unwraps embedded high-res baseline album art from Sonos Radio imgix URLs
    (which otherwise serve 200px progressive JPEGs that jpegdec cannot decode).
    If allow_png is True and an imgix URL has no embedded mark=, requests a 480px PNG.
    """
    if not uri:
        return uri
    if "imgix.net" in uri:
        if "mark=" in uri:
            idx = uri.find("mark=")
            rest = uri[idx + 5 :]
            amp = rest.find("&")
            if amp != -1:
                rest = rest[:amp]
            unquoted = _url_unquote(rest)
            if unquoted.startswith("http://") or unquoted.startswith("https://"):
                return unquoted
        elif allow_png:
            base = uri.split("?", 1)[0]
            return base + "?w=480&fm=png"
    return uri


def _unescape_xml(text, passes=1):
    if not text or "&" not in text:
        return text
    for _ in range(passes):
        if "&lt;" in text:
            text = text.replace("&lt;", "<")
        if "&gt;" in text:
            text = text.replace("&gt;", ">")
        if "&quot;" in text:
            text = text.replace("&quot;", '"')
        if "&apos;" in text:
            text = text.replace("&apos;", "'")
        if "&#39;" in text:
            text = text.replace("&#39;", "'")
        if "&amp;" in text:
            text = text.replace("&amp;", "&")
    return text


class Response:
    def __init__(self, status_code, content, headers=None):
        self.status_code = status_code
        self.content = content
        self.headers = headers or {}
        self._text = None

    @property
    def text(self):
        if self._text is None:
            try:
                self._text = self.content.decode("utf-8")
            except Exception:
                self._text = ""
        return self._text

    def close(self):
        pass


def _parse_url(url):
    if url.startswith("http://"):
        proto = "http:"
        rest = url[7:]
    elif url.startswith("https://"):
        proto = "https:"
        rest = url[8:]
    else:
        raise ValueError("Unsupported protocol: " + url)

    slash_idx = rest.find("/")
    if slash_idx == -1:
        host_port = rest
        path = ""
    else:
        host_port = rest[:slash_idx]
        path = rest[slash_idx + 1:]

    if ":" in host_port:
        host, port_str = host_port.split(":", 1)
        port = int(port_str)
    else:
        host = host_port
        port = 443 if proto == "https:" else 80

    return proto, host, port, path


def http_request(method, url, data=None, headers=None, timeout=6.0, max_bytes=524288, max_redirects=3, dest_path=None):
    current_url = url
    for _ in range(max_redirects + 1):
        proto, host, port, path = _parse_url(current_url)

        if proto == "https:":
            gc.collect()

        s = socket.socket()
        s.settimeout(timeout)
        try:
            ai = socket.getaddrinfo(host, port)
            addr = ai[0][-1]
            s.connect(addr)
            if proto == "https:":
                s = ssl.wrap_socket(s, server_hostname=host)

            default_port = 443 if proto == "https:" else 80
            host_header = host if port == default_port else f"{host}:{port}"

            s.write(b"%s /%s HTTP/1.1\r\n" % (method.encode(), path.encode()))
            s.write(b"Host: %s\r\n" % host_header.encode())
            s.write(b"Connection: close\r\n")

            if headers:
                for k, v in headers.items():
                    s.write(b"%s: %s\r\n" % (k.encode(), v.encode()))

            if data is not None:
                data_bytes = data.encode() if isinstance(data, str) else data
                s.write(b"Content-Length: %d\r\n" % len(data_bytes))
            else:
                data_bytes = None

            s.write(b"\r\n")
            if data_bytes:
                s.write(data_bytes)

            line = s.readline()
            if not line:
                raise ValueError("No HTTP response")

            parts = line.split(None, 2)
            if len(parts) < 2:
                raise ValueError("Invalid HTTP status line")
            status = int(parts[1])

            headers_resp = {}
            while True:
                line = s.readline()
                if not line or line == b"\r\n" or line == b"\n":
                    break
                try:
                    decoded = line.decode("utf-8")
                except Exception:
                    continue
                if ":" in decoded:
                    key, val = decoded.split(":", 1)
                    headers_resp[key.strip().lower()] = val.strip()

            # Handle redirects without downloading body
            if status in (301, 302, 303, 307, 308) and "location" in headers_resp:
                location = headers_resp["location"]
                if location.startswith("http://") or location.startswith("https://"):
                    current_url = location
                elif location.startswith("/"):
                    current_url = f"{proto}//{host_header}{location}"
                else:
                    current_url = f"{proto}//{host_header}/{location}"
                continue

            if dest_path is not None and status != 200:
                return Response(status, b"", headers_resp)

            chunked = "chunked" in headers_resp.get("transfer-encoding", "").lower()
            content_length = -1
            if "content-length" in headers_resp:
                try:
                    content_length = int(headers_resp["content-length"])
                except ValueError:
                    content_length = -1

            if content_length > max_bytes:
                raise MemoryError(f"Response too large: {content_length} > {max_bytes}")

            if dest_path is not None:
                written = 0
                with open(dest_path, "wb") as f:
                    if chunked:
                        while True:
                            line = s.readline()
                            if not line:
                                raise OSError("Unexpected EOF in chunked stream")
                            line_str = line.strip()
                            if not line_str:
                                continue
                            semi = line_str.find(b";")
                            if semi != -1:
                                line_str = line_str[:semi]
                            chunk_size = int(line_str, 16)
                            if chunk_size == 0:
                                s.readline()
                                break
                            if written + chunk_size > max_bytes:
                                raise MemoryError("Chunked response exceeds max_bytes")
                            remaining = chunk_size
                            while remaining > 0:
                                chunk = s.read(min(remaining, 2048))
                                if not chunk:
                                    raise OSError("Truncated HTTP chunk")
                                f.write(chunk)
                                written += len(chunk)
                                remaining -= len(chunk)
                            s.readline()
                    elif content_length >= 0:
                        remaining = content_length
                        while remaining > 0:
                            chunk = s.read(min(remaining, 2048))
                            if not chunk:
                                raise OSError("Truncated HTTP body")
                            f.write(chunk)
                            written += len(chunk)
                            remaining -= len(chunk)
                    else:
                        while True:
                            chunk = s.read(2048)
                            if not chunk:
                                break
                            if written + len(chunk) > max_bytes:
                                raise MemoryError("HTTP response exceeds max_bytes")
                            f.write(chunk)
                            written += len(chunk)
                return Response(status, b"" if written == 0 else b"OK", headers_resp)

            buf = bytearray()
            if chunked:
                while True:
                    line = s.readline()
                    if not line:
                        raise OSError("Unexpected EOF in chunked stream")
                    line_str = line.strip()
                    if not line_str:
                        continue
                    semi = line_str.find(b";")
                    if semi != -1:
                        line_str = line_str[:semi]
                    chunk_size = int(line_str, 16)
                    if chunk_size == 0:
                        s.readline()
                        break
                    if len(buf) + chunk_size > max_bytes:
                        raise MemoryError("Chunked response exceeds max_bytes")
                    remaining = chunk_size
                    while remaining > 0:
                        chunk = s.read(min(remaining, 2048))
                        if not chunk:
                            raise OSError("Truncated HTTP chunk")
                        buf.extend(chunk)
                        remaining -= len(chunk)
                    s.readline()
            elif content_length >= 0:
                buf = bytearray(content_length)
                mv = memoryview(buf)
                offset = 0
                has_readinto = hasattr(s, "readinto")
                while offset < content_length:
                    step = min(content_length - offset, 2048)
                    if has_readinto:
                        n = s.readinto(mv[offset : offset + step])
                        if not n:
                            raise OSError("Truncated HTTP body")
                        offset += n
                    else:
                        chunk = s.read(step)
                        if not chunk:
                            raise OSError("Truncated HTTP body")
                        n = len(chunk)
                        mv[offset : offset + n] = chunk
                        offset += n
                return Response(status, buf, headers_resp)
            else:
                while True:
                    chunk = s.read(2048)
                    if not chunk:
                        break
                    if len(buf) + len(chunk) > max_bytes:
                        raise MemoryError("HTTP response exceeds max_bytes")
                    buf.extend(chunk)

            return Response(status, buf, headers_resp)
        finally:
            try:
                s.close()
            except Exception:
                pass

    raise ValueError("Too many HTTP redirects")


def http_download_to_file(url, dest_path, timeout=8.0, max_bytes=262144, max_redirects=3):
    """Streams an HTTP/HTTPS GET response directly to a file using a small 2 KB buffer."""
    resp = http_request(
        "GET",
        url,
        timeout=timeout,
        max_bytes=max_bytes,
        max_redirects=max_redirects,
        dest_path=dest_path,
    )
    ok = resp.status_code == 200 and len(resp.content) > 0
    resp.close()
    return ok


class SonosDevice:
    def __init__(self, ip, port=1400, room_name=None, udn=None, invisible=False):
        self.ip = ip
        self.port = port
        self.room_name = room_name
        self.udn = udn
        self.invisible = invisible

    def get_device_info(self):
        """Fetches device description to find room name and UDN (Rincon ID)."""
        url = f"http://{self.ip}:{self.port}/xml/device_description.xml"
        try:
            gc.collect()
            response = http_request("GET", url, timeout=4.0, max_bytes=65536)
            if response.status_code == 200:
                xml = response.text
                room_match = re.search(r"<roomName>(.*?)</roomName>", xml)
                if room_match:
                    self.room_name = _unescape_xml(room_match.group(1), passes=1)

                udn_match = re.search(r"<UDN>(uuid:.*?)</UDN>", xml)
                if udn_match:
                    self.udn = udn_match.group(1)

                inv_match = re.search(r"<invisible>(.*?)</invisible>", xml)
                if inv_match and inv_match.group(1).strip() == "1":
                    self.invisible = True
            response.close()
        except Exception as e:
            print(f"Error getting device info for {self.ip}: {e}")
        return self.room_name, self.udn

    def get_zone_group_topology(self):
        """
        Queries ZoneGroupTopology#GetZoneGroupState on this speaker.
        Returns (devices_by_udn, room_to_device, udn_to_coordinator_udn) or None on error.
        """
        endpoint = f"http://{self.ip}:{self.port}/ZoneGroupTopology/Control"
        soap_action = '"urn:schemas-upnp-org:service:ZoneGroupTopology:1#GetZoneGroupState"'
        body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
            "<s:Body>"
            '<u:GetZoneGroupState xmlns:u="urn:schemas-upnp-org:service:ZoneGroupTopology:1"/>'
            "</s:Body></s:Envelope>"
        )
        headers = {
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPAction": soap_action,
        }
        try:
            gc.collect()
            response = http_request("POST", endpoint, data=body, headers=headers, timeout=5.0, max_bytes=131072)
            if response.status_code != 200:
                response.close()
                return None
            xml = _unescape_xml(response.text, passes=1)
            response.close()
        except Exception as e:
            print(f"ZoneGroupTopology error ({self.ip}): {e}")
            return None

        devices_by_udn = {}
        room_to_device = {}
        udn_to_coord = {}

        # Split by <ZoneGroup so we don't need complex regex backtracking
        groups = xml.split("<ZoneGroup ")
        for grp in groups[1:]:
            coord_match = re.search(r'Coordinator="([^"]+)"', grp)
            coord_udn = ("uuid:" + coord_match.group(1)) if coord_match else None

            members = grp.split("<ZoneGroupMember ")
            for m in members[1:]:
                tag_end = m.find(">")
                if tag_end != -1:
                    m = m[:tag_end]

                uuid_m = re.search(r'UUID="([^"]+)"', m)
                loc_m = re.search(r'Location="http://([^:/]+):?(\d*)/', m)
                name_m = re.search(r'ZoneName="([^"]+)"', m)
                if not (uuid_m and loc_m and name_m):
                    continue

                udn = "uuid:" + uuid_m.group(1)
                ip = loc_m.group(1)
                port_str = loc_m.group(2)
                port = int(port_str) if port_str else 1400
                room = _unescape_xml(name_m.group(1), passes=1)
                invisible = 'Invisible="1"' in m

                dev = SonosDevice(ip, port=port, room_name=room, udn=udn, invisible=invisible)
                devices_by_udn[udn] = dev
                if coord_udn:
                    udn_to_coord[udn] = coord_udn
                if not invisible:
                    # Prefer group coordinator if multiple visible entries share a room name
                    if room not in room_to_device or udn == coord_udn:
                        room_to_device[room] = dev

        if not devices_by_udn:
            return None
        return devices_by_udn, room_to_device, udn_to_coord

    def get_position_info(self):
        """Fetches current track info using AVTransport service."""
        endpoint = f"http://{self.ip}:{self.port}/MediaRenderer/AVTransport/Control"
        soap_action = '"urn:schemas-upnp-org:service:AVTransport:1#GetPositionInfo"'
        body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
            "<s:Body>"
            '<u:GetPositionInfo xmlns:u="urn:schemas-upnp-org:service:AVTransport:1">'
            "<InstanceID>0</InstanceID>"
            "</u:GetPositionInfo>"
            "</s:Body></s:Envelope>"
        )
        headers = {
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPAction": soap_action,
        }
        try:
            response = http_request("POST", endpoint, data=body, headers=headers, timeout=5.0, max_bytes=65536)
            if response.status_code == 200:
                xml = response.text
                response.close()
                return self._parse_position_info(xml)
            response.close()
        except Exception as e:
            print(f"GetPositionInfo error ({self.ip}): {e}")
        return None

    def get_media_info(self):
        """Fetches current media/station info (useful for radio streams when PositionInfo is empty)."""
        endpoint = f"http://{self.ip}:{self.port}/MediaRenderer/AVTransport/Control"
        soap_action = '"urn:schemas-upnp-org:service:AVTransport:1#GetMediaInfo"'
        body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
            "<s:Body>"
            '<u:GetMediaInfo xmlns:u="urn:schemas-upnp-org:service:AVTransport:1">'
            "<InstanceID>0</InstanceID>"
            "</u:GetMediaInfo>"
            "</s:Body></s:Envelope>"
        )
        headers = {
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPAction": soap_action,
        }
        try:
            response = http_request("POST", endpoint, data=body, headers=headers, timeout=4.0, max_bytes=32768)
            if response.status_code == 200:
                xml = response.text
                response.close()
                return self._parse_position_info(xml)
            response.close()
        except Exception as e:
            print(f"GetMediaInfo error ({self.ip}): {e}")
        return None

    def _parse_position_info(self, xml):
        """Extracts TrackURI and TrackMetaData from response."""
        info = {}

        track_uri_match = re.search(r"<TrackURI>(.*?)</TrackURI>", xml)
        if track_uri_match:
            info["track_uri"] = _unescape_xml(track_uri_match.group(1), passes=1)

        art_match = re.search(r"&lt;upnp:albumArtURI.*?&gt;(.*?)&lt;/upnp:albumArtURI&gt;", xml)
        if not art_match:
            art_match = re.search(r"<upnp:albumArtURI.*?>(.*?)</upnp:albumArtURI>", xml)
        if art_match:
            info["album_art_uri"] = _unescape_xml(art_match.group(1), passes=2)

        title_match = re.search(r"&lt;dc:title.*?&gt;(.*?)&lt;/dc:title&gt;", xml)
        if not title_match:
            title_match = re.search(r"<dc:title.*?>(.*?)</dc:title>", xml)
        if title_match:
            info["title"] = _unescape_xml(title_match.group(1), passes=2)

        artist_match = re.search(r"&lt;dc:creator.*?&gt;(.*?)&lt;/dc:creator&gt;", xml)
        if not artist_match:
            artist_match = re.search(r"<dc:creator.*?>(.*?)</dc:creator>", xml)
        if artist_match:
            info["artist"] = _unescape_xml(artist_match.group(1), passes=2)

        stream_match = re.search(r"&lt;r:streamContent.*?&gt;(.*?)&lt;/r:streamContent&gt;", xml)
        if not stream_match:
            stream_match = re.search(r"<r:streamContent.*?>(.*?)</r:streamContent>", xml)
        if stream_match:
            info["stream_content"] = _unescape_xml(stream_match.group(1), passes=2)

        return info

    def get_transport_info(self):
        """Fetches current transport status (PLAYING, STOPPED, PAUSED_PLAYBACK, etc)."""
        endpoint = f"http://{self.ip}:{self.port}/MediaRenderer/AVTransport/Control"
        soap_action = '"urn:schemas-upnp-org:service:AVTransport:1#GetTransportInfo"'
        body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
            "<s:Body>"
            '<u:GetTransportInfo xmlns:u="urn:schemas-upnp-org:service:AVTransport:1">'
            "<InstanceID>0</InstanceID>"
            "</u:GetTransportInfo>"
            "</s:Body></s:Envelope>"
        )
        headers = {
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPAction": soap_action,
        }
        try:
            response = http_request("POST", endpoint, data=body, headers=headers, timeout=4.0, max_bytes=16384)
            if response.status_code == 200:
                xml = response.text
                response.close()
                match = re.search(r"<CurrentTransportState>(.*?)</CurrentTransportState>", xml)
                if match:
                    return match.group(1)
            response.close()
        except Exception as e:
            print(f"GetTransportInfo error ({self.ip}): {e}")
        return None

    def _send_av_cmd(self, action, params=None):
        """Helper to send basic AVTransport commands."""
        endpoint = f"http://{self.ip}:{self.port}/MediaRenderer/AVTransport/Control"
        soap_action = f'"urn:schemas-upnp-org:service:AVTransport:1#{action}"'

        args = "<InstanceID>0</InstanceID>"
        if action == "Play":
            args += "<Speed>1</Speed>"
        if params:
            args += params

        body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
            "<s:Body>"
            f'<u:{action} xmlns:u="urn:schemas-upnp-org:service:AVTransport:1">'
            f"{args}"
            f"</u:{action}>"
            "</s:Body></s:Envelope>"
        )
        headers = {
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPAction": soap_action,
        }
        try:
            response = http_request("POST", endpoint, data=body, headers=headers, timeout=4.0, max_bytes=16384)
            ok = response.status_code == 200
            response.close()
            return ok
        except Exception as e:
            print(f"AV Cmd {action} error ({self.ip}): {e}")
            return False

    def play(self):
        return self._send_av_cmd("Play")

    def pause(self):
        return self._send_av_cmd("Pause")

    def next(self):
        return self._send_av_cmd("Next")

    def previous(self):
        return self._send_av_cmd("Previous")

    def get_volume(self):
        endpoint = f"http://{self.ip}:{self.port}/MediaRenderer/RenderingControl/Control"
        soap_action = '"urn:schemas-upnp-org:service:RenderingControl:1#GetVolume"'
        body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
            "<s:Body>"
            '<u:GetVolume xmlns:u="urn:schemas-upnp-org:service:RenderingControl:1">'
            "<InstanceID>0</InstanceID>"
            "<Channel>Master</Channel>"
            "</u:GetVolume>"
            "</s:Body></s:Envelope>"
        )
        headers = {
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPAction": soap_action,
        }
        try:
            response = http_request("POST", endpoint, data=body, headers=headers, timeout=4.0, max_bytes=16384)
            if response.status_code == 200:
                xml = response.text
                response.close()
                match = re.search(r"<CurrentVolume>(.*?)</CurrentVolume>", xml)
                if match:
                    return int(match.group(1))
            response.close()
        except Exception as e:
            print(f"GetVolume error ({self.ip}): {e}")
        return None

    def set_volume(self, volume):
        endpoint = f"http://{self.ip}:{self.port}/MediaRenderer/RenderingControl/Control"
        soap_action = '"urn:schemas-upnp-org:service:RenderingControl:1#SetVolume"'
        body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
            "<s:Body>"
            '<u:SetVolume xmlns:u="urn:schemas-upnp-org:service:RenderingControl:1">'
            "<InstanceID>0</InstanceID>"
            "<Channel>Master</Channel>"
            f"<DesiredVolume>{volume}</DesiredVolume>"
            "</u:SetVolume>"
            "</s:Body></s:Envelope>"
        )
        headers = {
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPAction": soap_action,
        }
        try:
            response = http_request("POST", endpoint, data=body, headers=headers, timeout=4.0, max_bytes=16384)
            response.close()
            return True
        except Exception as e:
            print(f"SetVolume error ({self.ip}): {e}")
            return False

    def set_relative_volume(self, adjustment):
        vol = self.get_volume()
        if vol is not None:
            new_vol = max(0, min(100, vol + adjustment))
            print(f"Vol: {vol} -> {new_vol}")
            self.set_volume(new_vol)

    def get_album_art_jpeg(self, uri, max_bytes=524288):
        """Downloads album art as bytes."""
        if not uri.startswith("http"):
            if not uri.startswith("/"):
                uri = "/" + uri
            url = f"http://{self.ip}:{self.port}{uri}"
        else:
            url = uri

        print(f"Fetching Art: {url}")
        try:
            gc.collect()
            response = http_request("GET", url, timeout=8.0, max_bytes=max_bytes)
            if response.status_code == 200 and response.content:
                data = response.content
                response.close()
                return data
            print(f"Art HTTP status: {response.status_code}")
            response.close()
        except Exception as e:
            print(f"Error fetching album art: {e}")
        return None

    def download_album_art_to_file(self, uri, dest_path="/art.jpg", max_bytes=262144):
        """Streams album art directly to a file to keep peak RAM tiny on RP2040."""
        if not uri.startswith("http"):
            if not uri.startswith("/"):
                uri = "/" + uri
            url = f"http://{self.ip}:{self.port}{uri}"
        else:
            url = uri

        print(f"Streaming Art to {dest_path}: {url}")
        try:
            gc.collect()
            ok = http_download_to_file(url, dest_path, timeout=8.0, max_bytes=max_bytes)
            gc.collect()
            return ok
        except Exception as e:
            print(f"Error streaming album art: {e}")
            gc.collect()
            return False

    def subscribe_av_transport(self, callback_url, timeout_sec=1800):
        """Subscribes to AVTransport UPnP GENA push events. Returns (sid, timeout_sec) or (None, 0)."""
        endpoint = f"http://{self.ip}:{self.port}/MediaRenderer/AVTransport/Event"
        headers = {
            "CALLBACK": f"<{callback_url}>",
            "NT": "upnp:event",
            "TIMEOUT": f"Second-{timeout_sec}",
        }
        try:
            response = http_request("SUBSCRIBE", endpoint, headers=headers, timeout=4.0, max_bytes=4096)
            if response.status_code == 200:
                sid = response.headers.get("sid")
                t_hdr = response.headers.get("timeout", f"Second-{timeout_sec}")
                actual_timeout = timeout_sec
                if "-" in t_hdr:
                    try:
                        actual_timeout = int(t_hdr.split("-", 1)[1])
                    except ValueError:
                        pass
                response.close()
                if sid:
                    return sid, actual_timeout
            response.close()
        except Exception as e:
            print(f"GENA Subscribe error ({self.ip}): {e}")
        return None, 0

    def renew_av_transport(self, sid, timeout_sec=1800):
        """Renews an existing AVTransport GENA subscription. Returns (sid, timeout_sec) or (None, 0)."""
        endpoint = f"http://{self.ip}:{self.port}/MediaRenderer/AVTransport/Event"
        headers = {
            "SID": sid,
            "TIMEOUT": f"Second-{timeout_sec}",
        }
        try:
            response = http_request("SUBSCRIBE", endpoint, headers=headers, timeout=4.0, max_bytes=4096)
            if response.status_code == 200:
                t_hdr = response.headers.get("timeout", f"Second-{timeout_sec}")
                actual_timeout = timeout_sec
                if "-" in t_hdr:
                    try:
                        actual_timeout = int(t_hdr.split("-", 1)[1])
                    except ValueError:
                        pass
                response.close()
                return sid, actual_timeout
            response.close()
        except Exception as e:
            print(f"GENA Renew error ({self.ip}): {e}")
        return None, 0

    def unsubscribe_av_transport(self, sid):
        """Best-effort unsubscribe from AVTransport GENA events."""
        if not sid:
            return
        endpoint = f"http://{self.ip}:{self.port}/MediaRenderer/AVTransport/Event"
        headers = {"SID": sid}
        try:
            response = http_request("UNSUBSCRIBE", endpoint, headers=headers, timeout=2.0, max_bytes=2048)
            response.close()
        except Exception:
            pass


class SonosEventListener:
    """Lightweight non-blocking HTTP server that receives UPnP GENA NOTIFY pushes."""

    def __init__(self, port=1401):
        self.port = port
        self.sock = None

    def start(self):
        self.close()
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        except Exception:
            pass
        s.bind(("0.0.0.0", self.port))
        s.listen(4)
        s.settimeout(0)
        self.sock = s

    def poll(self):
        """
        Accepts any pending NOTIFY connections without blocking.
        Returns None if no NOTIFY arrived, or a dict:
        {"transport_state": <str or None>} when at least one NOTIFY was received.
        """
        if self.sock is None:
            return None

        notified = False
        transport_state = None

        for _ in range(4):
            try:
                conn, _ = self.sock.accept()
            except OSError:
                break

            try:
                conn.settimeout(1.0)
                req_line = conn.readline()
                if req_line and req_line.startswith(b"NOTIFY"):
                    notified = True

                content_length = 0
                while True:
                    line = conn.readline()
                    if not line or line == b"\r\n" or line == b"\n":
                        break
                    low = line.lower()
                    if low.startswith(b"content-length:"):
                        try:
                            content_length = int(line.split(b":", 1)[1].strip())
                        except ValueError:
                            pass

                # Read body so we can extract TransportState immediately and avoid TCP RST
                body_chunks = []
                keep_body = notified and 0 < content_length <= 24576
                remaining = min(content_length, 32768)
                while remaining > 0:
                    chunk = conn.read(min(remaining, 2048))
                    if not chunk:
                        break
                    if keep_body:
                        body_chunks.append(chunk)
                    remaining -= len(chunk)

                conn.write(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")

                if keep_body and body_chunks:
                    try:
                        body_text = b"".join(body_chunks).decode("utf-8")
                        idx = body_text.find("TransportState val=")
                        if idx != -1:
                            snippet = body_text[idx + 19 : idx + 64]
                            if snippet.startswith("&quot;"):
                                end = snippet.find("&quot;", 6)
                                if end != -1:
                                    transport_state = snippet[6:end]
                            elif snippet.startswith('"'):
                                end = snippet.find('"', 1)
                                if end != -1:
                                    transport_state = snippet[1:end]
                    except Exception:
                        pass
            except Exception:
                pass
            finally:
                try:
                    conn.close()
                except Exception:
                    pass

        if notified:
            return {"transport_state": transport_state}
        return None

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except Exception:
                pass
            self.sock = None


def discover_devices(timeout=3):
    """Sends SSDP discovery packets and returns a list of SonosDevice objects."""
    SSDP_ADDR = "239.255.255.250"
    SSDP_PORT = 1900
    SSDP_MX = 2
    SSDP_ST = "urn:schemas-upnp-org:device:ZonePlayer:1"

    msg = (
        "M-SEARCH * HTTP/1.1\r\n"
        f"HOST: {SSDP_ADDR}:{SSDP_PORT}\r\n"
        'MAN: "ssdp:discover"\r\n'
        f"MX: {SSDP_MX}\r\n"
        f"ST: {SSDP_ST}\r\n"
        "\r\n"
    ).encode()

    found = {}  # ip -> port
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        try:
            s.bind(("0.0.0.0", 0))
        except Exception:
            pass

        for _ in range(3):
            s.sendto(msg, (SSDP_ADDR, SSDP_PORT))
            time.sleep(0.1)

        deadline = _ticks_add(_ticks_ms(), int(timeout * 1000))
        while True:
            rem_ms = _ticks_diff(deadline, _ticks_ms())
            if rem_ms <= 0:
                break
            s.settimeout(max(0.1, rem_ms / 1000.0))
            try:
                data, addr = s.recvfrom(1024)
            except OSError:
                break

            # Filter out non-Sonos UPnP responders (routers, TVs, Hue, etc.)
            lower = data.lower()
            if b"sonos" not in lower and b"zoneplayer" not in lower:
                continue

            ip = addr[0]
            port = 1400
            try:
                text = data.decode("utf-8")
                loc_match = re.search(r"(?i)location:\s*http://([^:/\r\n]+):(\d+)", text)
                if loc_match:
                    ip = loc_match.group(1)
                    port = int(loc_match.group(2))
            except Exception:
                pass
            found[ip] = port
    except Exception as e:
        print(f"Discovery Error: {e}")
    finally:
        try:
            s.close()
        except Exception:
            pass

    return [SonosDevice(ip, port=port) for ip, port in found.items()]
