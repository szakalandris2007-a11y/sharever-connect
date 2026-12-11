//go:build !windows

package main

import "errors"

const dpapiAvailable = false

func dpapiProtect(data, entropy []byte) ([]byte, error)   { return nil, errors.New("no DPAPI") }
func dpapiUnprotect(data, entropy []byte) ([]byte, error) { return nil, errors.New("no DPAPI") }
