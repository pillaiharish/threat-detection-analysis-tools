package iface

import (
	"testing"
)

func TestListNonEmpty(t *testing.T) {
	all, err := List()
	if err != nil {
		t.Fatalf("List: %v", err)
	}
	if len(all) == 0 {
		t.Fatal("List returned no interfaces")
	}
}

func TestListThenFind(t *testing.T) {
	all, err := List()
	if err != nil {
		t.Fatalf("List: %v", err)
	}
	var firstNonLoop Info
	found := false
	for _, i := range all {
		if !i.Loopback {
			firstNonLoop = i
			found = true
			break
		}
	}
	if !found {
		t.Skip("no non-loopback interface on this host")
	}
	got, err := Find(firstNonLoop.Name)
	if err != nil {
		t.Fatalf("Find(%s): %v", firstNonLoop.Name, err)
	}
	if got.Name != firstNonLoop.Name {
		t.Errorf("Find returned %s, want %s", got.Name, firstNonLoop.Name)
	}
}

func TestFindCaseInsensitive(t *testing.T) {
	all, err := List()
	if err != nil {
		t.Fatalf("List: %v", err)
	}
	if len(all) == 0 {
		t.Skip("no interfaces")
	}
	name := all[0].Name
	if _, err := Find(swapCase(name)); err != nil {
		t.Errorf("Find case-insensitive on %s: %v", name, err)
	}
}

func TestFindMissing(t *testing.T) {
	if _, err := Find("definitely-no-such-iface-zzz"); err == nil {
		t.Error("Find should error on missing interface")
	}
}

func swapCase(s string) string {
	b := []byte(s)
	for i := range b {
		switch {
		case b[i] >= 'a' && b[i] <= 'z':
			b[i] -= 32
		case b[i] >= 'A' && b[i] <= 'Z':
			b[i] += 32
		}
	}
	return string(b)
}
