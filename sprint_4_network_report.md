# Sprint 4 – Network Verification Report
**Project:** Penalty Shootout (CS457)
**Author:** Luke Lowther (LL)
**Date:** 12/01/2026
**Game Server FQDN:** `server.lowther.edu` → `192.168.20.100`

---

## 1. Topology Overview

![CML Topology](sprint_4_topology.png)

A single Cisco IOSv router (`LL-R1`) connects three directly attached subnets. Because every subnet terminates on R1, all three appear as **Connected (C)** routes and no static routing is required. R1 also acts as the DHCP server for both clients and the authoritative DNS server for `server.lowther.edu`.

| Node | Role | Interface | Address | Assignment |
|---|---|---|---|---|
| `LL-R1` | Gateway / DHCP / DNS | Gi0/1 | 192.168.10.1/24 | Static (Subnet A gateway) |
| | | Gi0/2 | 192.168.11.1/24 | Static (Subnet B gateway) |
| | | Gi0/3 | 192.168.20.1/24 | Static (Subnet C gateway) |
| | | Gi0/0 | DHCP from ext-conn | NAT outside (see §7) |
| `LL-Client1` | Game client | eth0 | 192.168.10.2/24 | DHCP (`CLIENT1_POOL`) |
| `LL-Client2` | Game client | eth0 | 192.168.11.2/24 | DHCP (`CLIENT2_POOL`) |
| `LL-Server` | Game server | eth0 | 192.168.20.100/24 | Static, default via 192.168.20.1 |
| `ext-conn-0` | External connector (NAT) | port | — | Connected to R1 Gi0/0 |

**Deliverable files in this repository:**
- `sprint_4_topology.yaml` – CML topology export (includes the full R1 running-config and the server boot configuration)
- `sprint_4_dns_lookup.pcap` – DNS capture from the LL-Client1 ↔ LL-R1 link
- `sprint_4_topology.png`, `sprint_4_annotated.png` – screenshots used in this report

---

## 2. Router R1 Configuration Summary

The relevant parts of R1's configuration (taken from the running-config included in `sprint_4_topology.yaml`):

```
hostname LL-R1
!
ip dhcp excluded-address 192.168.10.1
ip dhcp excluded-address 192.168.11.1
!
ip dhcp pool CLIENT1_POOL
 network 192.168.10.0 255.255.255.0
 default-router 192.168.10.1
 dns-server 192.168.10.1
!
ip dhcp pool CLIENT2_POOL
 network 192.168.11.0 255.255.255.0
 default-router 192.168.11.1
 dns-server 192.168.11.1
!
ip host server.lowther.edu 192.168.20.100
!
interface GigabitEthernet0/0
 ip address dhcp
 ip nat outside
!
interface GigabitEthernet0/1
 ip address 192.168.10.1 255.255.255.0
 ip nat inside
!
interface GigabitEthernet0/2
 ip address 192.168.11.1 255.255.255.0
 ip nat inside
!
interface GigabitEthernet0/3
 ip address 192.168.20.1 255.255.255.0
 ip nat inside
!
ip dns server
ip nat inside source list 1 interface GigabitEthernet0/0 overload
!
access-list 1 permit 192.168.10.0 0.0.0.255
access-list 1 permit 192.168.11.0 0.0.0.255
access-list 1 permit 192.168.20.0 0.0.0.255
```

> **Note:** `ip routing` and `ip domain lookup` were both entered during configuration but do not appear in the saved running-config. Both are **enabled by default** in Cisco IOS, and IOS hides default settings from `show running-config`. Routing between subnets is shown working by the connected routes in §3.2 and the cross-subnet pings in §5.

### Game Server static configuration (LL-Server)
The server's static addressing is stored in its CML boot configuration (`node.cfg`, included in the YAML export) so it is applied every time the node starts:

```
ip addr add 192.168.20.100/24 dev eth0
ip link set eth0 up
ip route add default via 192.168.20.1
echo "nameserver 192.168.20.1" | tee /etc/resolv.conf
```

---

## 3. Router CLI Verification

### 3.1 `show ip interface brief`
```
LL-R1>show ip interface brief
Interface                  IP-Address      OK? Method Status                Protocol
GigabitEthernet0/0         unassigned      YES NVRAM  down                  down
GigabitEthernet0/1         192.168.10.1    YES NVRAM  up                    up
GigabitEthernet0/2         192.168.11.1    YES NVRAM  up                    up
GigabitEthernet0/3         192.168.20.1    YES NVRAM  up                    up
NVI0                       unassigned      YES unset  up                    up
```
All three LAN interfaces (Gi0/1–Gi0/3) are **up/up** with the correct addresses. `NVI0` is the NAT Virtual Interface that IOS creates automatically when NAT is configured. Gi0/0 (the external connector link) is discussed in §7.

