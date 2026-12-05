"""Sends the Steam LAN browser query as a broadcast and prints every server that answers."""
import socket, sys, time
target, device = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else None)
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
if device:
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, device.encode())
s.settimeout(1.0)
found = []
for _ in range(5):
    for port in range(27015, 27021):
        s.sendto(b"\xff\xff\xff\xffTSource Engine Query\x00", (target, port))
    try:
        while True:
            data, addr = s.recvfrom(2048)
            name = data[6:].split(b"\x00")[0].decode()
            found.append((addr, name))
    except socket.timeout:
        pass
    if found:
        break
for addr, name in found:
    print(f"FOUND {name} at {addr[0]}:{addr[1]}")
sys.exit(0 if found else 1)
