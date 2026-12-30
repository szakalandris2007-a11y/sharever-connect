#!/usr/bin/env bash
# Two simulated PCs ("host" runs the ARK-like server, "player" runs the LAN browser).
# MODE=lan : both on one home network.  MODE=nat : each behind its own NAT router on the "internet".
set -euo pipefail
NETD=${NETD:-/tmp/netd-linux}; HERE=$(cd "$(dirname "$0")" && pwd); MODE=${MODE:-lan}
W=$(mktemp -d); cleanup(){ kill $(jobs -p) 2>/dev/null || true; for n in host player rhost rplayer inet; do ip netns del $n 2>/dev/null || true; done; }; trap cleanup EXIT
for n in host player; do ip netns add $n; ip -n $n link set lo up; done
RELAY="--relay="
if [ "$MODE" = lan ]; then
  ip link add h0 netns host type veth peer name p0 netns player
  ip -n host addr add 192.168.7.149/24 dev h0; ip -n host link set h0 up
  ip -n player addr add 192.168.7.175/24 dev p0; ip -n player link set p0 up
  STUN=--no-stun; EP_HOST=""; EP_PLAYER=""
else
  # host LAN 192.0.2.0/24 -> rhost (public 203.0.113.1) ; player LAN 192.168.43.0/24 -> rplayer (198.51.100.1)
  for n in rhost rplayer inet; do ip netns add $n; ip -n $n link set lo up; done
  ip link add h0 netns host type veth peer name l0 netns rhost
  ip link add p0 netns player type veth peer name l0 netns rplayer
  ip link add w0 netns rhost type veth peer name a0 netns inet
  ip link add w0 netns rplayer type veth peer name b0 netns inet
  ip -n host addr add 192.0.2.149/24 dev h0; ip -n rhost addr add 192.0.2.1/24 dev l0
  ip -n player addr add 192.168.43.20/24 dev p0; ip -n rplayer addr add 192.168.43.1/24 dev l0
  ip -n rhost addr add 203.0.113.1/24 dev w0; ip -n inet addr add 203.0.113.254/24 dev a0
  ip -n rplayer addr add 198.51.100.1/24 dev w0; ip -n inet addr add 198.51.100.254/24 dev b0
  for spec in host:h0 player:p0 rhost:l0 rhost:w0 rplayer:l0 rplayer:w0 inet:a0 inet:b0; do ip -n ${spec%%:*} link set ${spec##*:} up; done
  ip -n host route add default via 192.0.2.1; ip -n player route add default via 192.168.43.1
  ip -n rhost route add default via 203.0.113.254; ip -n rplayer route add default via 198.51.100.254
  for r in rhost rplayer inet; do ip netns exec $r sysctl -qw net.ipv4.ip_forward=1; done
  for r in rhost rplayer; do
    ip netns exec $r iptables -t nat -A POSTROUTING -o w0 -j MASQUERADE
    # Like a real home router: unsolicited internet traffic to the router itself is dropped.
    ip netns exec $r iptables -A INPUT -i w0 -m conntrack --ctstate NEW -j DROP
    ip netns exec $r iptables -A FORWARD -i w0 -m conntrack --ctstate NEW -j DROP
  done
  if [ "$MODE" = symnat ]; then
    # Mobile-carrier style NAT on the player side: a new random port for every destination.
    ip netns exec rplayer iptables -t nat -R POSTROUTING 1 -o w0 -j MASQUERADE --random-fully
    ip netns exec inet $NETD relay --insecure-open --listen 203.0.113.254:3478 >$W/relay.log 2>&1 &
    RELAY="--relay 203.0.113.254:3478"; STUN=""; EP_HOST=""; EP_PLAYER=""
  else
    # No STUN server in the lab: tell each side its NAT's public address (what STUN would report).
    STUN=--no-stun; EP_HOST=203.0.113.1; EP_PLAYER=198.51.100.1
  fi
fi
NETMODE=${NETMODE:-lan}
run_netd(){ # ns name extra_public_ip [extra args]
  mkdir -p $W/$1; mkfifo $W/$1.in
  SHAREVER_NETWORK_HOME=$W/$1 SHAREVER_NETWORK_EXTRA_ENDPOINT=${3:+$3:51888} \
    ip netns exec $1 $NETD up --mode $NETMODE --name "$2" $STUN $RELAY ${@:4} <$W/$1.in >$W/$1.log 2>&1 &
  exec {fd}>$W/$1.in; eval "FD_$1=$fd"
}
code(){ for i in $(seq 300); do c=$(grep -m1 '^SHN1\.' $W/$1.log || true); [ -n "$c" ] && { echo "$c"; return; }; sleep .1; done; cat $W/$1.log; exit 1; }
if [ "$NETMODE" = mirror ]; then
  run_netd host "Host PC" "$EP_HOST" --share 7777,7778,27015; CH=$(code host)
  HOSTIP=$(grep -o 'network address [0-9.]*' $W/host.log | awk '{print $3}')
  run_netd player "Laptop" "$EP_PLAYER" --mirror $HOSTIP; CP=$(code player)
else
  run_netd host "Host PC" "$EP_HOST"; run_netd player "Laptop" "$EP_PLAYER"; CH=$(code host); CP=$(code player)
fi
printf '%s\n\n' "$CP" >&$FD_host; printf '%s\n\n' "$CH" >&$FD_player
for i in $(seq 250); do grep -q Connected $W/player.log && grep -q Connected $W/host.log && break; sleep .2; done
grep -h Connected $W/host.log $W/player.log || { echo "--- no handshake"; for r in rhost rplayer; do echo "== $r"; ip netns exec $r conntrack -L 2>/dev/null || cat /proc/net/nf_conntrack 2>/dev/null; done; tail -4 $W/host.log; exit 1; }
HOSTIP=$(grep -o 'network address [0-9.]*' $W/host.log | awk '{print $3}')
ip netns exec host $NETD test-server >$W/a2s.log 2>&1 &
sleep .5
echo "--- player: limited broadcast 255.255.255.255 (Steam LAN browser)"
if [ "$NETMODE" = mirror ]; then ip netns exec player $NETD probe; ip netns exec player $NETD probe --to 127.0.0.1; sleep 16; tail -2 $W/player.log; tail -2 $W/host.log; exit 0; fi
ip netns exec player python3 -I $HERE/lan_browser.py 255.255.255.255 sharever0
echo "--- player: directed broadcast 10.77.255.255"
ip netns exec player $NETD probe --to 10.77.255.255
echo "--- player: ping host over Sharever Network ($HOSTIP)"
ip netns exec player ping -c 3 -i .2 -W 1 $HOSTIP | tail -2
PLAYERIP=$(grep -o "network address [0-9.]*" $W/player.log | awk "{print \$3}")
echo "--- player: any LAN game"; ip netns exec host python3 -I $HERE/../lan-trial/any_game.py host $HOSTIP & sleep 1
ip netns exec player python3 -I $HERE/../lan-trial/any_game.py play $HOSTIP $PLAYERIP
sleep 16; echo "--- player status"; tail -3 $W/player.log
echo "--- player local API"; ip netns exec player curl -s --noproxy "*" http://127.0.0.1:47771/v1/status; echo; echo "--- browser-style request (must be refused)"; ip netns exec player curl -s --noproxy "*" -o /dev/null -w "%{http_code}\n" -H "Origin: https://evil.example" http://127.0.0.1:47771/v1/status
