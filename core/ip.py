import ipaddress

type IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
type IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network

__all__ = ("IPAddress", "IPNetwork", "normalize_ip")

# RFC 6052
_NAT64_WELL_KNOWN_NETWORK = ipaddress.IPv6Network("64:ff9b::/96")
_IPV4_TRANSLATED_NETWORK = ipaddress.IPv6Network("::ffff:0:0:0/96")


def normalize_ip(ip: IPAddress) -> IPAddress:
    if isinstance(ip, ipaddress.IPv4Address):
        return ip

    if ip.ipv4_mapped is not None:
        return ip.ipv4_mapped

    if ip in _NAT64_WELL_KNOWN_NETWORK or ip in _IPV4_TRANSLATED_NETWORK:
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)

    return ip
