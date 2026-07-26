package mac

import (
	"net"
	"strings"
	"testing"

	"mac-changer/internal/oui"
)

func TestValidate(t *testing.T) {
	cases := []struct {
		in string
		ok bool
	}{
		{"02:11:22:33:44:55", true},
		{"AA:BB:CC:DD:EE:FF", true},
		{"aa:bb:cc:dd:ee:ff", true},
		{"AA-BB-CC-DD-EE-FF", true},
		{"AABBCCDDEEFF", false}, // net.ParseMAC requires separators every 2 chars
		{"not-a-mac", false},
		{"", false},
		{"02:11:22:33:44", false},
		{"02:11:22:33:44:55:66", false}, // 8-byte EUI-64 rejected for our 6-byte use case
	}
	for _, c := range cases {
		err := Validate(c.in)
		if c.ok && err != nil {
			t.Errorf("Validate(%q) = %v, want nil", c.in, err)
		}
		if !c.ok && err == nil {
			t.Errorf("Validate(%q) = nil, want error", c.in)
		}
	}
}

func TestGenerateLocalLAMBit(t *testing.T) {
	for i := 0; i < 1000; i++ {
		got, err := Generate(ModeLocal, "", nil)
		if err != nil {
			t.Fatalf("Generate local: %v", err)
		}
		hw, err := net.ParseMAC(got)
		if err != nil {
			t.Fatalf("generated %q does not parse: %v", got, err)
		}
		if len(hw) != 6 {
			t.Fatalf("generated %q is not 6 bytes", got)
		}
		if hw[0]&0x01 != 0 {
			t.Errorf("local MAC %s: multicast bit set in first octet %02x", got, hw[0])
		}
		if hw[0]&0x02 == 0 {
			t.Errorf("local MAC %s: LAM bit not set in first octet %02x", got, hw[0])
		}
	}
}

func TestGenerateKeepOUI(t *testing.T) {
	current := "DE:AD:BE:EF:00:01"
	for i := 0; i < 100; i++ {
		got, err := Generate(ModeKeepOUI, current, nil)
		if err != nil {
			t.Fatalf("Generate keep-oui: %v", err)
		}
		if !strings.HasPrefix(strings.ToUpper(got), "DE:AD:BE:") {
			t.Errorf("keep-oui %s did not preserve prefix DE:AD:BE:", got)
		}
		if strings.EqualFold(got, current) {
			t.Errorf("keep-oui %s equals current; suffix should be randomized", got)
		}
	}
}

func TestGenerateRealistic(t *testing.T) {
	entries := []oui.Entry{
		{OUI: "AA:BB:CC", Vendor: "TestVendor1"},
		{OUI: "11:22:33", Vendor: "TestVendor2"},
	}
	for i := 0; i < 200; i++ {
		got, err := Generate(ModeRealistic, "", entries)
		if err != nil {
			t.Fatalf("Generate realistic: %v", err)
		}
		hw, err := net.ParseMAC(got)
		if err != nil {
			t.Fatalf("realistic %q does not parse: %v", got, err)
		}
		if len(hw) != 6 {
			t.Fatalf("realistic %q not 6 bytes", got)
		}
		if !strings.HasPrefix(got, "AA:BB:CC:") && !strings.HasPrefix(got, "11:22:33:") {
			t.Errorf("realistic %s did not use one of the supplied OUIs", got)
		}
	}
}

func TestGenerateRealisticEmptyEntries(t *testing.T) {
	if _, err := Generate(ModeRealistic, "", nil); err == nil {
		t.Error("Generate realistic with nil entries should error")
	}
	if _, err := Generate(ModeRealistic, "", []oui.Entry{}); err == nil {
		t.Error("Generate realistic with empty entries should error")
	}
}

func TestGenerateKeepOUIBadCurrent(t *testing.T) {
	if _, err := Generate(ModeKeepOUI, "garbage", nil); err == nil {
		t.Error("Generate keep-oui with garbage current should error")
	}
}

func TestGenerateUnknownMode(t *testing.T) {
	if _, err := Generate("bogus", "", nil); err == nil {
		t.Error("Generate with unknown mode should error")
	}
}

func TestStripSeparators(t *testing.T) {
	out, err := StripSeparators("AA:BB:CC:DD:EE:FF")
	if err != nil {
		t.Fatalf("StripSeparators: %v", err)
	}
	if out != "AABBCCDDEEFF" {
		t.Errorf("StripSeparators = %q, want AABBCCDDEEFF", out)
	}
	if _, err := StripSeparators("bad"); err == nil {
		t.Error("StripSeparators should reject invalid MAC")
	}
}
