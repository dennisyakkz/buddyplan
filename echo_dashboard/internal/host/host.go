// Package host is the app's side of the TECHO5 app screen protocol (../../PROTOCOL.md): the
// environment the device starts the app with, the socket it listens on, and one connection from the
// device: its hello, the touches and keys it sends, and the pictures, keyboard requests and problems
// the app sends back.
//
// Nothing here knows about Buddyplan. Keep it a plain implementation of PROTOCOL.md, and change it only
// when the protocol changes.
package host

import (
	"bufio"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"image"
	"net"
	"os"
	"strconv"
	"sync"
)

// The versions of PROTOCOL.md this package speaks: MinProtocol up to Protocol (REQ-ECH-002).
const (
	MinProtocol = 1
	Protocol    = 7
)

// RestartCode is the exit code that asks the device to put the version at Env.New in place.
const RestartCode = 75

// The kinds of message the app sends (PROTOCOL.md, "What the app sends").
const (
	kindPicture  = 1
	kindProblem  = 2
	kindKeyboard = 5
	kindRaw      = 7
)

// Env is what the device starts the app with.
type Env struct {
	Protocol   int    // TECHO5_APP_PROTOCOL
	Socket     string // TECHO5_APP_SOCKET: where to listen
	Data       string // TECHO5_APP_DATA: the app's own directory, for settings and cache
	Share      string // TECHO5_APP_SHARE: what the app publishes for the device (protocol 2 on), "" before
	New        string // TECHO5_APP_NEW: where to put a newer version before exiting with RestartCode
	OSVersion  string // TECHO5_OS_VERSION
	RolledBack string // TECHO5_APP_ROLLED_BACK: the SHA-256 of a version the device put by; never install it again
}

// FromEnv reads Env. Without a socket the app was not started by a device or the fake.
func FromEnv() (Env, error) {
	e := Env{
		Socket:     os.Getenv("TECHO5_APP_SOCKET"),
		Data:       os.Getenv("TECHO5_APP_DATA"),
		Share:      os.Getenv("TECHO5_APP_SHARE"),
		New:        os.Getenv("TECHO5_APP_NEW"),
		OSVersion:  os.Getenv("TECHO5_OS_VERSION"),
		RolledBack: os.Getenv("TECHO5_APP_ROLLED_BACK"),
	}
	e.Protocol, _ = strconv.Atoi(os.Getenv("TECHO5_APP_PROTOCOL"))
	if e.Socket == "" {
		return e, errors.New("TECHO5_APP_SOCKET is not set: run the app on a device or under techo5-app-fake")
	}
	if e.Data == "" {
		e.Data = "."
	}
	return e, nil
}

// Hello is the device's first line on a connection.
type Hello struct {
	Protocol int    `json:"protocol"`
	Name     string `json:"name"` // the device's name
	W        int    `json:"w"`    // the page's size in pixels
	H        int    `json:"h"`
	Look     string `json:"look"` // from protocol 6: "light" or "dark", the look of the device's screen
}

// Event is a line from the device: a touch (T is tap, down, move or up, at X, Y), a key while the
// keyboard is up (T is text with S to add, or key with K: Backspace, Enter or done), or, from protocol
// 6, a new look of the device's screen (T is look, with Mode light or dark).
type Event struct {
	T    string `json:"t"`
	X    int    `json:"x"`
	Y    int    `json:"y"`
	S    string `json:"s"`
	K    string `json:"k"`
	Mode string `json:"mode"`
}

// Field asks for the device's keyboard (Up) or takes it away. Kind is text, password, url, number,
// search or textarea; for a password, Value is always empty.
type Field struct {
	Up    bool   `json:"up"`
	Kind  string `json:"kind,omitempty"`
	Value string `json:"value,omitempty"`
	Label string `json:"label,omitempty"`
}

// ErrProtocol is a device that speaks none of the protocol versions this package does.
var ErrProtocol = errors.New("host: the device speaks another protocol version")

// Listen listens on the socket at path, removing a dead one left there first.
func Listen(path string) (net.Listener, error) {
	_ = os.Remove(path)
	return net.Listen("unix", path)
}

// Conn is one connection from the device. Its writes may come from any goroutine; Next from one.
type Conn struct {
	Hello Hello

	c  net.Conn
	r  *bufio.Reader
	mu sync.Mutex // writes
}

// Accept waits for the device and reads its hello. A device on another protocol version is told so on
// its page and refused with ErrProtocol.
func Accept(ln net.Listener) (*Conn, error) {
	c, err := ln.Accept()
	if err != nil {
		return nil, err
	}
	conn := &Conn{c: c, r: bufio.NewReader(c)}
	line, err := conn.r.ReadBytes('\n')
	if err != nil {
		c.Close()
		return nil, fmt.Errorf("host: no hello: %w", err)
	}
	if err := json.Unmarshal(line, &conn.Hello); err != nil || conn.Hello.W <= 0 || conn.Hello.H <= 0 {
		c.Close()
		return nil, fmt.Errorf("host: a hello that is not one: %q", line)
	}
	if conn.Hello.Protocol < MinProtocol || conn.Hello.Protocol > Protocol {
		// Sent before any picture, so a newer device greets the app again with an older version.
		_ = conn.Problem(fmt.Sprintf("Deze app spreekt protocol %d tot en met %d, het apparaat %d.",
			MinProtocol, Protocol, conn.Hello.Protocol))
		c.Close()
		return nil, ErrProtocol
	}
	return conn, nil
}

// Next waits for the next touch or key. An error is the connection gone: draw nothing until the next
// Accept, and send the whole screen then.
func (c *Conn) Next() (Event, error) {
	for {
		line, err := c.r.ReadBytes('\n')
		if err != nil {
			return Event{}, err
		}
		var e Event
		if json.Unmarshal(line, &e) == nil && e.T != "" {
			return e, nil
		}
	}
}

// DrawRaw sends the part r of img, which must lie on the page.
func (c *Conn) DrawRaw(img *image.RGBA, r image.Rectangle) error {
	r = r.Intersect(img.Rect).Intersect(image.Rect(0, 0, c.Hello.W, c.Hello.H))
	if r.Empty() {
		return nil
	}
	p := make([]byte, 8+r.Dx()*r.Dy()*4)
	for i, v := range []int{r.Min.X, r.Min.Y, r.Dx(), r.Dy()} {
		binary.BigEndian.PutUint16(p[2*i:], uint16(v))
	}
	o := 8
	for y := r.Min.Y; y < r.Max.Y; y++ {
		o += copy(p[o:], img.Pix[img.PixOffset(r.Min.X, y):img.PixOffset(r.Max.X, y)])
	}
	return c.send(kindRaw, p)
}

// Keyboard asks for the device's keyboard, or takes it away.
func (c *Conn) Keyboard(f Field) error {
	if f.Kind == "password" {
		f.Value = ""
	}
	b, err := json.Marshal(f)
	if err != nil {
		return err
	}
	return c.send(kindKeyboard, b)
}

// Problem shows one sentence on the page: alone while nothing is drawn, along its foot over a picture.
func (c *Conn) Problem(text string) error { return c.send(kindProblem, []byte(text)) }

// Close ends the connection.
func (c *Conn) Close() error { return c.c.Close() }

func (c *Conn) send(kind byte, payload []byte) error {
	msg := make([]byte, 5+len(payload))
	binary.BigEndian.PutUint32(msg, uint32(1+len(payload)))
	msg[4] = kind
	copy(msg[5:], payload)
	c.mu.Lock()
	defer c.mu.Unlock()
	_, err := c.c.Write(msg)
	return err
}
