//go:build windows

package platform

// DetectWiFiInterface is not implemented on Windows. Wi-Fi adapter handling is
// performed by the netsh restart cycle. Returns an empty string.
func DetectWiFiInterface() string { return "" }
