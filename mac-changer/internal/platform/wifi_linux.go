//go:build linux

package platform

// DetectWiFiInterface returns the wireless interface name on Linux if one can
// be guessed, otherwise "". Linux does not expose a single canonical "the Wi-Fi
// interface" identifier; we heuristically look for wlan0/wlp* in the caller.
// This stub keeps the API uniform; callers may pass an explicit -iface instead.
func DetectWiFiInterface() string { return "" }
