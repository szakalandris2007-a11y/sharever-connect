package main

import (
	"testing"
	"time"
)

func TestDoorWatch(t *testing.T) {
	seg := func(src, dst uint16, flags byte) []byte {
		p := make([]byte, 40)
		p[0], p[9] = 0x45, 6
		p[20], p[21], p[22], p[23], p[33] = byte(src>>8), byte(src), byte(dst>>8), byte(dst), flags
		return p
	}
	var d doorWatch
	for _, port := range []uint16{1000, 2000, 3000} {
		d.asked(seg(50000, port, 0x02))
	}
	d.answered(seg(1000, 50000, 0x12))
	d.answered(seg(2000, 50000, 0x14))
	d.answered(seg(3000, 50000, 0x02)) // a connection of our own is no answer
	if got := d.silent(); len(got) != 0 {
		t.Error("too early:", got)
	}
	d.waiting[3000] = time.Now().Add(-time.Minute)
	if got := d.silent(); len(got) != 1 || got[0] != 3000 {
		t.Error(got)
	}
	if got := d.silent(); len(got) != 0 {
		t.Error("said twice:", got)
	}
}