### 3.2 `show ip route`
```
LL-R1>show ip route
Codes: L - local, C - connected, S - static, R - RIP, M - mobile, B - BGP
       ...

Gateway of last resort is not set

      192.168.10.0/24 is variably subnetted, 2 subnets, 2 masks
C        192.168.10.0/24 is directly connected, GigabitEthernet0/1
L        192.168.10.1/32 is directly connected, GigabitEthernet0/1
      192.168.11.0/24 is variably subnetted, 2 subnets, 2 masks
C        192.168.11.0/24 is directly connected, GigabitEthernet0/2
L        192.168.11.1/32 is directly connected, GigabitEthernet0/2
      192.168.20.0/24 is variably subnetted, 2 subnets, 2 masks
C        192.168.20.0/24 is directly connected, GigabitEthernet0/3
L        192.168.20.1/32 is directly connected, GigabitEthernet0/3
```
All three subnets are installed as **Connected (C)** routes, plus a **Local (L)** /32 route for each of R1's own interface addresses. No static routes are needed.

### 3.3 `show ip dhcp binding`
```
LL-R1>show ip dhcp binding
Bindings from all pools not associated with VRF:
IP address          Client-ID/              Lease expiration        Type
                    Hardware address/
                    User name
192.168.10.2        0152.5400.6f79.7f       Dec 03 2026 12:16 AM    Automatic
192.168.11.2        0152.5400.026b.66       Dec 03 2026 12:17 AM    Automatic
```
Both clients hold active dynamic leases from separate pools:
- **LL-Client1** → `192.168.10.2` from `CLIENT1_POOL` (MAC `52:54:00:6f:79:7f`, which matches the source MAC in the DNS capture, §6)
- **LL-Client2** → `192.168.11.2` from `CLIENT2_POOL`

Because the `.1` gateway addresses are excluded, each client receives `.2`, the first free address in its pool.

---

## 4. DNS Resolution (`nslookup`)

### LL-Client1
```
LL-Client1:~# nslookup -type=A server.lowther.edu
Server:         192.168.10.1
Address:        192.168.10.1:53

Non-authoritative answer:
Name:   server.lowther.edu
Address: 192.168.20.100
```

### LL-Client2
```
LL_Client2:~# nslookup -type=A server.lowther.edu
Server:         192.168.11.1
Address:        192.168.11.1:53

Non-authoritative answer:
Name:   server.lowther.edu
Address: 192.168.20.100
```

Each client sends its query to **its own gateway** (192.168.10.1 and 192.168.11.1), which it learned from DHCP Option 6. R1 answers with `192.168.20.100` from its `ip host` entry. The "Non-authoritative answer" label is normal for Cisco IOS: the router serves `ip host` entries from its local host table and does not set the Authoritative Answer flag in its replies.

> The prompt `LL_Client2` (underscore) was the node's original Linux hostname. It was later changed to `LL-Client2` in the node configuration so that it matches the CML node label. The CML node name was `LL-Client2` throughout.

---

## 5. Cross-Subnet Connectivity (`ping`)

### LL-Client1 (192.168.10.0/24) → LL-Server (192.168.20.0/24)
```
LL-Client1:~# ping -4 -c 4 192.168.20.100
PING 192.168.20.100 (192.168.20.100): 56 data bytes
64 bytes from 192.168.20.100: seq=0 ttl=63 time=12.956 ms
64 bytes from 192.168.20.100: seq=1 ttl=63 time=2.567 ms
64 bytes from 192.168.20.100: seq=2 ttl=63 time=5.363 ms
64 bytes from 192.168.20.100: seq=3 ttl=63 time=2.349 ms

--- 192.168.20.100 ping statistics ---
4 packets transmitted, 4 packets received, 0% packet loss
round-trip min/avg/max = 2.349/5.808/12.956 ms
```

### LL-Client2 (192.168.11.0/24) → LL-Server (192.168.20.0/24)
```
LL_Client2:~# ping -4 -c 4 192.168.20.100
PING 192.168.20.100 (192.168.20.100): 56 data bytes
64 bytes from 192.168.20.100: seq=0 ttl=63 time=13.731 ms
64 bytes from 192.168.20.100: seq=1 ttl=63 time=4.159 ms
64 bytes from 192.168.20.100: seq=2 ttl=63 time=3.999 ms
64 bytes from 192.168.20.100: seq=3 ttl=63 time=8.154 ms

--- 192.168.20.100 ping statistics ---
4 packets transmitted, 4 packets received, 0% packet loss
round-trip min/avg/max = 3.999/7.510/13.731 ms
```

