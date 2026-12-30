"""A stand-in for any LAN game, for two_machines.sh: ``host <ip>`` serves, ``play <host ip> <own ip>`` checks."""
import socket, struct, sys, threading, time

TCP, UDP, SMB, MC = 25565, (34197, 24642, 9999), 445, 4445


def host(ip):
    def tcp(port):
        s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("0.0.0.0", port)); s.listen()
        while True:
            c, _ = s.accept(); n = 0
            while b := c.recv(65536):
                n += len(b)
            c.sendall(str(n).encode()); c.close()

    def udp(port):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(("0.0.0.0", port))
        while True:
            d, a = s.recvfrom(2000); s.sendto(b"re:" + d, a)

    def multicast():
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(("", MC))
        s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, struct.pack("4s4s", socket.inet_aton("224.0.2.60"), socket.inet_aton(ip)))
        while True:
            d, a = s.recvfrom(2000); s.sendto(b"re:" + d, a)
    for f, a in [(tcp, (TCP,)), (tcp, (SMB,)), (multicast, ())] + [(udp, (p,)) for p in UDP]:
        threading.Thread(target=f, args=a, daemon=True).start()
    time.sleep(60)


def play(ip, me):
    bad = 0

    def check(name, good, detail=""):
        nonlocal bad
        bad += not good
        print("ok  " if good else "FAIL", name, detail, flush=True)
    t = time.time(); c = socket.create_connection((ip, TCP), 5); c.settimeout(30)
    c.sendall(b"x" * 20_000_000); c.shutdown(socket.SHUT_WR)
    check("TCP 20 MB", c.recv(50) == b"20000000", "%.1f s" % (time.time() - t))
    for name, dst, port in (("UDP", ip, 34197), ("broadcast", "255.255.255.255", 24642), ("subnet broadcast", "10.77.255.255", 9999), ("Minecraft LAN list", "224.0.2.60", MC)):
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); u.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        u.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(me))
        u.bind((me, 0)); u.settimeout(3)
        if dst == "255.255.255.255" and hasattr(socket, "SO_BINDTODEVICE"):
            u.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b"sharever0\0")
        u.sendto(b"hi", (dst, port))
        try:
            check(name, u.recvfrom(100)[0] == b"re:hi")
        except OSError as e:
            check(name, False, str(e))
    try:
        socket.create_connection((ip, SMB), 3); check("file sharing refused", False)
    except OSError:
        check("file sharing refused", True)
    sys.exit(bad)


host(sys.argv[2]) if sys.argv[1] == "host" else play(sys.argv[2], sys.argv[3])
