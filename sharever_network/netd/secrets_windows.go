//go:build windows

package main

import (
	"unsafe"

	"golang.org/x/sys/windows"
)

const dpapiAvailable = true

func blob(b []byte) *windows.DataBlob {
	if len(b) == 0 {
		return &windows.DataBlob{}
	}
	return &windows.DataBlob{Size: uint32(len(b)), Data: &b[0]}
}

func dpapiCall(protect bool, data, entropy []byte) ([]byte, error) {
	var out windows.DataBlob
	var err error
	const uiForbidden = 0x1 // CRYPTPROTECT_UI_FORBIDDEN: never a prompt; current-user scope
	if protect {
		err = windows.CryptProtectData(blob(data), nil, blob(entropy), 0, nil, uiForbidden, &out)
	} else {
		err = windows.CryptUnprotectData(blob(data), nil, blob(entropy), 0, nil, uiForbidden, &out)
	}
	if err != nil {
		return nil, err
	}
	defer windows.LocalFree(windows.Handle(unsafe.Pointer(out.Data)))
	result := make([]byte, out.Size)
	copy(result, unsafe.Slice(out.Data, out.Size))
	return result, nil
}

func dpapiProtect(data, entropy []byte) ([]byte, error)   { return dpapiCall(true, data, entropy) }
func dpapiUnprotect(data, entropy []byte) ([]byte, error) { return dpapiCall(false, data, entropy) }
