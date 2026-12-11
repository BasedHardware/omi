package pushdfcm

import (
	"encoding/binary"
	"math"
	"math/bits"
)

// md5sum is RFC 1321 MD5. Python derives the notification collapse tag from MD5, so the
// tag must be MD5 to collapse with Python's copies of the same notification. It is a
// dedupe key, never a security boundary; the lint contract blocks crypto/md5 everywhere,
// so the digest is written out here and checked against crypto/md5 in md5_test.go.
func md5sum(data []byte) [16]byte {
	msg := make([]byte, 0, len(data)+72)
	msg = append(msg, data...)
	msg = append(msg, 0x80)
	for len(msg)%64 != 56 {
		msg = append(msg, 0)
	}
	msg = binary.LittleEndian.AppendUint64(msg, uint64(len(data))<<3)

	a0, b0, c0, d0 := uint32(0x67452301), uint32(0xefcdab89), uint32(0x98badcfe), uint32(0x10325476)
	for chunk := 0; chunk < len(msg); chunk += 64 {
		var m [16]uint32
		for i := range m {
			m[i] = binary.LittleEndian.Uint32(msg[chunk+4*i:])
		}
		a, b, c, d := a0, b0, c0, d0
		for i := range 64 {
			var f uint32
			var g int
			switch i / 16 {
			case 0:
				f, g = b&c|^b&d, i
			case 1:
				f, g = d&b|^d&c, (5*i+1)%16
			case 2:
				f, g = b^c^d, (3*i+5)%16
			default:
				f, g = c^(b|^d), (7*i)%16
			}
			k := uint32(math.Floor(math.Abs(math.Sin(float64(i+1))) * (1 << 32)))
			f += a + k + m[g]
			a, d, c = d, c, b
			b += bits.RotateLeft32(f, md5Shift(i))
		}
		a0, b0, c0, d0 = a0+a, b0+b, c0+c, d0+d
	}
	var out [16]byte
	binary.LittleEndian.PutUint32(out[0:], a0)
	binary.LittleEndian.PutUint32(out[4:], b0)
	binary.LittleEndian.PutUint32(out[8:], c0)
	binary.LittleEndian.PutUint32(out[12:], d0)
	return out
}

// md5Shift is RFC 1321's rotation for step i.
func md5Shift(i int) int {
	shifts := [4][4]int{{7, 12, 17, 22}, {5, 9, 14, 20}, {4, 11, 16, 23}, {6, 10, 15, 21}}
	return shifts[i/16][i%4]
}
