package main

import (
	"encoding/base64"
	"errors"
	"strings"
)

// Secrets at rest: the netd private key (identity.json) and the API token (api-token) are kept with Windows
// DPAPI for the current user, as "dpapi:<base64>". Connect reads api-token the same way (sharever_network
// client.py, the same entropy). Elsewhere (tests on other systems) they stay as they were.
const dpapiPrefix = "dpapi:"

var (
	identityEntropy = []byte("Sharever Network netd identity v1")
	tokenEntropy    = []byte("Sharever Network netd api-token v1")
	errUnprotect    = errors.New("protected secret can't be opened")
)

// sealSecret returns what goes in the file for value.
func sealSecret(value string, entropy []byte) (string, error) {
	if !dpapiAvailable {
		return value, nil
	}
	b, err := dpapiProtect([]byte(value), entropy)
	if err != nil {
		return "", err
	}
	return dpapiPrefix + base64.StdEncoding.EncodeToString(b), nil
}

// openSecret returns the value kept in a file and whether it was stored in the clear (an older netd).
func openSecret(stored string, entropy []byte) (string, bool, error) {
	if !strings.HasPrefix(stored, dpapiPrefix) {
		return stored, true, nil
	}
	b, err := base64.StdEncoding.DecodeString(strings.TrimPrefix(stored, dpapiPrefix))
	if err != nil || !dpapiAvailable {
		return "", false, errUnprotect
	}
	out, err := dpapiUnprotect(b, entropy)
	if err != nil {
		return "", false, errUnprotect
	}
	return string(out), false, nil
}
