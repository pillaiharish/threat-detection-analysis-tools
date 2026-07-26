package iface

import "testing"

func TestIsVirtual(t *testing.T) {
	cases := map[string]bool{
		"docker0":  true,
		"veth123":  true,
		"virbr0":   true,
		"br-abc":   true,
		"br0":      true,
		"utun0":    true,
		"anpi0":    true,
		"awdl0":    true,
		"en0":      false,
		"eth0":     false,
		"wlan0":    false,
		"Ethernet": false,
		"bridge0":  true,
		"lo0":      false, // loopback handled separately, not via name
	}
	for in, want := range cases {
		if got := isVirtual(in); got != want {
			t.Errorf("isVirtual(%q) = %v, want %v", in, got, want)
		}
	}
}

func TestUsableRejectsNonEUI48(t *testing.T) {
	// 20-byte InfiniBand-form hardware address is not a usable EUI-48.
	ib := Info{Name: "ib0", HardwareAddr: "00:00:00:00:fe:80:00:00:00:00:00:00:00:00:00:00:00:00:00:01", Up: true}
	if usable(ib, true) {
		t.Error("usable should reject a 20-byte (InfiniBand) hardware address")
	}
	eth := Info{Name: "eth0", HardwareAddr: "aa:bb:cc:dd:ee:ff", Up: true}
	if !usable(eth, true) {
		t.Error("usable should accept a 6-byte EUI-48")
	}
	if !usable(eth, false) {
		t.Error("usable should accept eth0 even with allowVirtual=false")
	}
	docker := Info{Name: "docker0", HardwareAddr: "02:42:00:00:00:01", Up: true}
	if !usable(docker, true) {
		t.Error("usable should accept docker0 when allowVirtual=true")
	}
	if usable(docker, false) {
		t.Error("usable should reject docker0 when allowVirtual=false")
	}
	down := Info{Name: "eth0", HardwareAddr: "aa:bb:cc:dd:ee:ff", Up: false}
	if usable(down, true) {
		t.Error("usable should reject a down interface")
	}
	lo := Info{Name: "lo0", HardwareAddr: "", Up: true, Loopback: true}
	if usable(lo, true) {
		t.Error("usable should reject loopback")
	}
}