Both clients reach the Game Server with **0% packet loss**. The reply **TTL of 63** (Alpine's default of 64, minus 1) shows that each reply crossed exactly one routed hop (R1). This confirms that R1 routes between subnets and that the server's default route back to 192.168.20.1 works.

---

## 6. Wireshark DNS Capture (`sprint_4_dns_lookup.pcap`)

The capture was taken on the **LL-Client1 ↔ LL-R1 (Gi0/1)** link while `nslookup -type=A server.lowther.edu` ran on LL-Client1.

![Annotated Wireshark DNS capture](sprint_4_annotated.png)

| No. | Time (s) | Source | Destination | Protocol | Ports | Info |
|---|---|---|---|---|---|---|
| 1 | 0.000000 | 192.168.10.2 | 192.168.10.1 | DNS | 34096 → **53** (UDP) | Standard query 0x6bb1 **A server.lowther.edu** |
| 2 | 0.015569 | 192.168.10.1 | 192.168.10.2 | DNS | **53** → 34096 (UDP) | Standard query response 0x6bb1 A server.lowther.edu **A 192.168.20.100** |

**Annotations:**
- **Packet 1 – DNS Standard Query:** LL-Client1 (`192.168.10.2`) sends a UDP datagram to R1's Gi0/1 address (`192.168.10.1`) on **destination port 53**, asking for the **A (IPv4) record** of `server.lowther.edu`. Flags `0x0120` show a standard query with recursion desired. The DNS section lists 1 question and 0 answers.
- **Packet 2 – DNS Standard Response:** R1 replies from **source port 53** back to the client's ephemeral port 34096. The **Transaction ID `0x6bb1`** matches the query, which pairs the two packets (Wireshark links them with `[Response In: 2]`). The Answer section holds one A record: **`server.lowther.edu → 192.168.20.100`**.
- The full exchange took about **15.6 ms**.

The capture also contains one non-DNS frame: an Ethernet LOOP keepalive that R1's Gi0/1 sends periodically. It is hidden by the `dns` display filter.

---

## 7. External Connector / NAT (Section 2.5)

The External Connector (`ext-conn-0`, NAT mode) was added and wired to R1 Gi0/0, and the full NAT configuration from §2.5 was applied. It appears in §2 and in the exported YAML: Gi0/0 `ip address dhcp` + `ip nat outside`, Gi0/1–0/3 `ip nat inside`, ACL 1, and PAT overload.

However, **Gi0/0 never reached a link-up state**:

```
LL-R1#show interfaces g0/0
GigabitEthernet0/0 is down, line protocol is down
  Hardware is iGbE, address is 5254.0023.0cde (bia 5254.0023.0cde)
  Internet address will be negotiated using DHCP
  ...
  Last input never, output never, output hang never
  ...
     0 packets input, 0 bytes, 0 no buffer
```

The interface is administratively enabled (it is not "administratively down") and is configured for DHCP, but R1 has **never received a frame** on it. The following troubleshooting steps were tried:
1. Confirmed that the ext-conn node was started and in NAT mode, and that the link was started and attached to Gi0/0
2. Ran `shutdown` / `no shutdown` on Gi0/0 to trigger DHCP again
3. Restarted R1 after saving the config to NVRAM
4. Wiped, deleted and re-added the External Connector, and redrew its link to Gi0/0

Because the problem persists at Layer 1 with a correct router configuration, it appears to be a limitation of the CML host's external connector, which is outside the lab topology. **None of the graded requirements depend on this link.** Routing, DHCP, DNS and cross-subnet connectivity all operate entirely within the three internal subnets, as shown in §3–§6.

---

## 8. Acceptance Criteria Checklist

| Requirement | Status | Evidence |
|---|---|---|
| Single router R1 connects Subnets A, B, C | ✅ | §3.1, §3.2 |
| R1 issues IP, gateway, and DNS via separate DHCP pools | ✅ | §2, §3.3, §4 |
| Server has static 192.168.20.100/24 with default via 192.168.20.1 | ✅ | §2, §5 (TTL 63 replies) |
| DNS resolves `server.lowther.edu` → 192.168.20.100 on both clients | ✅ | §4, §6 |
| Both clients ping the server with 0% loss | ✅ | §5 |
| Deliverables committed (`.yaml`, `.pcap`, report) | ✅ | Repository root |
