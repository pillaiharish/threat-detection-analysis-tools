package oui

import (
	"os"
	"testing"
)

func TestRandomOUI(t *testing.T) {
	entries := []Entry{
		{OUI: "AA:BB:CC", Vendor: "V1"},
		{OUI: "DD:EE:FF", Vendor: "V2"},
	}
	seen := map[string]bool{}
	for i := 0; i < 100; i++ {
		e, err := RandomOUI(entries)
		if err != nil {
			t.Fatalf("RandomOUI: %v", err)
		}
		if e.OUI != "AA:BB:CC" && e.OUI != "DD:EE:FF" {
			t.Errorf("RandomOUI returned unexpected %s", e.OUI)
		}
		seen[e.OUI] = true
	}
	// Both should appear at least once in 100 draws (probabilistic but safe).
	if len(seen) != 2 {
		t.Errorf("RandomOUI did not cover both entries, seen=%v", seen)
	}
}

func TestRandomOUIEmpty(t *testing.T) {
	if _, err := RandomOUI(nil); err == nil {
		t.Error("RandomOUI(nil) should error")
	}
	if _, err := RandomOUI([]Entry{}); err == nil {
		t.Error("RandomOUI([]) should error")
	}
}

func TestParseFileMalformed(t *testing.T) {
	tmp := t.TempDir() + "/bad.txt"
	if err := writeFile(tmp, "not an oui file\nno hex here\n"); err != nil {
		t.Fatalf("write tmp: %v", err)
	}
	if _, err := parseFile(tmp); err == nil {
		t.Error("parseFile on malformed input should error")
	}
}

func TestParseFileValid(t *testing.T) {
	tmp := t.TempDir() + "/oui.txt"
	body := "header line\n" +
		"286FB9     (base 16) \t\tNokia Shanghai Bell Co., Ltd.\n" +
		"ignored line\n" +
		"38E2CA     (base 16) \t\tKatun Corporation\n"
	if err := writeFile(tmp, body); err != nil {
		t.Fatalf("write tmp: %v", err)
	}
	entries, err := parseFile(tmp)
	if err != nil {
		t.Fatalf("parseFile: %v", err)
	}
	if len(entries) != 2 {
		t.Fatalf("expected 2 entries, got %d", len(entries))
	}
	if entries[0].OUI != "28:6F:B9" {
		t.Errorf("entry 0 OUI = %s, want 28:6F:B9", entries[0].OUI)
	}
	if entries[0].Vendor != "Nokia Shanghai Bell Co., Ltd." {
		t.Errorf("entry 0 vendor = %q", entries[0].Vendor)
	}
	if entries[1].OUI != "38:E2:CA" {
		t.Errorf("entry 1 OUI = %s, want 38:E2:CA", entries[1].OUI)
	}
}

func writeFile(path, content string) error {
	return os.WriteFile(path, []byte(content), 0o644)
}
