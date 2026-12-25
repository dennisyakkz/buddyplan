package host

import (
	"bufio"
	"encoding/binary"
	"image"
	"image/color"
	"io"
	"net"
	"path/filepath"
	"testing"
)

// device connects to the app's socket as the TECHO5 device does and sends hello.
func device(t *testing.T, sock, hello string) (net.Conn, *bufio.Reader) {
	t.Helper()
	c, err := net.Dial("unix", sock)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { c.Close() })
	if _, err := io.WriteString(c, hello+"\n"); err != nil {
		t.Fatal(err)
	}
	return c, bufio.NewReader(c)
}

// message reads one framed message: its kind and payload.
func message(t *testing.T, r *bufio.Reader) (byte, []byte) {
	t.Helper()
	var hdr [4]byte
	if _, err := io.ReadFull(r, hdr[:]); err != nil {
		t.Fatal(err)
	}
	msg := make([]byte, binary.BigEndian.Uint32(hdr[:]))
	if _, err := io.ReadFull(r, msg); err != nil {
		t.Fatal(err)
	}
	return msg[0], msg[1:]
}

func listen(t *testing.T) (net.Listener, string) {
	sock := filepath.Join(t.TempDir(), "app.sock")
	ln, err := Listen(sock)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { ln.Close() })
	return ln, sock
}

// A raw picture is framed as PROTOCOL.md says: x, y, width, height, then the pixels row by row; and a
// touch from the device comes out of Next.
func TestRawPicturesAndTouches(t *testing.T) {
	ln, sock := listen(t)
	got := make(chan *Conn, 1)
	go func() {
		c, err := Accept(ln)
		if err != nil {
			t.Error(err)
		}
		got <- c
	}()
	dev, r := device(t, sock, `{"protocol":1,"name":"Test","w":1280,"h":800}`)
	c := <-got
	if c.Hello.W != 1280 || c.Hello.H != 800 || c.Hello.Name != "Test" {
		t.Fatalf("hello %+v", c.Hello)
	}

	img := image.NewRGBA(image.Rect(0, 0, 1280, 800))
	img.SetRGBA(11, 21, color.RGBA{1, 2, 3, 255})
	if err := c.DrawRaw(img, image.Rect(10, 20, 13, 22)); err != nil {
		t.Fatal(err)
	}
	kind, p := message(t, r)
	if kind != kindRaw || len(p) != 8+3*2*4 {
		t.Fatalf("kind %d with %d bytes", kind, len(p))
	}
	for i, want := range []uint16{10, 20, 3, 2} {
		if v := binary.BigEndian.Uint16(p[2*i:]); v != want {
			t.Errorf("header field %d = %d, want %d", i, v, want)
		}
	}
	// (11, 21) is the second pixel of the second row.
	if px := p[8+(3+1)*4 : 8+(3+1)*4+3]; px[0] != 1 || px[1] != 2 || px[2] != 3 {
		t.Errorf("pixel %v", px)
	}

	io.WriteString(dev, `{"t":"tap","x":5,"y":6}`+"\n")
	e, err := c.Next()
	if err != nil || e.T != "tap" || e.X != 5 || e.Y != 6 {
		t.Fatalf("event %+v, %v", e, err)
	}
}

// A password field never sends what is in it.
func TestAPasswordFieldSendsNoValue(t *testing.T) {
	ln, sock := listen(t)
	got := make(chan *Conn, 1)
	go func() { c, _ := Accept(ln); got <- c }()
	_, r := device(t, sock, `{"protocol":1,"name":"Test","w":960,"h":480}`)
	c := <-got
	if err := c.Keyboard(Field{Up: true, Kind: "password", Value: "secret", Label: "Wachtwoord"}); err != nil {
		t.Fatal(err)
	}
	kind, p := message(t, r)
	if kind != kindKeyboard || string(p) != `{"up":true,"kind":"password","label":"Wachtwoord"}` {
		t.Fatalf("kind %d: %s", kind, p)
	}
}

// Versions 1 up to 7 are all spoken (REQ-ECH-002).
func TestBothProtocolVersionsAreSpoken(t *testing.T) {
	for _, v := range []string{"1", "2", "3", "4", "5", "6", "7"} {
		ln, sock := listen(t)
		got := make(chan error, 1)
		go func() { _, err := Accept(ln); got <- err }()
		device(t, sock, `{"protocol":`+v+`,"name":"Test","w":1280,"h":800}`)
		if err := <-got; err != nil {
			t.Errorf("protocol %s: %v", v, err)
		}
	}
}

// A device on another protocol version is told so and refused.
func TestAnotherProtocolIsRefused(t *testing.T) {
	ln, sock := listen(t)
	errc := make(chan error, 1)
	go func() { _, err := Accept(ln); errc <- err }()
	_, r := device(t, sock, `{"protocol":8,"name":"Test","w":1280,"h":800}`)
	if kind, _ := message(t, r); kind != kindProblem {
		t.Errorf("kind %d, want a problem", kind)
	}
	if err := <-errc; err != ErrProtocol {
		t.Errorf("Accept: %v", err)
	}
}
