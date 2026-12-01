import network

wlan = network.WLAN(network.STA_IF)
wlan.active(True)
networks = wlan.scan()
print("找到", len(networks), "個 Wi-Fi")

for ssid, bssid, channel, rssi, security, hidden in networks:
    print("SSID:", ssid.decode())
    print("RSSI:", rssi, "dBm")
    print("Channel:", channel, "Security:", security)
    print("BSSID:", ":".join("%02X" % b for b in bssid))
    print()
