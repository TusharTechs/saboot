---
id: RM-G4
title: LineOne ONT-G4 router — status lights and home fixes
kind: router manual
applies_to: LineOne ONT-G4
---
## §1 Status lights at a glance
The ONT-G4 has five lights on the front, left to right: POWER, PON, LOS, INTERNET, WLAN.
- POWER green steady: the router has power. Off: no power (check the adapter and the wall switch).
- PON green steady: the fibre link to LineOne is registered. PON blinking green for more than 2 minutes: the router is trying to register; usually the fibre is not delivering enough light.
- LOS off: normal. LOS red (steady or blinking): loss of signal, no light is reaching the router from the fibre.
- INTERNET green: the internet session is up. INTERNET off while PON is green: the line is fine but the internet session is not up (often a suspended account or a router that needs a restart).
- WLAN green or blinking green: Wi-Fi is on and passing traffic.

## §2 What a healthy router looks like
POWER green, PON green steady, LOS off, INTERNET green. If all four look like this and the customer still has no internet, the fault is not the fibre line: check the account status and the customer's Wi-Fi or device next.

## §3 LOS red: reseat the green patch cord
LOS red usually means the thin green fibre patch cord between the wall box and the router has come loose. Ask the customer to:
1. Hold the green connector on the back of the router (port marked "PON/FIBRE") and pull it straight out.
2. Push it straight back in until it clicks.
3. Do the same at the wall box end if it is easy to reach.
4. Wait 60 seconds. LOS should go off and PON should turn steady green.
Never ask the customer to look into the end of the fibre cable or the port (see SAFE-01 §1). Always re-check the line from the network after the fix; do not close the case on the customer's word alone.

## §4 Restarting the router
If PON is green but INTERNET stays off, or Wi-Fi is slow, a restart is safe: switch off at the wall for 10 seconds, switch on, wait 2 minutes. A restart does not fix LOS red.

## §5 When the router itself may be faulty
POWER off with a working adapter and socket, or lights that never come on after a restart, point to a faulty router. The router is replaced on a field visit (see SOP-02 §2).
