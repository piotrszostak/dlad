"""Podsumowanie ruchu z pliku pcap (zapis `pasta --pcap`): zapytania DNS i nowe połączenia.

Użycie: python3 -I polaczenia.py PLIK.pcap
"""

import ipaddress
import struct
import sys
from collections import Counter

ETHERTYPE_IPV4 = 0x0800
ETHERTYPE_IPV6 = 0x86DD
PROTOCOL_TCP = 6
PROTOCOL_UDP = 17
DNS_PORT = 53
DNS_TYPE_A = 1
DNS_TYPE_AAAA = 28


def main():
    dns_queries = Counter()
    connections = Counter()
    names_by_address = {}

    for frame in read_pcap_frames(sys.argv[1]):
        packet = parse_ip(frame)
        if packet is None:
            continue
        protocol, destination, payload = packet
        if protocol == PROTOCOL_UDP and len(payload) >= 8:
            source_port, destination_port = struct.unpack("!HH", payload[:4])
            dns = payload[8:]
            if destination_port == DNS_PORT:
                name = read_query_name(dns)
                if name:
                    dns_queries[name] += 1
            elif source_port == DNS_PORT:
                remember_answers(dns, names_by_address)
            else:
                connections[("UDP", destination, destination_port)] += 1
        elif protocol == PROTOCOL_TCP and len(payload) >= 14:
            destination_port = struct.unpack("!H", payload[2:4])[0]
            flags = payload[13]
            is_new_connection = flags & 0x02 and not flags & 0x10
            if is_new_connection:
                connections[("TCP", destination, destination_port)] += 1

    print("Zapytania DNS (nazwa: liczba):")
    for name, count in sorted(dns_queries.items()):
        print(f"  {name}: {count}")
    print("Nowe połączenia (adres:port – nazwa z DNS: liczba):")
    for (protocol, address, port), count in sorted(connections.items(), key=str):
        name = names_by_address.get(address, "BEZ NAZWY Z DNS")
        print(f"  {protocol} {address}:{port} – {name}: {count}")


def read_pcap_frames(path):
    with open(path, "rb") as pcap:
        header = pcap.read(24)
        byte_order = "<" if header[:4] == b"\xd4\xc3\xb2\xa1" else ">"
        while record := pcap.read(16):
            captured_length = struct.unpack(byte_order + "IIII", record)[2]
            yield pcap.read(captured_length)


def parse_ip(frame):
    """Zwraca (protokół, adres docelowy, dane za nagłówkiem IP) albo None."""
    if len(frame) < 14:
        return None
    ethertype = struct.unpack("!H", frame[12:14])[0]
    ip = frame[14:]
    if ethertype == ETHERTYPE_IPV4 and len(ip) >= 20:
        header_length = (ip[0] & 0x0F) * 4
        return ip[9], str(ipaddress.IPv4Address(ip[16:20])), ip[header_length:]
    if ethertype == ETHERTYPE_IPV6 and len(ip) >= 40:
        return ip[6], str(ipaddress.IPv6Address(ip[24:40])), ip[40:]
    return None


def read_query_name(dns):
    if len(dns) < 12:
        return None
    name, _ = read_name(dns, 12)
    return name


def remember_answers(dns, names_by_address):
    if len(dns) < 12:
        return
    question_count, answer_count = struct.unpack("!HH", dns[4:8])
    offset = 12
    asked_name = None
    for _ in range(question_count):
        asked_name, offset = read_name(dns, offset)
        offset += 4
    for _ in range(answer_count):
        answer_name, offset = read_name(dns, offset)
        # Adres przypisujemy nazwie, o którą pytano, a nie końcowi łańcucha CNAME.
        name = asked_name or answer_name
        if offset + 10 > len(dns):
            return
        record_type, _, _, data_length = struct.unpack("!HHIH", dns[offset : offset + 10])
        data = dns[offset + 10 : offset + 10 + data_length]
        offset += 10 + data_length
        if record_type == DNS_TYPE_A and data_length == 4:
            names_by_address[str(ipaddress.IPv4Address(data))] = name
        elif record_type == DNS_TYPE_AAAA and data_length == 16:
            names_by_address[str(ipaddress.IPv6Address(data))] = name


def read_name(dns, offset):
    """Czyta nazwę DNS (z kompresją wskaźnikami); zwraca (nazwa, offset za nazwą)."""
    labels = []
    end_offset = None
    for _ in range(128):
        if offset >= len(dns):
            break
        length = dns[offset]
        if length & 0xC0 == 0xC0:
            if offset + 1 >= len(dns):
                break
            if end_offset is None:
                end_offset = offset + 2
            offset = ((length & 0x3F) << 8) | dns[offset + 1]
            continue
        if length == 0:
            offset += 1
            break
        labels.append(dns[offset + 1 : offset + 1 + length].decode("ascii", "replace"))
        offset += 1 + length
    return ".".join(labels), end_offset if end_offset is not None else offset


if __name__ == "__main__":
    main()
