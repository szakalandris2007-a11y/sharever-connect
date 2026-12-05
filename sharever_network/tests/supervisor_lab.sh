#!/usr/bin/env bash
# Connect-level end to end: NetworkSupervisor (Python) + real sharever-netd + a fake sharever.app,
# two PCs behind NAT routers, Sharever Relay on the "internet". MODE=nat | symnat
# AUTH=1: the relay requires tickets and the fake site mints them (AUTH=nosite: relay locked, site gives none).
set -euo pipefail
NETD=${NETD:-/tmp/netd-linux}; MODE=${MODE:-nat}; PYROOT=${PYROOT:?path whose sharever_network/ is this folder}
HERE=$(cd "$(dirname "$0")" && pwd)
W=$(mktemp -d); cleanup(){ kill $(jobs -p) 2>/dev/null || true; for n in host player rhost rplayer inet; do ip netns del $n 2>/dev/null || true; done; }; trap cleanup EXIT; echo "LABDIR $W"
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
AUTH=${AUTH:-}; RELAY_ARGS=""; SITE_KEY=""
if [ -n "$AUTH" ]; then
  head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' >$W/relay.key; RELAY_ARGS="--auth-key-file $W/relay.key"
  [ "$AUTH" = nosite ] || SITE_KEY=$(cat $W/relay.key)
fi
ip netns exec inet $NETD relay --listen 203.0.113.254:3478 $RELAY_ARGS >$W/relay.log 2>&1 &
ip netns exec inet env RELAY_KEY=$SITE_KEY python3 -I $HERE/py/fake_site.py 203.0.113.254 8080 >$W/site.log 2>&1 &
sleep .5
drive(){ # ns device role
  mkfifo $W/$1.in
  ip netns exec $1 env PYTHONPATH=$PYROOT python3 $HERE/py/drive.py $NETD $W/$1 "$2" $3 203.0.113.254:3478 http://203.0.113.254:8080 <$W/$1.in >>$W/$1.out 2>$W/$1.err &
  exec {fd}>$W/$1.in; eval "FD_$1=$fd"
}
drive host dev-laptop host; drive player dev-pc guest
st(){ local fd=FD_$1; : >$W/$1.out; echo status >&${!fd}; for i in $(seq 50); do [ -s $W/$1.out ] && break; sleep .1; done; tr -d "\\000" <$W/$1.out; }
for i in $(seq 60); do st player | grep -q '"state": "connected"' && st host | grep -q '"state": "connected"' && break; sleep .5; done
echo "--- after $((i/2)) s"
if [ "$AUTH" = nosite ]; then
  echo "relay log: $(head -1 $W/relay.log)"
  st player | python3 -I -c 'import json,sys; s=json.load(sys.stdin); print("player relayRegistered", s.get("relayRegistered", False), "relayRejected", s.get("relayRejected", False), [(m["name"], m["state"]) for m in s["members"]])'
  exit 0
fi
for n in host player; do st $n | python3 -I -c 'import json,sys; s=json.load(sys.stdin); print(sys.argv[1], s["supervisor"]["state"], [(m["name"], m["state"], m.get("path")) for m in s["members"]], (s.get("session") or {}).get("gameTraffic"))' $n; done
ip netns exec host $NETD test-server >$W/a2s.log 2>&1 &
sleep .5
echo "--- player LAN list"; ip netns exec player $NETD probe
echo "--- host handover transfer: a 24 MB snapshot from the host PC to the player PC"
W1=11111111-1111-1111-1111-111111111111
head -c 25165824 /dev/urandom >$W/snapshot.zip; SHA=$(sha256sum $W/snapshot.zip | cut -c1-64)
: >$W/host.out; echo "offer $W1 $W/snapshot.zip" >&$FD_host; sleep 2; tr -d "\000" <$W/host.out
mkdir -p $W/incoming; echo "fetch $W1 dev-laptop $SHA 25165824 $W/incoming" >&$FD_player
T0=$(date +%s)
for i in $(seq 240); do [ -f $W/incoming/$SHA ] && break; sleep .5; done
if [ -f $W/incoming/$SHA ] && [ "$(sha256sum $W/incoming/$SHA | cut -c1-64)" = "$SHA" ]; then echo "received and verified in $(( $(date +%s) - T0 )) s"; else echo "TRANSFER FAILED"; st player | python3 -I -c 'import json,sys; print(json.load(sys.stdin).get("transfers"))'; fi
echo "--- kill netd on the player (crash): supervisor must restart it and reconnect"
pkill -f "netd-linux serve.*dev-pc" || true
for i in $(seq 60); do st player | grep -q '"state": "connected"' && break; sleep .5; done
st player | python3 -I -c 'import json,sys; s=json.load(sys.stdin); print("player", s["supervisor"]["state"], "restarts", s["supervisor"]["restarts"], [(m["name"], m["state"]) for m in s["members"]])'
ip netns exec player $NETD probe | tail -1
echo "--- host the laptop world AND visit a world the player PC hosts, at the same time"
W2=22222222-2222-2222-2222-222222222222
ip netns exec player $NETD test-server --port 27017 --name "Player World" >$W/a2s2.log 2>&1 &
echo "host $W2 27017" >&$FD_player; echo "visit $W2 27018=27017" >&$FD_host
for i in $(seq 60); do ip netns exec host $NETD probe 2>/dev/null | grep -q "Player World" && break; sleep .5; done
echo "host PC LAN list (own world + friend's world):"; ip netns exec host $NETD probe | grep FOUND | sort -u
st host | python3 -I -c 'import json,sys; s=json.load(sys.stdin); print("host sessions", [(x["worldId"][:8], x["role"], x["gameTraffic"]) for x in s["sessions"]])'
echo "leave $W2" >&$FD_host; sleep 1
st host | python3 -I -c 'import json,sys; s=json.load(sys.stdin); print("host sessions after leaving the visit", [(x["worldId"][:8], x["role"]) for x in s["sessions"]], [(m["name"], m["state"]) for m in s["members"]])'
ip netns exec player $NETD probe --to 127.0.0.1 | grep FOUND | head -1
echo "--- player leaves: host must drop the friend"
echo stop >&$FD_player; sleep 1; tail -1 $W/player.out
for i in $(seq 40); do st host | python3 -I -c 'import json,sys; sys.exit(0 if not json.load(sys.stdin)["members"] else 1)' && break; sleep .5; done
st host | python3 -I -c 'import json,sys; s=json.load(sys.stdin); print("host members after leave:", len(s["members"]))'
pgrep -f "netd-linux serve.*dev-pc" >/dev/null && echo "player netd STILL RUNNING" || echo "player netd stopped"
echo quit >&$FD_host; sleep 3; tail -1 $W/host.out
pgrep -af "netd-linux serve.*dev-laptop" && echo "host netd STILL RUNNING" || echo "host netd stopped"
