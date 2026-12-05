#!/usr/bin/env bash
# "serve" mode end to end: two PCs behind NAT routers + Sharever Relay on the "internet".
# Each PC runs `sharever-netd serve`; the script plays Sharever Connect and sharever.app:
# it reads /v1/identity, then PUTs the session (peers) to each side, like announce/peers would.
# MODE=nat (port-preserving routers) | symnat (player behind mobile-style random NAT, needs the relay)
set -euo pipefail
NETD=${NETD:-/tmp/netd-linux}; MODE=${MODE:-nat}
W=$(mktemp -d); cleanup(){ kill $(jobs -p) 2>/dev/null || true; for n in host player rhost rplayer inet; do ip netns del $n 2>/dev/null || true; done; }; trap cleanup EXIT
for n in host player rhost rplayer inet; do ip netns add $n; ip -n $n link set lo up; done
ip link add h0 netns host type veth peer name l0 netns rhost
ip link add p0 netns player type veth peer name l0 netns rplayer
ip link add w0 netns rhost type veth peer name a0 netns inet
ip link add w0 netns rplayer type veth peer name b0 netns inet
ip -n host addr add 192.168.1.149/24 dev h0; ip -n rhost addr add 192.168.1.1/24 dev l0
ip -n player addr add 192.168.43.20/24 dev p0; ip -n rplayer addr add 192.168.43.1/24 dev l0
ip -n rhost addr add 203.0.113.1/24 dev w0; ip -n inet addr add 203.0.113.254/24 dev a0
ip -n rplayer addr add 198.51.100.1/24 dev w0; ip -n inet addr add 198.51.100.254/24 dev b0
for spec in host:h0 player:p0 rhost:l0 rhost:w0 rplayer:l0 rplayer:w0 inet:a0 inet:b0; do ip -n ${spec%%:*} link set ${spec##*:} up; done
ip -n host route add default via 192.168.1.1; ip -n player route add default via 192.168.43.1
ip -n rhost route add default via 203.0.113.254; ip -n rplayer route add default via 198.51.100.254
for r in rhost rplayer inet; do ip netns exec $r sysctl -qw net.ipv4.ip_forward=1; done
for r in rhost rplayer; do
  ip netns exec $r iptables -t nat -A POSTROUTING -o w0 -j MASQUERADE
  ip netns exec $r iptables -A INPUT -i w0 -m conntrack --ctstate NEW -j DROP
  ip netns exec $r iptables -A FORWARD -i w0 -m conntrack --ctstate NEW -j DROP
done
[ "$MODE" = symnat ] && ip netns exec rplayer iptables -t nat -R POSTROUTING 1 -o w0 -j MASQUERADE --random-fully
ip netns exec inet $NETD relay --listen 203.0.113.254:3478 >$W/relay.log 2>&1 &
for n in host player; do
  mkdir -p $W/$n
  SHAREVER_NETWORK_HOME=$W/$n ip netns exec $n $NETD serve --name "$n PC" --relay 203.0.113.254:3478 >$W/$n.log 2>&1 &
done
api(){ # ns method path [json]
  local tok; tok=$(cat $W/$1/api-token)
  ip netns exec $1 curl -s --noproxy "*" -X $2 -H "Authorization: Bearer $tok" ${4:+-H "Content-Type: application/json" -d "$4"} http://127.0.0.1:47771$3
}
for i in $(seq 50); do [ -f $W/host/api-token ] && [ -f $W/player/api-token ] && api host GET /v1/identity >/dev/null 2>&1 && api player GET /v1/identity >/dev/null 2>&1 && break; sleep .1; done
sleep 1.5 # first STUN answer through the tunnel socket
IH=$(api host GET /v1/identity); IP=$(api player GET /v1/identity)
echo "--- identities (what Connect would announce)"; echo "$IH"; echo "$IP"
peer(){ python3 -I -c 'import json,sys; i=json.loads(sys.argv[1]); print(json.dumps({"deviceId":sys.argv[2],"displayName":i["name"],"role":sys.argv[2],"publicKey":i["publicKey"],"endpoints":i["endpoints"],"ports":[7777,7778,27015] if sys.argv[2]=="host" else []}))' "$1" "$2"; }
PH=$(peer "$IH" host); PG=$(peer "$IP" guest)
W1=11111111-1111-1111-1111-111111111111
echo "--- PUT sessions"
api host PUT /v1/session "{\"worldId\":\"$W1\",\"role\":\"host\",\"ports\":[7777,7778,27015],\"peers\":[$PG]}" >/dev/null
api player PUT /v1/session "{\"worldId\":\"$W1\",\"role\":\"guest\",\"peers\":[$PH]}" >/dev/null
for i in $(seq 150); do grep -q Connected $W/player.log && grep -q Connected $W/host.log && break; sleep .2; done
grep -h Connected $W/host.log $W/player.log || { echo "--- no handshake"; cat $W/*.log; exit 1; }
ip netns exec host $NETD test-server >$W/a2s.log 2>&1 &
sleep .5
echo "--- player LAN browser (broadcast) and direct query to the mirror"
ip netns exec player $NETD probe; ip netns exec player $NETD probe --to 127.0.0.1
echo "--- re-PUT the same session (must keep the link)"
api player PUT /v1/session "{\"worldId\":\"$W1\",\"role\":\"guest\",\"peers\":[$PH]}" | python3 -I -c 'import json,sys; s=json.load(sys.stdin); print([(m["name"],m["state"]) for m in s["members"]])'
sleep 22
echo "--- player status after ~25 s"; api player GET /v1/status; echo
echo "--- auth checks: no token / browser origin"
ip netns exec player curl -s --noproxy "*" -o /dev/null -w "%{http_code} " http://127.0.0.1:47771/v1/identity
ip netns exec player curl -s --noproxy "*" -o /dev/null -w "%{http_code}\n" -H "Origin: https://evil.example" http://127.0.0.1:47771/v1/status
echo "--- DELETE session on player: mirror ports must be free again"
api player DELETE /v1/session; echo
sleep .3
ip netns exec player python3 -I -c 'import socket; s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); s.bind(("0.0.0.0",27015)); print("port 27015 free")'
api player GET /v1/status | python3 -I -c 'import json,sys; s=json.load(sys.stdin); print("session:", s.get("session"), "members:", len(s["members"]))'
